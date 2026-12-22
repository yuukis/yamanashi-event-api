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

WARM_PATHS = ("/events", "/groups", "/summary/events")
# All environments stay busy until the same moment, this long after the first
# invocation was sent. One that is free earlier could take a second one.
HOLD_SECONDS = 1.5
# Don't start a request with less time left. If a feed is missing from the
# snapshot and its server hangs, one request takes 2 x 10 seconds, and a
# timeout would destroy the environment.
MIN_REMAINING_MS = 21_000


def is_warm_event(event) -> bool:
    # HTTP requests can't produce this: API Gateway puts everything a client
    # sends into other fields.
    return event.get("warm") is True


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


def warm_up(handler, event, context, clock=time.time, sleep=time.sleep) -> dict:
    """Runs inside the API function; `handler` serves HTTP API events."""
    statuses = {}
    for path in WARM_PATHS:
        if context.get_remaining_time_in_millis() < MIN_REMAINING_MS:
            statuses[path] = "skipped: out of time"
            continue
        statuses[path] = handler(http_event(path), context)["statusCode"]
    # Bounded, in case the clocks disagree.
    sleep(min(HOLD_SECONDS, max(0.0, event["hold_until"] - clock())))
    # Lambda gives every environment its own log stream.
    return {"environment": context.log_stream_name, "statuses": statuses}


def lambda_handler(event, context):
    import boto3
    client = boto3.client("lambda")
    count = int(os.environ["WARM_COUNT"])
    payload = json.dumps({"warm": True,
                          "hold_until": time.time() + HOLD_SECONDS})

    def invoke(_):
        response = client.invoke(FunctionName=os.environ["API_FUNCTION_NAME"],
                                 Payload=payload)
        result = json.loads(response["Payload"].read())
        if response.get("FunctionError"):
            raise RuntimeError(f"The API function failed: {result}")
        return result

    with ThreadPoolExecutor(count) as executor:
        results = list(executor.map(invoke, range(count)))

    # Every scheduled run doubles as a health check: failing here shows up
    # in this function's Errors metric.
    failed = [r for r in results
              if any(s != 200 for s in r["statuses"].values())]
    if failed:
        raise RuntimeError(f"Unhealthy responses: {failed}")

    # Fewer than requested means the invocations didn't overlap.
    result = {"requested": count,
              "warmed": len({r["environment"] for r in results})}
    print({"message": "warm-up finished", **result})
    return result
