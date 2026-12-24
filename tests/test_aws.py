"""Snapshots in S3, the Lambda handlers, and the API reading only snapshots."""
import io
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
import pytest
import requests
from fastapi.testclient import TestClient
from app import feeds, service, storage, sync
from app.main import app
from app.providers.connpass import ConnpassException
from app.providers.connpass_snapshot import ConnpassSnapshot, PREFECTURE_POOL
from tests.test_connpass_snapshot import pool, raw_event
from tests.test_sync import FakeClock, FakeConnpass, QUERY

client = TestClient(app)
ICAL_URL = "https://example.com/a.ics"
ARCHIVE_URL = "https://example.com/index.json"
CONNPASS_LOCATION = "s3://bucket/connpass-snapshot.json"
FEEDS_LOCATION = "s3://bucket/feeds-snapshot.json"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

ICAL = "\r\n".join([
    "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//t//t//EN", "BEGIN:VEVENT",
    "UID:ical-1", "SUMMARY:Meetup", "URL:https://example.com/1",
    "DTSTART:20261210T100000Z", "DTEND:20261210T110000Z",
    "LAST-MODIFIED:20261101T000000Z", "END:VEVENT", "END:VCALENDAR", ""])


class S3Error(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.reads = 0
        self.fail_with = None

    def put_object(self, Bucket, Key, Body, ContentType):
        etag = str(len(self.objects)) + str(hash(Body))
        self.objects[(Bucket, Key)] = (Body, etag)

    def get_object(self, Bucket, Key, IfNoneMatch=None):
        if self.fail_with:
            raise S3Error(self.fail_with)
        if (Bucket, Key) not in self.objects:
            raise S3Error("NoSuchKey")
        body, etag = self.objects[(Bucket, Key)]
        if etag == IfNoneMatch:
            raise S3Error("304")
        self.reads += 1
        return {"Body": io.BytesIO(body), "ETag": etag}


@pytest.fixture
def s3():
    fake = FakeS3()
    with patch("app.storage._s3_client", fake):
        yield fake


class Upstream:
    """Stands in for requests.get in app.feeds."""

    def __init__(self):
        self.content = {ICAL_URL: ICAL.encode(),
                        ARCHIVE_URL: json.dumps(
                            {"events": [], "communities": []}).encode()}
        self.down = set()

    def get(self, url, timeout):
        if url in self.down:
            raise requests.ConnectionError("down")
        response = requests.Response()
        response.status_code = 200
        response._content = self.content[url]
        return response


@pytest.fixture
def upstream():
    fake = Upstream()
    with patch("app.feeds.requests.get", fake.get):
        yield fake


def do_sync(now=T0):
    return feeds.sync_feeds(FEEDS_LOCATION, [ICAL_URL], [ARCHIVE_URL], now)


def changed_at(url):
    return storage.read_json(FEEDS_LOCATION)["feeds"][url]["changed_at"]


# --- storage

def test_s3_round_trip_and_missing_object(s3):
    assert storage.read_json(CONNPASS_LOCATION) is None
    storage.write_json(CONNPASS_LOCATION, {"a": "山梨"})
    assert storage.read_json(CONNPASS_LOCATION) == {"a": "山梨"}


def test_failed_write_keeps_the_document_and_no_temporary_file(tmp_path):
    path = tmp_path / "x[1].json"
    storage.write_json(str(path), {"a": 1})
    with pytest.raises(TypeError):
        storage.write_json(str(path), {"a": object()})
    assert storage.read_json(str(path)) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_abandoned_temporary_files_are_removed(tmp_path):
    path = tmp_path / "x[1].json"
    old, current, other = (tmp_path / name for name in (
        "x[1].json.a.tmp", "x[1].json.b.tmp", "y.json.a.tmp"))
    for p in (old, current, other):
        p.write_text("{")
    for p in (old, other):
        os.utime(p, (1, 1))
    storage.write_json(str(path), {})
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [path.name, current.name, other.name])


def test_s3_failure_is_not_mistaken_for_a_missing_object(s3):
    s3.fail_with = "AccessDenied"
    with pytest.raises(S3Error):
        storage.read_json(CONNPASS_LOCATION)


