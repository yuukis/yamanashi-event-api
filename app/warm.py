"""Keeps several environments of the API function ready on Lambda.

Lambda starts a new environment, which takes seconds, whenever all running
ones are busy or have been idle for some minutes. A scheduled function
(lambda_handler) therefore invokes the API function WARM_COUNT times at once.
Each of those invocations calls warm_up(), which also computes the responses
that take longest after a snapshot changed.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

WARM_EVENT = {"warm": True}
WARM_PATHS = ("/events", "/groups", "/summary/events")
# An environment stays busy at least this long, so that simultaneous
# invocations can't share one.
HOLD_SECONDS = 1.0


def http_event(path: str) -> dict:
    """The event an HTTP API sends for a plain GET request."""
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path,
        "rawQueryString": "", "headers": {"host": "warm-up"},
        "requestContext": {"stage": "$default", "http": {
            "method": "GET", "path": path, "protocol": "HTTP/1.1",
            "sourceIp": "127.0.0.1", "userAgent": "warm-up"}},
        "isBase64Encoded": False,
    }


def warm_up(handler, context, clock=time.monotonic, sleep=time.sleep) -> dict:
    """Runs inside the API function; `handler` serves HTTP API events."""
    started = clock()
    statuses = {path: handler(http_event(path), context)["statusCode"]
                for path in WARM_PATHS}
    sleep(max(0.0, HOLD_SECONDS - (clock() - started)))
    return {"statuses": statuses}


def lambda_handler(event, context):
    import boto3
    client = boto3.client("lambda")
    count = int(os.environ["WARM_COUNT"])

    def invoke(_):
        response = client.invoke(FunctionName=os.environ["API_FUNCTION_NAME"],
                                 Payload=json.dumps(WARM_EVENT))
        payload = json.loads(response["Payload"].read())
        if response.get("FunctionError"):
            raise RuntimeError(f"The API function failed: {payload}")
        return payload["statuses"]

    with ThreadPoolExecutor(count) as executor:
        results = list(executor.map(invoke, range(count)))

    # Every scheduled run doubles as a health check: failing here shows up
    # in this function's Errors metric.
    failed = [r for r in results if any(s != 200 for s in r.values())]
    if failed:
        raise RuntimeError(f"Unhealthy responses: {failed}")
    return {"warmed": len(results)}
