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


def _run(home, stdin, url, session="api", extra_env=None):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LUMBERGH_URL": url}
    env.update(extra_env or {})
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


def _fake_tmux(tmp_path, window_index):
    """A `tmux` that puts every pane in session "sess", window `window_index` of 1 and 2."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tmux = bin_dir / "tmux"
    tmux.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  display-message) printf 'sess\\t{window_index}\\n' ;;\n"
        "  list-windows) printf '1\\n2\\n' ;;\n"
        "esac\n"
    )
    tmux.chmod(0o755)
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "TMUX": f"{tmp_path}/tmux.sock,1,0",
        "TMUX_PANE": "%9",
    }


def _post_from_tmux(home, tmp_path, window_index):
    seen = {}
    server = _one_shot_server(seen, "post")
    proc, _ = _run(
        home,
        json.dumps({"hook_event_name": "Stop"}),
        f"http://127.0.0.1:{server.server_port}",
        session=None,
        extra_env=_fake_tmux(tmp_path, window_index),
    )
    server.server_close()
    assert proc.returncode == 0
    return seen


def test_reports_from_the_sessions_agent_window(home, tmp_path):
    assert _post_from_tmux(home, tmp_path, 1) == {"post": {"hook_event_name": "Stop"}}


def test_stays_quiet_in_another_window_of_the_session(home, tmp_path):
    # A second Claude in window 2 of a session is not the agent Lumbergh watches (its
    # first window); reporting it as the session put its replies and state on the wrong
    # row.
    assert _post_from_tmux(home, tmp_path, 2) == {}


def test_stays_quiet_without_its_own_pane(home, tmp_path):
    # TMUX without TMUX_PANE makes `tmux display-message` describe whichever session a
    # client last used, not this process's.
    env = _fake_tmux(tmp_path, 1)
    del env["TMUX_PANE"]
    seen = {}
    server = _one_shot_server(seen, "post")
    proc, _ = _run(
        home,
        json.dumps({"hook_event_name": "Stop"}),
        f"http://127.0.0.1:{server.server_port}",
        session=None,
        extra_env=env,
    )
    server.server_close()
    assert proc.returncode == 0
    assert seen == {}


def test_a_long_reply_keeps_its_end(home):
    long = "start " + "x" * 30_000 + "\n\nNEEDS FROM BILLY\n1. OK?"
    body = _capture_post(home, {"hook_event_name": "Stop", "last_assistant_message": long})
    assert body["last_message"].startswith("start ")
    assert body["last_message"].endswith("NEEDS FROM BILLY\n1. OK?")
    assert len(body["last_message"]) < 20_000  # what the server takes at most


def test_a_pr_opinion_arrives_whole(home):
    """Its R and S lines sit in the middle; cut there, the review's answer is never recorded."""
    reply = "Approve.\n" + "brief " * 800 + "\nR1: confirmed - a.py:1\n" + "comment " * 400
    body = _capture_post(home, {"hook_event_name": "Stop", "last_assistant_message": reply})
    assert body["last_message"] == reply


def test_a_mirror_spelled_differently_from_the_main_url_is_not_posted_twice(home):
    # R7: http://localhost:N and http://127.0.0.1:N are the same backend.
    posts = []

    class Counter(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            posts.append(1)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Counter)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (home / ".config" / "lumbergh" / "hook-mirror").write_text(
        f"http://localhost:{port}/\nhttp://127.0.0.1:{port}\n"
    )
    try:
        proc, _ = _run(home, json.dumps({"hook_event_name": "Stop"}), f"http://127.0.0.1:{port}")
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0
    assert len(posts) == 1


def test_scheduling_tool_calls_and_prompts_are_forwarded(home):
    body = _capture_post(
        home,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "CronCreate",
            "tool_input": {"cron": "7 * * * *", "prompt": "check"},
            "tool_response": {"id": "j1"},
        },
    )
    assert body["tool_name"] == "CronCreate"
    assert body["tool_input"] == {"cron": "7 * * * *", "prompt": "check"}
    assert "j1" in body["tool_response"]
    plain = _capture_post(
        home,
        {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}},
    )
    assert plain == {"hook_event_name": "PostToolUse"}  # other tools: nothing extra
    prompt = _capture_post(
        home, {"hook_event_name": "UserPromptSubmit", "prompt": "check the soak"}
    )
    assert prompt == {"hook_event_name": "UserPromptSubmit", "prompt": "check the soak"}


def test_a_dict_tool_response_is_sent_as_json_and_prompts_only_as_a_prefix(home):
    body = _capture_post(
        home,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "CronCreate",
            "tool_input": {},
            "tool_response": {"id": "j1"},
        },
    )
    assert body["tool_response"] == '{"id": "j1"}'
    long = _capture_post(home, {"hook_event_name": "UserPromptSubmit", "prompt": "p" * 5000})
    assert len(long["prompt"]) == 200
    start = _capture_post(home, {"hook_event_name": "SessionStart", "source": "compact"})
    assert start == {"hook_event_name": "SessionStart", "source": "compact"}