def test_s3_snapshot_downloads_only_changes_and_survives_failures(s3):
    storage.write_json(CONNPASS_LOCATION, {"generated_at": "1"})
    snapshot = ConnpassSnapshot(CONNPASS_LOCATION)
    snapshot.FILE_CHECK_SECONDS = 0
    first = snapshot.version()
    assert snapshot.version() == first is not None
    assert s3.reads == 1

    storage.write_json(CONNPASS_LOCATION, {"generated_at": "2"})
    second = snapshot.version()
    assert second != first
    s3.fail_with = "SlowDown"
    assert snapshot.version() == second
    assert snapshot.data() == {"generated_at": "2"}


# --- feeds

def test_feed_changed_at_moves_only_when_content_changes(s3, upstream):
    do_sync()
    do_sync(T0 + timedelta(hours=1))
    assert changed_at(ICAL_URL) == T0.isoformat()

    upstream.content[ICAL_URL] = ICAL.replace("Meetup", "New").encode()
    do_sync(T0 + timedelta(hours=2))
    assert changed_at(ICAL_URL) == (T0 + timedelta(hours=2)).isoformat()
    assert changed_at(ARCHIVE_URL) == T0.isoformat()


@pytest.mark.parametrize("body", [None, b"<html>error</html>", b""])
@pytest.mark.parametrize("url", [ICAL_URL, ARCHIVE_URL])
def test_bad_feed_keeps_previous_content(s3, upstream, url, body):
    do_sync()
    before = storage.read_json(FEEDS_LOCATION)["feeds"]
    if body is None:
        upstream.down.add(url)
    else:
        upstream.content[url] = body
    results = do_sync(T0 + timedelta(hours=1))
    assert {r["url"]: r["status"] for r in results}[url] == "error"
    assert storage.read_json(FEEDS_LOCATION)["feeds"] == before


def archive(**overrides):
    event = {"uid": "a", "title": "t", "event_url": "https://example.com/",
             "started_at": "2026-12-03T10:00:00+09:00",
             "ended_at": "2026-12-03T11:00:00+09:00",
             "updated_at": "2026-12-03T11:00:00+09:00", "open_status": "close"}
    data = {"events": [{**event, **overrides.pop("event", {})}],
            "communities": [], **overrides}
    return json.dumps(data).encode()


@pytest.mark.parametrize("url,body", [
    (ICAL_URL, ICAL.replace("DTSTART:20261210T100000Z",
                            "DTSTART;VALUE=DATE:20261210").encode()),
    (ICAL_URL, ICAL.replace("LAST-MODIFIED:20261101T000000Z\r\n", "").encode()),
    (ARCHIVE_URL, archive(communities=None)),
    (ARCHIVE_URL, archive(event={"title": None})),
])
def test_feed_the_api_cannot_serve_is_rejected(s3, upstream, url, body):
    save_connpass()
    upstream.content[ARCHIVE_URL] = archive()
    assert {r["status"] for r in do_sync()} == {"ok"}
    upstream.content[url] = body
    results = do_sync(T0 + timedelta(hours=1))
    assert {r["url"]: r["status"] for r in results}[url] == "error"
    with fresh_process():
        assert len(uids(client.get(PATH))) == 2
        assert client.get("/groups").status_code == 200


def test_feeds_lambda_saves_good_feeds_and_reports_failure(s3, upstream):
    upstream.down.add(ARCHIVE_URL)
    with patch("app.service.feeds_snapshot_location", FEEDS_LOCATION), \
            patch("app.service.get_ical_urls", return_value=[ICAL_URL]), \
            patch("app.service.get_archive_urls", return_value=[ARCHIVE_URL]):
        with pytest.raises(RuntimeError):
            feeds.lambda_handler({}, None)
    assert list(storage.read_json(FEEDS_LOCATION)["feeds"]) == [ICAL_URL]


def test_feeds_loop_keeps_going_after_a_failure(s3, upstream):
    upstream.down.add(ARCHIVE_URL)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise KeyboardInterrupt

    with patch("app.service.feeds_snapshot_location", FEEDS_LOCATION), \
            patch("app.service.get_ical_urls", return_value=[ICAL_URL]), \
            patch("app.service.get_archive_urls", return_value=[ARCHIVE_URL]):
        assert feeds.main([]) == 1
        with pytest.raises(KeyboardInterrupt):
            feeds.main(["--loop"], sleep=sleep)
    assert sleeps == [3600, 3600]


