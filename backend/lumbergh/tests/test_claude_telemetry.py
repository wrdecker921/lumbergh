"""Claude Code's OpenTelemetry export, stored one self-contained line per point or event,
with who it was and what was said left out. Made-up payloads, shaped like Claude Code's."""

import json

import pytest
from fastapi.testclient import TestClient

from lumbergh import claude_telemetry
from lumbergh.routers import claude_telemetry as router

WHO = [
    {"key": "user.email", "value": {"stringValue": "someone@example.com"}},
    {"key": "user.account_uuid", "value": {"stringValue": "acct-uuid-0000"}},
    {"key": "user.account_id", "value": {"stringValue": "acct-0000"}},
    {"key": "organization.id", "value": {"stringValue": "org-0000"}},
    {"key": "user.id", "value": {"stringValue": "anon-0000"}},
    {"key": "session.id", "value": {"stringValue": "sess-1111"}},
    {"key": "terminal.type", "value": {"stringValue": "tmux"}},
]
RESOURCE = {
    "attributes": [
        {"key": "service.name", "value": {"stringValue": "claude-code"}},
        {"key": "service.version", "value": {"stringValue": "9.9.9"}},
        {"key": "os.type", "value": {"stringValue": "linux"}},
    ]
}


def metrics_body():
    point = {
        "attributes": [*WHO, {"key": "model", "value": {"stringValue": "claude-x"}}],
        "startTimeUnixNano": "1700000000000000000",
        "timeUnixNano": "1700000005000000000",
        "asDouble": 0.0123,
    }
    return {
        "resourceMetrics": [
            {
                "resource": RESOURCE,
                "scopeMetrics": [
                    {
                        "metrics": [
                            {
                                "name": "claude_code.cost.usage",
                                "unit": "USD",
                                "sum": {"aggregationTemporality": 1, "dataPoints": [point]},
                            }
                        ]
                    }
                ],
            }
        ]
    }


def event(name, *extra):
    return {
        "timeUnixNano": "1700000001000000000",
        "body": {"stringValue": f"claude_code.{name}"},
        "attributes": [*WHO, {"key": "event.name", "value": {"stringValue": name}}, *extra],
    }


def logs_body(*records):
    return {"resourceLogs": [{"resource": RESOURCE, "scopeLogs": [{"logRecords": list(records)}]}]}


def s(key, val):
    return {"key": key, "value": {"stringValue": val}}


