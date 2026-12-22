"""JSON documents kept in a local file or in S3 (s3://bucket/key).

boto3 is imported only when an s3:// location is used: the Lambda runtime
ships it, and nothing else needs it installed.
"""
import glob
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
import requests

SNAPSHOT_REQUEST_TIMEOUT = 10
# No write takes this long, so an older temporary file was abandoned.
STALE_TMP_SECONDS = 3600

_s3_client = None


def is_url(location: str) -> bool:
    return location.startswith(("http://", "https://"))


def is_s3(location: str) -> bool:
    return location.startswith("s3://")


def split_s3(location: str):
    bucket, _, key = location[len("s3://"):].partition("/")
    if not bucket or not key:
        raise ValueError(f"Expected s3://bucket/key, got {location!r}")
    return bucket, key


def s3_client():
    global _s3_client
    if _s3_client is None:
        import boto3
        _s3_client = boto3.client("s3")
    return _s3_client


def s3_error_code(error) -> str | None:
    """The code of a botocore ClientError, or None for other exceptions."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None
    return str(response.get("Error", {}).get("Code"))


def read_json(location: str):
    """Returns the document, or None if it doesn't exist. Any other failure
    raises: treating it as "missing" would let a writer start over from an
    empty document and overwrite good data."""
    if is_s3(location):
        bucket, key = split_s3(location)
        try:
            response = s3_client().get_object(Bucket=bucket, Key=key)
        except Exception as e:
            if s3_error_code(e) in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(response["Body"].read())

    if not os.path.exists(location):
        return None
    with open(location, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(location: str, data):
    """Replaces the whole document; readers never see a partial one."""
    if is_s3(location):
        bucket, key = split_s3(location)
        s3_client().put_object(
            Bucket=bucket, Key=key, ContentType="application/json",
            Body=json.dumps(data, ensure_ascii=False).encode("utf-8"))
        return

    remove_stale_tmp_files(location)
    # A unique name: two processes may write the same document.
    tmp = f"{location}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, location)
    except BaseException:
        remove_if_exists(tmp)
        raise


def remove_if_exists(path: str):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def remove_stale_tmp_files(location: str):
    """A process that was killed while writing can't clean up after itself."""
    for path in glob.glob(glob.escape(location) + ".*.tmp"):
        try:
            if time.time() - os.path.getmtime(path) > STALE_TMP_SECONDS:
                remove_if_exists(path)
        except FileNotFoundError:
            pass  # another process was faster


def parse_timestamp(value):
    if value is None:
        return None
    return datetime.fromisoformat(value).astimezone(timezone.utc)


class SnapshotFile:
    """Read side of a JSON document that another process rewrites.

    `location` is a local path, an s3:// location or an http(s) URL. The
    parsed content is kept in memory and reloaded when it changes (or, for
    an http(s) URL, every URL_RELOAD_SECONDS)."""

    FILE_CHECK_SECONDS = 30
    URL_RELOAD_SECONDS = 300

    name = "snapshot"

    def __init__(self, location: str):
        self.location = location
        self._data = None
        self._mtime = None
        self._etag = None
        self._revision = 0
        self._checked_at = 0.0
        self._lock = threading.Lock()

    def is_url(self) -> bool:
        return is_url(self.location)

    def load(self):
        """Returns the current document, or None if none was ever loaded."""
        with self._lock:
            interval = (self.URL_RELOAD_SECONDS if self.is_url()
                        else self.FILE_CHECK_SECONDS)
            now = time.monotonic()
            if self._data is None or now - self._checked_at >= interval:
                self._checked_at = now
                try:
                    self.__reload()
                except Exception as e:
                    # Keep serving the last good document.
                    print({"message": f"Failed to load {self.name}",
                           "location": self.location, "detail": str(e)})
            return self._data

    def expire(self):
        """Makes the next load() look for a newer document right away."""
        with self._lock:
            self._checked_at = float("-inf")

    def version(self):
        """Changes whenever a newer document was loaded; None before the
        first one. Not based on generated_at: the connpass sync saves many
        times per cycle under the same timestamp."""
        return None if self.load() is None else self._revision

    def __reload(self):
        if self.is_url():
            response = requests.get(self.location,
                                    timeout=SNAPSHOT_REQUEST_TIMEOUT)
            if response.status_code != 200:
                raise RuntimeError(f"HTTP status {response.status_code}")
            self._data = response.json()
            self._revision += 1
            return

        if is_s3(self.location):
            bucket, key = split_s3(self.location)
            condition = {} if self._data is None else \
                {"IfNoneMatch": self._etag}
            try:
                response = s3_client().get_object(Bucket=bucket, Key=key,
                                                  **condition)
            except Exception as e:
                if s3_error_code(e) in ("304", "NotModified"):
                    return
                raise
            self._data = json.loads(response["Body"].read())
            self._etag = response["ETag"]
            self._revision += 1
            return

        mtime = os.stat(self.location).st_mtime
        if self._data is not None and mtime == self._mtime:
            return
        with open(self.location, "r", encoding="utf-8") as f:
            self._data = json.load(f)
        self._mtime = mtime
        self._revision += 1
