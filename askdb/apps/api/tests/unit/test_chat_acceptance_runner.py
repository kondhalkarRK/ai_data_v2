"""Tests for evaluation integrity, without a login or network call."""

import importlib.util
import io
import json
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "acceptance", Path(__file__).resolve().parents[4] / "scripts/chat_acceptance.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def wire_response(body, content_type="text/event-stream"):
    response = io.BytesIO(body.encode("utf-8"))
    response.headers = Message()
    response.headers["Content-Type"] = content_type
    return response


def test_streaming_capture_uses_final_metadata_and_preserves_text():
    response = wire_response(
        ': heartbeat\r\n\r\nevent: meta\r\ndata: {"route":"sql"}\r\n\r\n'
        'event: token\r\ndata: {"token":\r\ndata: "Revenue ₹10"}\r\n\r\n'
        'event: meta\r\ndata: {"executionMode":"typed","responseKind":"data"}\r\n\r\n'
        'event: done\r\ndata: {"historyId":"response-id"}\r\n\r\n'
    )
    events = runner.response_events(response, streaming=True)
    assert events[1]["data"]["token"] == "Revenue ₹10"
    scored = runner.inspect(events)
    assert scored["mode"] == "typed" and scored["responseId"] == "response-id"


@pytest.mark.parametrize(
    "body,content_type",
    [
        ('event: token\ndata: {"token":"partial"}\n\n', "text/event-stream"),
        ('event: done\ndata: {}\n', "text/event-stream"),
        ('event: done\ndata: INVALID\n\n', "text/event-stream"),
        ('event: done\ndata: []\n\n', "text/event-stream"),
        ('{"events":[]}', "application/json"),
    ],
)
def test_broken_stream_cannot_be_scored_as_a_success(body, content_type):
    with pytest.raises(ValueError):
        runner.response_events(wire_response(body, content_type), streaming=True)


@pytest.mark.parametrize("terminal", ["done", "error", "cancelled"])
@pytest.mark.parametrize("streaming", [False, True])
def test_capture_preserves_terminal_outcomes_on_both_transports(terminal, streaming):
    event = {"event": terminal, "data": {}}
    body = (
        f"event: {terminal}\ndata: {{}}\n\n"
        if streaming else json.dumps({"events": [event]})
    )
    assert runner.response_events(wire_response(body), streaming=streaming) == [event]


def test_sync_capture_also_requires_a_terminal_event():
    with pytest.raises(ValueError):
        runner.response_events(wire_response('{"events":[]}'))


def test_model_performance_comparison_rejects_mixed_transports():
    common = {"principalHash": "user", "datasetLabel": "frozen", "cases": []}
    with pytest.raises(ValueError):
        runner.compare(
            {**common, "label": "legacy", "transport": "sync"},
            {**common, "label": "typed", "transport": "stream"},
        )


@pytest.mark.parametrize("transport", ["sync", "stream"])
def test_capture_submits_real_wire_format_without_retry_or_recording_secrets(
    tmp_path, monkeypatch, transport
):
    cases = tmp_path / "cases.json"
    output = tmp_path / "capture.json"
    cases.write_text(json.dumps([
        {"id": "first", "question": "PRIVATE QUESTION", "conversation": "thread"},
        {"id": "second", "question": "PRIVATE FOLLOWUP", "conversation": "thread"},
    ]))
    requests = []

    def open_response(req, timeout):
        requests.append(req)
        if req.full_url.endswith("/auth/login"):
            return wire_response('{"user":{"id":"user-id","role":"admin"}}')
        if len(requests) == 2:
            events = [
                {"event": "token", "data": {"token": "PRIVATE RESULT"}},
                {"event": "done", "data": {"conversationId": "conversation-id"}},
            ]
        else:
            # The follow-up is interrupted. Capture must record a failure and
            # must not automatically repeat a potentially charged request.
            events = [{"event": "token", "data": {"token": "PRIVATE RESULT"}}]
        if transport == "stream":
            return wire_response("".join(
                f'event: {e["event"]}\ndata: {json.dumps(e["data"])}\n\n' for e in events
            ))
        return wire_response(json.dumps({"events": events}), "application/json")

    monkeypatch.setattr(
        runner.request, "build_opener", lambda *args: SimpleNamespace(open=open_response)
    )
    monkeypatch.setattr(runner.getpass, "getpass", lambda _: "PRIVATE PASSWORD")
    runner.capture(SimpleNamespace(
        base_url="http://localhost:8000", username="tester", mode="typed",
        dataset_label="fixture", expected_model="fixture-model", cases=cases,
        gold=None, warehouse_revision=None, output=output, csrf_header="X-CSRF-Token",
        transport=transport,
    ))
    saved = output.read_text()
    report = json.loads(saved)
    assert report["transport"] == transport and len(requests) == 3
    assert requests[1].full_url.endswith("/ask" if transport == "stream" else "/ask-sync")
    assert json.loads(requests[2].data)["conversationId"] == "conversation-id"
    assert report["cases"][1]["review"] == "transport_failed"
    assert all(value not in saved for value in ["PRIVATE", "conversation-id"])