def i(key, val):
    return {"key": key, "value": {"intValue": str(val)}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi import FastAPI

    monkeypatch.setattr(claude_telemetry, "folder", lambda: tmp_path)
    app = FastAPI()
    app.include_router(router.router)
    return TestClient(app, client=("127.0.0.1", 50000))


def stored(tmp_path):
    return [
        json.loads(x) for f in sorted(tmp_path.glob("*.jsonl")) for x in f.read_text().splitlines()
    ]


def test_a_metric_point_is_one_line_with_its_context_and_without_who(client, tmp_path):
    r = client.post("/api/claude-telemetry/v1/metrics", json=metrics_body())
    assert (r.status_code, r.json()) == (200, {})
    [line] = stored(tmp_path)
    assert line["kind"] == "metric"
    assert (line["name"], line["value"], line["unit"]) == ("claude_code.cost.usage", 0.0123, "USD")
    assert (line["session.id"], line["model"], line["service.version"]) == (
        "sess-1111",
        "claude-x",
        "9.9.9",
    )
    assert line["machine"] in ("desktop", "laptop")
    assert line["at"] == 1700000005.0
    for gone in claude_telemetry.IDENTITY:
        assert gone not in line
    assert "example.com" not in json.dumps(line)


def test_content_never_lands_even_with_claudes_content_switches_on(client, tmp_path):
    body = logs_body(
        event(
            "user_prompt",
            s("prompt", "a secret prompt"),
            s("prompt_text", "x"),
            i("prompt_length", 15),
        ),
        event("assistant_response", s("response", "a secret reply"), i("response_length", 14)),
        event(
            "tool_result",
            s("tool_name", "Bash"),
            s("tool_parameters", '{"command": "cat /home/someone/notes.txt"}'),
            s("tool_input", "x"),
            s("file_path", "/home/someone/notes.txt"),
            i("tool_result_size_bytes", 120),
        ),
        event("api_request", s("api_request_body", "{...}"), i("input_tokens", 10)),
    )
    assert client.post("/api/claude-telemetry/v1/logs", json=body).status_code == 200
    lines = stored(tmp_path)
    text = json.dumps(lines)
    for secret in ("secret", "notes.txt", "/home/someone", "{...}", "someone@"):
        assert secret not in text
    by = {x["name"]: x for x in lines}
    assert by["user_prompt"]["prompt_length"] == 15
    assert by["assistant_response"]["response_length"] == 14
    assert by["tool_result"]["tool_name"] == "Bash"
    assert by["tool_result"]["tool_result_size_bytes"] == 120
    assert by["api_request"]["input_tokens"] == 10


def test_start_up_configuration_events_are_dropped(client, tmp_path):
    body = logs_body(
        event("plugin_loaded", s("plugin.name", "x"), i("agent_path_count", 2)),
        event("managed_settings_resolved", s("managed_settings.sources", "x")),
        event("tool_decision", s("decision", "accept"), s("tool_name", "Read")),
    )
    client.post("/api/claude-telemetry/v1/logs", json=body)
    assert [x["name"] for x in stored(tmp_path)] == ["tool_decision"]


@pytest.mark.parametrize(
    ("headers", "body", "status"),
    [
        ({"origin": "http://evil.example"}, b"{}", 403),
        ({"origin": "http://127.0.0.1:8420"}, b"{}", 403),  # not even Lumbergh's own page
        ({"sec-fetch-site": "cross-site"}, b"{}", 403),
        ({"content-type": "application/x-protobuf"}, b"\x00\x01", 415),
        ({"x-cloud-proxy-key": "k"}, b"{}", 403),  # relayed in by the cloud tunnel
        ({"x-lumbergh-outside": "address"}, b"{}", 403),  # another device, via Vite
        ({"x-lumbergh-via": "vite"}, b"{}", 403),  # anything Vite relays
    ],
)
def test_pages_and_other_formats_are_refused_and_nothing_is_stored(
    client, tmp_path, headers, body, status
):
    h = {"content-type": "application/json", **headers}
    r = client.post("/api/claude-telemetry/v1/logs", content=body, headers=h)
    assert r.status_code == status
    assert stored(tmp_path) == []


def test_another_machine_is_refused(tmp_path, monkeypatch):
    from fastapi import FastAPI

    monkeypatch.setattr(claude_telemetry, "folder", lambda: tmp_path)
    app = FastAPI()
    app.include_router(router.router)
    far = TestClient(app, client=("100.64.0.9", 50000))
    assert far.post("/api/claude-telemetry/v1/logs", json=logs_body()).status_code == 403


def test_a_too_big_or_broken_export_is_answered_and_dropped(client, tmp_path, monkeypatch):
    monkeypatch.setattr(claude_telemetry, "MAX_BODY", 100)
    big = client.post("/api/claude-telemetry/v1/metrics", json={"x": "y" * 200})
    assert big.status_code == 413
    monkeypatch.setattr(claude_telemetry, "MAX_BODY", 2_000_000)
    broken = client.post(
        "/api/claude-telemetry/v1/metrics",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert (broken.status_code, broken.json()) == (200, {})
    assert stored(tmp_path) == []


def test_a_write_that_fails_does_not_reach_the_caller(client, monkeypatch):
    def boom(_lines):
        raise OSError("disk full")

    monkeypatch.setattr(claude_telemetry, "store", boom)
    assert client.post("/api/claude-telemetry/v1/metrics", json=metrics_body()).status_code == 200


def test_only_known_names_and_events_are_kept_so_new_ones_stay_out(client, tmp_path):
    body = logs_body(
        event(
            "api_error",
            s("error", "failed: cat /home/someone/secret.txt"),
            s("hook_definitions", "rm -rf something"),
            s("body_ref", "raw-body-123.json"),
            s("host.name", "some-machine"),
            {"key": "status_code", "value": {"intValue": "529"}},
            {"key": "nested", "value": {"arrayValue": {"values": [{"stringValue": "x"}]}}},
            s("tool_name", "y" * 500),  # a known name, but prose-sized: not kept
        ),
        event("plugin_event", s("anything", "a mod's own words")),
        # No event name, a short body: never taken as the name (it can be a prompt).
        {"timeUnixNano": "1700000001000000000", "body": {"stringValue": "short secret prompt"}},
    )
    client.post("/api/claude-telemetry/v1/logs", json=body)
    lines = stored(tmp_path)
    text = json.dumps(lines)
    for secret in ("secret", "rm -rf", "raw-body", "some-machine", "a mod", "yyyy"):
        assert secret not in text
    [line] = lines
    assert (line["name"], line["status_code"]) == ("api_error", 529)


def test_attributes_cannot_overwrite_the_lines_own_fields(client, tmp_path):
    body = logs_body(
        event("tool_decision", s("kind", "x"), s("machine", "elsewhere"), s("at", "y"))
    )
    client.post("/api/claude-telemetry/v1/logs", json=body)
    [line] = stored(tmp_path)
    assert (line["kind"], line["name"]) == ("event", "tool_decision")
    assert line["machine"] in ("desktop", "laptop")
    assert line["at"] == 1700000001.0


def test_one_bad_point_does_not_lose_the_rest(client, tmp_path):
    body = metrics_body()
    points = body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]["sum"]["dataPoints"]
    points.insert(0, "not a point")
    client.post("/api/claude-telemetry/v1/metrics", json=body)
    assert [x["value"] for x in stored(tmp_path)] == [0.0123]


def test_a_full_day_stops_taking_more(client, tmp_path, monkeypatch):
    monkeypatch.setattr(claude_telemetry, "MAX_DAY_BYTES", 10)
    client.post("/api/claude-telemetry/v1/metrics", json=metrics_body())
    assert stored(tmp_path) == []


def test_odd_metric_fields_and_unknown_metrics_are_not_kept(client, tmp_path):
    body = metrics_body()
    metric = body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]
    metric["unit"] = "someone@example.com and a long story " * 3
    metric["sum"]["aggregationTemporality"] = {"note": "text"}
    body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"].append(
        {"name": "claude_code.made_up", "sum": {"dataPoints": [{"asDouble": 1}]}}
    )
    client.post("/api/claude-telemetry/v1/metrics", json=body)
    [line] = stored(tmp_path)
    assert (line["unit"], line["temporality"]) == (None, None)
    assert "example.com" not in json.dumps(line)


