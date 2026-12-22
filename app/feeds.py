"""iCalendar feeds and archive indexes -> feed snapshot.

Normally the API fetches these itself and relies on its own memory to
survive an upstream outage and to tell when the content last changed. That
doesn't work where processes come and go, as on Lambda. When FEEDS_SNAPSHOT
is set, this job fetches them instead and the API only reads the snapshot.

    python -m app.feeds         # fetch everything once
    python -m app.feeds --loop  # keep running, once per hour
"""
import argparse
import sys
import time
from datetime import datetime, timezone
import requests
from pydantic import TypeAdapter
from .models import Event, Group
from .storage import SnapshotFile, parse_timestamp, read_json, write_json, is_url
from .providers.archive import ARCHIVE_REQUEST_TIMEOUT
from .providers.archive import ArchiveException, ArchiveIndexRequest
from .providers.icalendar import IcalEventRequest, IcalException

ICAL_REQUEST_TIMEOUT = 10
LOOP_INTERVAL_SECONDS = 3600


class FeedSnapshot(SnapshotFile):
    name = "feed snapshot"

    def feed(self, url: str):
        return ((self.load() or {}).get("feeds") or {}).get(url)


class FeedCache:
    """Lets IcalEventRequest and ArchiveIndexRequest read the snapshot
    through the cache interface they already use. A feed that isn't in the
    snapshot yet (just added to the config) falls back to `fallback`, so it
    is fetched directly until the job has run."""

    def __init__(self, snapshot: FeedSnapshot, fallback):
        self.snapshot = snapshot
        self.fallback = fallback

    def get(self, key_data):
        url = key_data["archive_index_url"] if isinstance(key_data, dict) \
            else key_data
        feed = self.snapshot.feed(url)
        if feed is None:
            return self.fallback.get(key_data)
        return {"content": feed["content"], "json": feed["content"],
                "last_modified": parse_timestamp(feed["changed_at"])}

    def peek(self, key_data):
        return self.fallback.peek(key_data)

    def set(self, *args, **kwargs):
        self.fallback.set(*args, **kwargs)


class CandidateFeed:
    """Just enough of a FeedSnapshot to read one feed before saving it."""

    def __init__(self, content):
        self.content = content

    def feed(self, url: str):
        return {"content": self.content, "changed_at": None}


def check_items(model, items):
    """Applies the validation FastAPI does when serving the items."""
    TypeAdapter(list[model]).validate_python(model.to_json(items))


# Content the API can't serve must not replace good data, so each fetch
# reads it the way the API will. Both raise ValueError for bad content
# (pydantic's ValidationError is one too).

def fetch_ical(url: str) -> str:
    response = requests.get(url, timeout=ICAL_REQUEST_TIMEOUT)
    response.raise_for_status()
    content = response.content.decode("utf-8")
    try:
        check_items(Event, IcalEventRequest(
            url, key="", cache=FeedCache(CandidateFeed(content), None)
        ).get_events())
    except IcalException as e:
        raise ValueError(f"Unusable calendar: {e.message}")
    return content


def fetch_archive(url: str) -> dict:
    response = requests.get(url, timeout=ARCHIVE_REQUEST_TIMEOUT)
    response.raise_for_status()
    content = response.json()
    if not isinstance(content, dict) or \
            not isinstance(content.get("events"), list):
        raise ValueError("Not an archive index")
    reader = ArchiveIndexRequest(
        url, cache=FeedCache(CandidateFeed(content), None))
    try:
        check_items(Event, reader.get_events())
        check_items(Group, reader.get_groups())
    except ArchiveException as e:
        raise ValueError(f"Unusable archive index: {e.message}")
    return content


def sync_feeds(location: str, ical_urls, archive_urls, now=None) -> list:
    """Fetches every feed and saves the snapshot. A feed that fails keeps
    its previous content; changed_at moves only when the content changed."""
    now = (now or datetime.now(timezone.utc)).isoformat()
    previous = (read_json(location) or {}).get("feeds") or {}

    feeds = {}
    results = []
    sources = [(url, fetch_ical) for url in ical_urls] + \
        [(url, fetch_archive) for url in archive_urls]
    for url, fetch in sources:
        old = previous.get(url)
        try:
            content = fetch(url)
        except (requests.RequestException, ValueError) as e:
            response = getattr(e, "response", None)
            result = {"url": url, "status": "error",
                      "status_code": 500 if response is None
                      else response.status_code,
                      "detail": str(e)}
            print({"message": "Failed to fetch feed", **result})
            if old is not None:
                feeds[url] = old
        else:
            result = {"url": url, "status": "ok"}
            changed = old is None or old["content"] != content
            feeds[url] = {"content": content,
                          "changed_at": now if changed else old["changed_at"]}
        results.append(result)

    write_json(location, {"schema_version": "1.0", "generated_at": now,
                          "feeds": feeds})
    return results


def run() -> list:
    from . import service
    location = service.feeds_snapshot_location
    if not location or is_url(location):
        raise RuntimeError("FEEDS_SNAPSHOT must be a file path or s3:// location")
    results = sync_feeds(location, service.get_ical_urls(service.config),
                         service.get_archive_urls(service.config))
    print({"message": "feed sync finished", "results": results})
    return results


def lambda_handler(event, context):
    results = run()
    # The good feeds are saved by now; failing makes the outage visible in
    # the function's Errors metric.
    failed = [r["url"] for r in results if r["status"] != "ok"]
    if failed:
        raise RuntimeError(f"Failed to fetch: {', '.join(failed)}")
    return {"results": results}


def main(argv=None, sleep=time.sleep) -> int:
    parser = argparse.ArgumentParser(
        description="Save iCalendar feeds and archives for the API.")
    parser.add_argument("--loop", action="store_true",
                        help="keep running, once per hour")
    args = parser.parse_args(argv)

    if not args.loop:
        return 0 if all(r["status"] == "ok" for r in run()) else 1

    while True:
        try:
            run()
        except Exception as e:
            # Exiting would make Docker restart the job, and so fetch every
            # feed again, about once per minute.
            print({"message": "feed sync failed", "detail": repr(e)})
        sleep(LOOP_INTERVAL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
