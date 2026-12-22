import io
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from app import main, warm


def make_context(remaining_ms=29_000, environment="env-1"):
    return SimpleNamespace(log_stream_name=environment,
                           get_remaining_time_in_millis=lambda: remaining_ms)


def ok(event, context):
    return {"statusCode": 200}


@pytest.mark.parametrize("hold_until,expected_sleep", [
    (100.7, 0.7),  # until the shared moment, whenever this one started
    (99.0, 0),
    (500.0, warm.HOLD_SECONDS),  # clocks disagree
])
def test_warm_up_requests_paths_and_holds_the_environment(
        hold_until, expected_sleep):
    sleeps = []
    result = warm.warm_up(ok, {"warm": True, "hold_until": hold_until},
                          make_context(), clock=lambda: 100.0,
                          sleep=sleeps.append)
    assert result == {"environment": "env-1",
                      "statuses": {p: 200 for p in warm.WARM_PATHS}}
    assert sleeps == [pytest.approx(expected_sleep)]


def test_warm_up_stops_before_the_function_times_out():
    remaining = [29_000]
    context = SimpleNamespace(
        log_stream_name="env-1",
        get_remaining_time_in_millis=lambda: remaining[0])
    served = []

    def hanging(event, context):
        served.append(event["rawPath"])
        remaining[0] -= 20_000
        return {"statusCode": 500}

    result = warm.warm_up(hanging, {"warm": True, "hold_until": 0}, context)
    assert served == [warm.WARM_PATHS[0]]
    assert "skipped" in result["statuses"][warm.WARM_PATHS[1]]


def test_api_handler_tells_warm_up_from_http():
    with patch("app.main.warm_up", return_value={}) as warm_up:
        main.lambda_handler({"warm": True, "hold_until": 0}, None)
        assert warm_up.call_count == 1

        # The synthetic event is one the real HTTP handler understands.
        event = warm.http_event("/openapi.json")
        event["rawQueryString"] = "warm=true"
        response = main.lambda_handler(event, SimpleNamespace())
        assert response["statusCode"] == 200
        assert warm_up.call_count == 1


def run_scheduled(monkeypatch, results, **response):
    monkeypatch.setenv("WARM_COUNT", str(len(results)))
    monkeypatch.setenv("API_FUNCTION_NAME", "api")
    client = MagicMock()
    client.invoke.side_effect = [
        {"Payload": io.BytesIO(json.dumps(r).encode()), **response}
        for r in results]
    boto3 = SimpleNamespace(client=lambda name: client)
    with patch.dict("sys.modules", boto3=boto3):
        return warm.lambda_handler({}, None), client


def environments(*names, status=200):
    return [{"environment": n, "statuses": {"/events": status}} for n in names]


def test_scheduled_run_counts_distinct_environments(monkeypatch):
    result, client = run_scheduled(monkeypatch, environments("a", "b", "c", "a"))
    assert result == {"requested": 4, "warmed": 3}
    payloads = {c.kwargs["Payload"] for c in client.invoke.call_args_list}
    assert len(payloads) == 1  # all hold until the same moment
    event = json.loads(payloads.pop())
    assert warm.is_warm_event(event)
    assert 0 < event["hold_until"] - time.time() <= warm.HOLD_SECONDS


def test_scheduled_run_fails_when_the_api_does(monkeypatch):
    with pytest.raises(RuntimeError, match="Unhealthy"):
        run_scheduled(monkeypatch, environments("a", status=503))
    with pytest.raises(RuntimeError, match="failed"):
        run_scheduled(monkeypatch, [{"errorMessage": "x"}],
                      FunctionError="Unhandled")
