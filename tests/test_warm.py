import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from app import main, warm


@pytest.mark.parametrize("work_seconds,expected_sleep", [(0.1, 0.7), (2, 0)])
def test_warm_up_requests_paths_and_holds_the_environment(
        work_seconds, expected_sleep):
    now = [0.0]
    sleeps = []

    def handler(event, context):
        now[0] += work_seconds
        return {"statusCode": 200, "path": event["rawPath"]}

    result = warm.warm_up(handler, None, clock=lambda: now[0],
                          sleep=sleeps.append)
    assert result == {"statuses": {p: 200 for p in warm.WARM_PATHS}}
    assert sleeps == [pytest.approx(expected_sleep)]


def test_api_handler_tells_warm_up_from_http():
    with patch("app.main.warm_up", return_value={"statuses": {}}) as warm_up:
        assert main.lambda_handler({"warm": True}, None) == {"statuses": {}}
        assert warm_up.call_count == 1

        # The synthetic event is one the real HTTP handler understands.
        event = warm.http_event("/openapi.json")
        event["rawQueryString"] = "warm=true"
        response = main.lambda_handler(event, SimpleNamespace())
        assert response["statusCode"] == 200
        assert warm_up.call_count == 1


def run_scheduled(monkeypatch, payload, **response):
    monkeypatch.setenv("WARM_COUNT", "4")
    monkeypatch.setenv("API_FUNCTION_NAME", "api")
    client = MagicMock()
    client.invoke.side_effect = lambda **_: {
        "Payload": io.BytesIO(json.dumps(payload).encode()), **response}
    boto3 = SimpleNamespace(client=lambda name: client)
    with patch.dict("sys.modules", boto3=boto3):
        return warm.lambda_handler({}, None), client


def test_scheduled_run_invokes_every_environment(monkeypatch):
    result, client = run_scheduled(monkeypatch, {"statuses": {"/events": 200}})
    assert result == {"warmed": 4}
    assert client.invoke.call_count == 4
    assert json.loads(client.invoke.call_args.kwargs["Payload"]) == {"warm": True}


def test_scheduled_run_fails_when_the_api_does(monkeypatch):
    with pytest.raises(RuntimeError, match="Unhealthy"):
        run_scheduled(monkeypatch, {"statuses": {"/events": 503}})
    with pytest.raises(RuntimeError, match="failed"):
        run_scheduled(monkeypatch, {"errorMessage": "x"}, FunctionError="Unhandled")