def test_an_export_is_cut_at_the_line_cap_while_it_is_read(client, tmp_path, monkeypatch):
    monkeypatch.setattr(claude_telemetry, "MAX_LINES", 3)
    body = metrics_body()
    points = body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]["sum"]["dataPoints"]
    points *= 10
    client.post("/api/claude-telemetry/v1/metrics", json=body)
    assert len(stored(tmp_path)) == 3


def test_a_chunked_body_without_a_length_is_capped_too(client, tmp_path, monkeypatch):
    monkeypatch.setattr(claude_telemetry, "MAX_BODY", 100)

    def chunks():
        yield b'{"resourceLogs": ['
        yield b" " * 200
        yield b"]}"

    r = client.post(
        "/api/claude-telemetry/v1/logs",
        content=chunks(),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413
    assert stored(tmp_path) == []


def test_the_whole_app_also_refuses_a_page_and_takes_claudes_post(tmp_path, monkeypatch):
    from lumbergh.main import app

    monkeypatch.setattr(claude_telemetry, "folder", lambda: tmp_path)
    c = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    page = c.post(
        "/api/claude-telemetry/v1/metrics",
        json=metrics_body(),
        headers={"origin": "http://127.0.0.1:8420"},
    )
    assert page.status_code == 403
    assert c.post("/api/claude-telemetry/v1/metrics", json=metrics_body()).status_code == 200
    assert len(stored(tmp_path)) == 1


def test_skill_and_command_names_are_kept_by_name_only(client, tmp_path):
    body = logs_body(
        event("skill_activated", s("skill.name", "hello"), s("skill.source", "projectSettings")),
        event("user_prompt", s("command_name", "custom"), s("prompt", "/hello secret args")),
        event("api_request", s("skill.name", "hello"), i("input_tokens", 3)),
    )
    client.post("/api/claude-telemetry/v1/logs", json=body)
    by = {x["name"]: x for x in stored(tmp_path)}
    assert by["skill_activated"]["skill.name"] == "hello"
    assert by["user_prompt"]["command_name"] == "custom"
    assert by["api_request"]["skill.name"] == "hello"
    assert "secret" not in json.dumps(by)