def test_correct_route_with_wrong_numbers_fails():
    events = [
        {"event": "meta", "data": {"route": "sql", "executionMode": "typed"}},
        {"event": "columns", "data": {"columns": ["units"]}},
        {"event": "rows", "data": {"rows": [{"units": 9}]}},
    ]
    result = runner.inspect(
        events, {"route": "analytics", "columns": ["units"], "rows": [{"units": 10}]}
    )
    assert result["routeCorrect"] is True and result["answerCorrect"] is False
    assert result["review"] == "failed"
    assert '"units": 9' not in json.dumps(result)  # No raw result copied into capture.


def test_absent_gold_and_usage_are_not_fabricated_successes():
    result = runner.inspect([])
    assert result["review"] == "unreviewed" and result["answerCorrect"] is None
    assert result["usage"] is None


def test_final_metadata_is_scored_like_the_browser_not_early_provenance():
    events = [
        {"event": "meta", "data": {"route": "sql", "rowCount": 0}},
        {
            "event": "meta",
            "data": {
                "executionMode": "legacy",
                "responseKind": "data",
                "route": "sql",
                "runUsage": {"initialModelCalls": 0},
            },
        },
    ]
    result = runner.inspect(events)
    assert result["mode"] == "legacy" and result["responseKind"] == "data"
    assert result["usage"]["initialModelCalls"] == 0


@pytest.mark.parametrize(
    "url",
    [
        "http://company.example",
        "https://user:secret@company.example",
        "https://company.example?key=secret",
    ],
)
def test_unsafe_capture_endpoints_are_rejected(url):
    with pytest.raises(ValueError):
        runner.validate_url(url)


def test_null_is_not_zero_and_rows_keep_ranking_order():
    assert not runner.equal(None, 0)
    assert not runner.equal([1, 2], [2, 1])
    assert runner.equal(1.0, 1)
    assert not runner.equal(True, 1)
    assert not runner.equal(1_000_000_000_000, 1_000_000_000_001)


def test_mismatched_runs_are_not_compared():
    with pytest.raises(ValueError):
        runner.compare({"datasetLabel": "old"}, {"datasetLabel": "new"})


def test_data_match_without_narrative_review_is_not_a_complete_pass():
    events = [
        {"event": "meta", "data": {"route": "sql", "responseKind": "data"}},
        {"event": "rows", "data": {"rows": [{"revenue": 100}]}},
        {"event": "columns", "data": {"columns": ["revenue"]}},
    ]
    scored = runner.inspect(
        events, {"route": "analytics", "columns": ["revenue"], "rows": [{"revenue": 100}]}
    )
    assert scored["resultCorrect"] is True
    assert scored["narrationCorrect"] is None and scored["answerCorrect"] is None
    assert scored["review"] == "incomplete_gold"


def test_same_model_with_different_principal_is_not_paired():
    common = {
        "caseHash": "same",
        "datasetLabel": "same",
        "expectedModel": "same",
        "goldHash": "same",
        "cases": [],
    }
    with pytest.raises(ValueError):
        runner.compare(
            {**common, "label": "legacy", "principalHash": "admin"},
            {**common, "label": "typed", "principalHash": "regional"},
        )
