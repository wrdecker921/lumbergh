"""local/lb-hook must report the event and never block or fail Claude."""

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "local" / "lb-hook"


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".config" / "lumbergh").mkdir(parents=True)
    (tmp_path / ".config" / "lumbergh" / "agent-token").write_text("tok\n")
    return tmp_path


def _run(home, stdin, url, session="api"):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LUMBERGH_URL": url}
    if session:
        env["LUMBERGH_SESSION"] = session
    t = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    return proc, time.monotonic() - t


def test_posts_the_event_with_the_agent_token(home):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["token"] = self.headers.get("x-lumbergh-agent-token")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    hook = {
        "hook_event_name": "Notification",
        "notification_type": "permission_prompt",
        "session_id": "x",
    }

    proc, _ = _run(home, json.dumps(hook), f"http://127.0.0.1:{server.server_port}")
    server.server_close()

    assert proc.returncode == 0
    assert seen["path"] == "/api/agent/sessions/api/hook-event"
    assert seen["token"] == "tok"  # noqa: S105 - test fixture value
    assert seen["body"] == {
        "hook_event_name": "Notification",
        "notification_type": "permission_prompt",
    }


def test_exits_zero_fast_when_lumbergh_is_down(home):
    proc, took = _run(home, json.dumps({"hook_event_name": "Stop"}), "http://127.0.0.1:9")
    assert proc.returncode == 0
    assert took < 5
    assert proc.stdout == ""


def test_exits_zero_on_garbage_input(home):
    proc, _ = _run(home, "not json", "http://127.0.0.1:9")
    assert proc.returncode == 0


def test_does_nothing_outside_a_lumbergh_session(home):
    proc, _ = _run(
        home, json.dumps({"hook_event_name": "Stop"}), "http://127.0.0.1:9", session=None
    )
    assert proc.returncode == 0


def _capture_post(home, hook):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    proc, _ = _run(home, json.dumps(hook), f"http://127.0.0.1:{server.server_port}")
    server.server_close()
    assert proc.returncode == 0
    return seen.get("body")


def test_stop_sends_the_last_reply(home):
    body = _capture_post(home, {"hook_event_name": "Stop", "last_assistant_message": "All done."})
    assert body == {"hook_event_name": "Stop", "last_message": "All done."}


def test_stop_falls_back_to_the_transcript(home, tmp_path):
    transcript = tmp_path / "t.jsonl"
    lines = [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Earlier."}]}},
        {"type": "user", "message": {"content": "next"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Final answer."}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
        "not json",
    ]
    transcript.write_text(
        "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n"
    )
    body = _capture_post(home, {"hook_event_name": "Stop", "transcript_path": str(transcript)})
    assert body == {"hook_event_name": "Stop", "last_message": "Final answer."}


def test_other_events_never_carry_a_reply(home):
    body = _capture_post(
        home, {"hook_event_name": "UserPromptSubmit", "last_assistant_message": "x"}
    )
    assert body == {"hook_event_name": "UserPromptSubmit"}


def _one_shot_server(seen, key):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen[key] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    return server


def test_mirrors_each_event_to_the_dev_backend(home):
    seen = {}
    prod = _one_shot_server(seen, "prod")
    dev = _one_shot_server(seen, "dev")
    (home / ".config" / "lumbergh" / "hook-mirror").write_text(
        f"http://127.0.0.1:{dev.server_port}\n"
    )
    proc, _ = _run(
        home,
        json.dumps({"hook_event_name": "Stop", "last_assistant_message": "Done."}),
        f"http://127.0.0.1:{prod.server_port}",
    )
    prod.server_close()
    dev.server_close()
    assert proc.returncode == 0
    want = {"hook_event_name": "Stop", "last_message": "Done."}
    assert seen == {"prod": want, "dev": want}


def test_a_dead_mirror_does_not_stop_the_main_post(home):
    seen = {}
    prod = _one_shot_server(seen, "prod")
    (home / ".config" / "lumbergh" / "hook-mirror").write_text("http://127.0.0.1:9\n")
    proc, took = _run(
        home, json.dumps({"hook_event_name": "Stop"}), f"http://127.0.0.1:{prod.server_port}"
    )
    prod.server_close()
    assert proc.returncode == 0
    assert seen == {"prod": {"hook_event_name": "Stop"}}
    assert took < 5