def test_feeds_loop_survives_a_local_error():
    class Stop(BaseException):
        pass

    with patch("app.feeds.run", side_effect=OSError("disk full")) as run:
        with pytest.raises(OSError):
            feeds.main([])
        run.reset_mock()
        waits = iter([None, Stop()])

        def sleep(seconds):
            assert seconds == feeds.LOOP_INTERVAL_SECONDS
            error = next(waits)
            if error:
                raise error

        with pytest.raises(Stop):
            feeds.main(["--loop"], sleep=sleep)
        assert run.call_count == 2


# --- API

CONFIG = {**service.config, "recent_days": 90, "scope": {
    "prefecture": ["山梨県"],
    "icalendar": [{"key": "ical", "name": "Ical", "group_url": "https://x/",
                   "ical_url": ICAL_URL}],
    "archives": [{"url": ARCHIVE_URL}],
}}


def fresh_process():
    """A new Lambda environment: nothing in memory yet."""
    connpass_snapshot = ConnpassSnapshot(CONNPASS_LOCATION)
    feeds_snapshot = feeds.FeedSnapshot(FEEDS_LOCATION)
    connpass_snapshot.FILE_CHECK_SECONDS = 0
    feeds_snapshot.FILE_CHECK_SECONDS = 0
    return patch.multiple(
        service, config=CONFIG, connpass_snapshot=connpass_snapshot,
        feeds_snapshot=feeds_snapshot, feeds_snapshot_location=FEEDS_LOCATION,
        cache=service.EventRequestCache(), events_refresh_token="secret",
        keyword_extractor=service.KeywordExtractor())


def save_connpass(*events):
    storage.write_json(CONNPASS_LOCATION, {
        "generated_at": "1",
        "pools": {PREFECTURE_POOL: pool(*events)}, "groups": None})


def uids(response):
    assert response.status_code == 200, response.text
    return [e["uid"] for e in response.json()]


PATH = "/events/month/2026/12"


def test_api_serves_snapshots_without_any_upstream(s3, upstream):
    save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"))
    do_sync()
    with patch("requests.get", side_effect=AssertionError("upstream call")):
        with fresh_process():
            first = client.get(PATH)
        with fresh_process():
            second = client.get(PATH)
    assert len(uids(first)) == 2 and "ical-1" in uids(first)
    assert first.headers["last-modified"] == second.headers["last-modified"]
    assert first.headers["last-modified"] == "Tue, 01 Dec 2026 00:00:00 GMT"


def test_api_serves_a_changed_snapshot(s3, upstream):
    save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"))
    do_sync()
    with fresh_process():
        assert len(uids(client.get(PATH))) == 2
        # Same generated_at: the sync saves several times in one cycle.
        save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"),
                      raw_event(2, "2026-12-06T19:00:00+09:00"))
        assert len(uids(client.get(PATH))) == 3


def test_api_keeps_no_results_in_memory(s3, upstream):
    save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"))
    do_sync()
    with fresh_process(), patch("app.service.request_events",
                                wraps=service.request_events) as request:
        for keyword in ("a", "b", "c"):
            client.get(PATH, params={"keyword": keyword})
        client.get("/groups")
        assert request.call_count == 3  # and no background refresh
        assert len(service.cache) == 0


def test_repeated_requests_extract_keywords_once(s3, upstream):
    save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"))
    do_sync()
    with fresh_process():
        extractor = service.keyword_extractor
        with patch.object(extractor, "_extract",
                          wraps=extractor._extract) as extract:
            first = client.get(PATH)
            count = extract.call_count
            assert count > 0
            assert client.get(PATH).json() == first.json()
            assert extract.call_count == count


def test_api_answers_503_before_the_first_sync(s3, upstream):
    do_sync()
    with fresh_process():
        assert client.get(PATH).status_code == 503


def save_events_for_lookup():
    save_connpass(raw_event(1, "2016-08-31T19:00:00+09:00")
                  | {"open_status": "cancelled"},
                  raw_event(2, "2026-12-06T19:00:00+09:00"))
    do_sync()


@pytest.mark.parametrize("path, uid, status", [
    ("event_1@connpass.com", "event_1@connpass.com", "cancelled"),
    ("event_2%40connpass.com", "event_2@connpass.com", "open"),
    ("ical-1", "ical-1", None),
])
def test_event_by_uid(s3, upstream, path, uid, status):
    save_events_for_lookup()
    with fresh_process():
        response = client.get(f"/events/{path}",
                              headers={"Origin": "https://example.com"})
        listed = client.get("/events/range/from/2010/1/to/2040/12",
                            params={"uid": uid})
    assert response.status_code == 200
    assert response.json()["uid"] == uid
    assert [response.json()] == listed.json()
    assert status is None or response.json()["open_status"] == status
    assert response.headers["access-control-allow-origin"] == \
        "https://example.com"
    assert response.headers["cache-control"] == "public, no-cache"


def test_event_by_uid_with_fields(s3, upstream):
    save_events_for_lookup()
    with fresh_process():
        response = client.get("/events/event_1@connpass.com",
                              params={"fields": "uid,title"})
    assert response.json() == {"uid": "event_1@connpass.com",
                               "title": "Event 1"}


@pytest.mark.parametrize("started_at", ["2008-05-01T10:00:00+09:00",
                                        "2041-05-01T10:00:00+09:00"])
def test_event_by_uid_in_any_year(s3, upstream, started_at):
    upstream.content[ARCHIVE_URL] = json.dumps({"events": [
        {"uid": "far@archive", "title": "t",
         "event_url": "https://example.com/far", "open_status": "close",
         "updated_at": started_at, "started_at": started_at,
         "ended_at": started_at}], "communities": []}).encode()
    save_events_for_lookup()
    with fresh_process():
        response = client.get("/events/far@archive")
    assert response.status_code == 200
    assert response.json()["started_at"] == started_at


@pytest.mark.parametrize("missing", ["connpass_snapshot", "feeds_snapshot"])
def test_event_by_uid_requires_both_snapshots(s3, upstream, missing):
    save_events_for_lookup()
    with fresh_process(), patch.object(service, missing, None), \
            patch("requests.get", side_effect=AssertionError("upstream call")):
        response = client.get("/events/event_1@connpass.com")
    assert response.status_code == 503


def test_event_by_uid_before_the_first_sync(s3, upstream):
    do_sync()
    with fresh_process():
        assert client.get("/events/event_1@connpass.com").status_code == 503


def test_event_by_uid_not_modified(s3, upstream):
    save_events_for_lookup()
    with fresh_process():
        first = client.get("/events/event_1@connpass.com")
        second = client.get("/events/event_1@connpass.com", headers={
            "If-Modified-Since": first.headers["last-modified"]})
    assert second.status_code == 304


@pytest.mark.parametrize("uid", ["event_9@connpass.com", "%20", "today"])
def test_event_by_uid_not_found(s3, upstream, uid):
    save_events_for_lookup()
    with fresh_process():
        response = client.get(f"/events/{uid}",
                              headers={"Origin": "https://example.com"})
    assert response.status_code == 404
    assert response.headers["access-control-allow-origin"] == \
        "https://example.com"


def test_uid_lookup_extracts_keywords_only_for_the_match(s3, upstream):
    save_events_for_lookup()
    with fresh_process():
        extractor = service.keyword_extractor
        with patch.object(extractor, "extract",
                          wraps=extractor.extract) as extract:
            client.get("/events/event_9@connpass.com")
            assert extract.call_count == 0
            client.get("/events/event_1@connpass.com")
            assert extract.call_count == 1


def test_archive_refresh_reaches_other_processes(s3, upstream):
    save_connpass()
    do_sync()
    with fresh_process():
        upstream.content[ARCHIVE_URL] = json.dumps({"events": [
            {"uid": "old-1", "title": "t",
             "event_url": "https://example.com/old",
             "updated_at": "2026-12-03T11:00:00+09:00",
             "open_status": "close",
             "started_at": "2026-12-03T10:00:00+09:00",
             "ended_at": "2026-12-03T11:00:00+09:00"}],
            "communities": []}).encode()
        response = client.post("/admin/archive/refresh",
                               headers={"X-Refresh-Token": "secret"})
        assert response.json() == {
            "results": [{"url": ARCHIVE_URL, "status": "ok"}]}
        assert "old-1" in uids(client.get(PATH))
    with fresh_process():
        assert "old-1" in uids(client.get(PATH))


def test_today_is_the_japanese_date():
    class LateUtc(datetime):
        @classmethod
        def now(cls, tz=None):  # already the 2nd in Japan
            return datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc) \
                .astimezone(tz)

    with patch("app.routes.datetime", LateUtc), \
            patch("app.service.get_events", return_value=([], None)) as get:
        client.get("/events/day/today")
    assert get.call_args[0][0]["ymd"] == ["20261202"]


def test_large_responses_are_compressed():
    response = client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"


# --- MCP

def mcp(method, params=None, headers=None):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                     "method": method, "params": params or {}},
                       headers={"Accept": "application/json, text/event-stream",
                                **(headers or {})})


def test_mcp_works_without_a_session():
    response = mcp("initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"}})
    assert response.status_code == 200
    assert "mcp-session-id" not in response.headers

    # Including for clients still holding a session from another process.
    for headers in ({}, {"Mcp-Session-Id": "0" * 32}):
        response = mcp("tools/list", headers=headers)
        assert len(response.json()["result"]["tools"]) == 13


def test_mcp_tool_call(s3, upstream):
    save_connpass(raw_event(1, "2026-12-05T19:00:00+09:00"))
    do_sync()
    with fresh_process():
        result = mcp("tools/call", {
            "name": "list_events_by_month",
            "arguments": {"year": 2026, "month": 12}}).json()["result"]
    assert result["isError"] is False
    assert len(json.loads(result["content"][0]["text"])) == 2


def test_mcp_has_no_stream_or_session_to_delete():
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405


# --- connpass sync on Lambda

def test_deadline_stops_the_cycle_and_keeps_progress(tmp_path):
    clock = FakeClock()
    state = sync.SyncState(str(tmp_path / "state.json"), 90, 13, clock=clock,
                           sleep=clock.sleep)
    connpass = FakeConnpass(state, [
        raw_event(i, "2020-01-01T19:00:00+09:00") for i in range(1000)])
    config = {"scope": {"connpass": [{"subdomain": "group-a"}]}}
    path = str(tmp_path / "snap.json")
    now = datetime.fromtimestamp(clock.t, timezone.utc)

    # Room for the recent window, groups and two backfill pages.
    state.deadline = clock.t + 3 * 13 + sync.DEADLINE_MARGIN_SECONDS + 1
    result = sync.run_cycle(path, config, connpass, state, now)
    assert result["stopped"] == "out of time"
    assert clock.t + sync.DEADLINE_MARGIN_SECONDS <= state.deadline
    saved = storage.read_json(path)
    assert saved["backfill"]["start"] == 201
    assert len(saved["pools"][QUERY["pool"]]["events"]) == 200

    state.deadline = None
    assert sync.run_cycle(path, config, connpass, state, now)["stopped"] is None
    assert len(storage.read_json(path)["pools"][QUERY["pool"]]["events"]) == 1000


def test_sync_lambda_skips_a_duplicate_invocation(s3):
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: 900_000)
    with patch("app.service.connpass_snapshot_location", CONNPASS_LOCATION), \
            patch("app.sync.run_cycle", return_value={}) as run_cycle:
        sync.lambda_handler({}, context)
        assert "skipped" in sync.lambda_handler({}, context)
    assert run_cycle.call_count == 1
    state = storage.read_json("s3://bucket/connpass-snapshot.state.json")
    assert state["last_cycle_at"] > 0


def test_sync_lambda_reports_failed_steps(s3):
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: 900_000)
    error = ConnpassException(401, "Unauthorized")
    with patch("app.service.connpass_snapshot_location", CONNPASS_LOCATION), \
            patch("app.sync.ConnpassClient.get", side_effect=error):
        with pytest.raises(RuntimeError, match="recent:prefecture"):
            sync.lambda_handler({}, context)
