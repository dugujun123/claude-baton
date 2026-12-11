"""Characterization tests for scripts/adapters/droid.py.

`droid exec` is never run: subprocess.run is replaced by FakeDroid, which
returns canned stream-json output and can append tool calls to a fake
~/.factory session log the way the real CLI does. No API key is needed.
"""
import json
import subprocess
import types

import pytest

from adapters import droid


def ev(**kw):
    return json.dumps(kw, ensure_ascii=False)


def completion(text="好了", sid="sid-1", usage=None):
    return "\n".join([ev(type="system", session_id=sid),
                      ev(type="completion", finalText=text, usage=usage or {"input": 1}, session_id=sid)])


def tool_line(name, **inp):
    return ev(message={"content": [{"type": "tool_use", "name": name, "input": inp}]})


class FakeDroid:
    def __init__(self, home):
        self.home = home
        self.calls = []
        self.responses = []
        self.key_output = ""

    def log_path(self, sid):
        return self.home / ".factory" / "sessions" / "proj" / f"{sid}.jsonl"

    def respond(self, stdout="", stderr="", log_sid=None, log_lines=(), timeout_with=None):
        self.responses.append(dict(stdout=stdout, stderr=stderr, log_sid=log_sid,
                                   log_lines=list(log_lines), timeout_with=timeout_with))

    def __call__(self, cmd, env=None, capture_output=False, text=False, timeout=None, shell=False):
        if shell:  # api_key_cmd
            return types.SimpleNamespace(stdout=self.key_output, stderr="", returncode=0)
        self.calls.append(dict(cmd=cmd, env=env, timeout=timeout))
        r = self.responses.pop(0) if self.responses else dict(stdout=completion(), stderr="", log_sid=None,
                                                               log_lines=[], timeout_with=None)
        if r["log_sid"]:
            p = self.log_path(r["log_sid"])
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                for line in r["log_lines"]:
                    f.write(line + "\n")
        if r["timeout_with"] is not None:
            raise subprocess.TimeoutExpired(cmd, timeout, output=r["timeout_with"])
        return types.SimpleNamespace(stdout=r["stdout"], stderr=r["stderr"], returncode=0)


@pytest.fixture
def fake(home, monkeypatch):
    f = FakeDroid(home)
    monkeypatch.setattr(droid.subprocess, "run", f)
    monkeypatch.setattr(droid.shutil, "which", lambda name: None)
    return f


def run(adapter, text="hi", session_id=None, workdir="/w", auto="low", prompt_file=None, timeout=30):
    return adapter.run(text, session_id, workdir, auto, prompt_file, timeout)


# ---------- command line ----------

def test_command_for_new_session(fake):
    run(droid.Adapter({"model": "m1"}), text="  原话  ", auto="medium", prompt_file="/nope.md", timeout=7)
    call = fake.calls[0]
    assert call["cmd"] == ["droid", "exec", "-m", "m1", "-o", "stream-json", "--cwd", "/w",
                           "--auto", "medium", "  原话  "]
    assert call["timeout"] == 7


def test_command_with_prompt_file_and_session(fake, tmp_path):
    rules = tmp_path / "rules.md"
    rules.write_text("规则", encoding="utf-8")
    run(droid.Adapter({"model": "m1"}), session_id="sid-1", prompt_file=rules)
    cmd = fake.calls[0]["cmd"]
    assert cmd[-5:] == ["--append-system-prompt-file", str(rules), "-s", "sid-1", "hi"]


def test_uses_droid_on_path_when_found(fake, monkeypatch):
    monkeypatch.setattr(droid.shutil, "which", lambda name: "/opt/bin/droid")
    run(droid.Adapter({}))
    assert fake.calls[0]["cmd"][0] == "/opt/bin/droid"


def test_default_model(fake):
    res = run(droid.Adapter({"model": ""}))
    assert fake.calls[0]["cmd"][3] == "claude-opus-5-5"
    assert res["model"] == "claude-opus-5-5"


# ---------- parsing the stream ----------

def test_completion_is_parsed(fake):
    fake.respond(stdout="not json\n" + completion("完成了", sid="sid-7", usage={"output": 9}))
    res = run(droid.Adapter({"model": "m1"}))
    assert res["ok"] is True
    assert res["reply"] == "完成了"
    assert res["error"] is None
    assert res["session_id"] == "sid-7"
    assert res["usage"] == {"output": 9}
    assert res["model"] == "m1"
    assert res["seconds"] >= 0
    assert res["edits"] == [] and res["commands"] == []


def test_session_id_kept_when_stream_has_none(fake):
    fake.respond(stdout=ev(type="completion", finalText="ok"))
    assert run(droid.Adapter({}), session_id="sid-old")["session_id"] == "sid-old"


def test_error_event(fake):
    fake.respond(stdout=ev(type="error", message="model not allowed", session_id="sid-1"))
    res = run(droid.Adapter({}))
    assert res["ok"] is False
    assert res["reply"] is None
    assert res["error"] == "model not allowed"


def test_no_events_uses_stderr_tail(fake):
    fake.respond(stdout="", stderr="e" * 600)
    res = run(droid.Adapter({}))
    assert res["ok"] is False
    assert res["error"] == "e" * 500


def test_no_output_at_all(fake):
    fake.respond(stdout="", stderr="")
    assert run(droid.Adapter({}))["error"] == "droid 没有输出"


def test_timeout_keeps_partial_stream(fake):
    fake.respond(timeout_with=ev(type="system", session_id="sid-t").encode())
    res = run(droid.Adapter({}), timeout=5)
    assert res["ok"] is False
    assert res["error"] == "timeout 5s"
    assert res["session_id"] == "sid-t"


# ---------- edits and commands from the session log ----------

def test_edits_and_commands_from_new_session_log(fake):
    long_cmd = "echo " + "x" * 300
    fake.respond(stdout=completion(sid="sid-9"), log_sid="sid-9", log_lines=[
        tool_line("Edit", file_path="/w/b.md"),
        tool_line("Write", file_path="/w/a.md"),
        tool_line("Edit", file_path="/w/b.md"),
        tool_line("MultiEdit", file_path="/w/c.md"),
        tool_line("Create", file_path="/w/d.md"),
        tool_line("Read", file_path="/w/ignored.md"),
        tool_line("Edit"),  # no file_path: ignored
        tool_line("Execute", command="  npm\ntest  "),
        tool_line("Execute", command=long_cmd),
        "{broken json",
        ev(message="not a dict"),
    ])
    res = run(droid.Adapter({}))
    assert res["edits"] == ["/w/a.md", "/w/b.md", "/w/c.md", "/w/d.md"]
    assert res["commands"] == ["npm test", long_cmd[:160]]


def test_existing_session_counts_only_new_log_lines(fake):
    p = fake.log_path("sid-1")
    p.parent.mkdir(parents=True)
    p.write_text(tool_line("Edit", file_path="/w/old.md") + "\n", encoding="utf-8")
    fake.respond(stdout=completion(sid="sid-1"), log_sid="sid-1",
                 log_lines=[tool_line("Edit", file_path="/w/new.md")])
    res = run(droid.Adapter({}), session_id="sid-1")
    assert res["edits"] == ["/w/new.md"]


def test_missing_log_means_no_edits(fake):
    fake.respond(stdout=completion(sid="sid-none"))
    res = run(droid.Adapter({}), session_id="sid-none")
    assert res["edits"] == [] and res["commands"] == []


# ---------- fallback model ----------

def test_fallback_on_usage_limit(fake):
    fake.respond(stdout=ev(type="error", message="Usage limit reached for today"))
    fake.respond(stdout=completion("备用模型答的"))
    res = run(droid.Adapter({"model": "m1", "fallback_model": "m2"}))
    assert [c["cmd"][3] for c in fake.calls] == ["m1", "m2"]
    assert res["ok"] is True
    assert res["model"] == "m2"
    assert res["note"] == "m1 撞上用量上限，这一轮换成 m2"


@pytest.mark.parametrize("cfg,error", [
    ({"model": "m1", "fallback_model": "m2"}, "network unreachable"),
    ({"model": "m1", "fallback_model": "m1"}, "quota exhausted"),
    ({"model": "m1"}, "rate limit"),
])
def test_no_fallback(fake, cfg, error):
    fake.respond(stdout=ev(type="error", message=error))
    res = run(droid.Adapter(cfg))
    assert len(fake.calls) == 1
    assert res["ok"] is False
    assert "note" not in res


# ---------- API key ----------

def test_api_key_cmd_sets_env(fake, monkeypatch):
    monkeypatch.delenv("FACTORY_API_KEY", raising=False)
    fake.key_output = "dummy-key-for-tests\n"
    run(droid.Adapter({"api_key_cmd": "print-key"}))
    assert fake.calls[0]["env"]["FACTORY_API_KEY"] == "dummy-key-for-tests"


def test_empty_api_key_cmd_keeps_existing_env(fake, monkeypatch):
    monkeypatch.setenv("FACTORY_API_KEY", "dummy-from-env")
    fake.key_output = ""
    run(droid.Adapter({"api_key_cmd": "print-key"}))
    assert fake.calls[0]["env"]["FACTORY_API_KEY"] == "dummy-from-env"


def test_without_api_key_cmd_env_is_inherited(fake, monkeypatch):
    monkeypatch.setenv("FACTORY_API_KEY", "dummy-from-env")
    run(droid.Adapter({}))
    assert fake.calls[0]["env"]["FACTORY_API_KEY"] == "dummy-from-env"


@pytest.mark.parametrize("error", ["HTTP 429", "status 429", "Error: status code 429", "429 Too Many Requests"])
def test_fallback_on_http_429(fake, error):
    fake.respond(stdout=ev(type="error", message=error))
    fake.respond(stdout=completion())
    res = run(droid.Adapter({"model": "m1", "fallback_model": "m2"}))
    assert [c["cmd"][3] for c in fake.calls] == ["m1", "m2"]
    assert res["ok"] is True


@pytest.mark.parametrize("error", ["SyntaxError at line 429", "processed 1429 files, then crashed"])
def test_unrelated_429_does_not_fall_back(fake, error):
    fake.respond(stdout=ev(type="error", message=error))
    res = run(droid.Adapter({"model": "m1", "fallback_model": "m2"}))
    assert len(fake.calls) == 1
    assert res["ok"] is False


def test_missing_droid_binary_is_reported_not_raised(monkeypatch):
    def no_binary(*a, **kw):
        raise FileNotFoundError(2, "No such file or directory", "droid")
    monkeypatch.setattr(droid.subprocess, "run", no_binary)
    monkeypatch.setattr(droid.shutil, "which", lambda name: None)
    res = run(droid.Adapter({"model": "m1"}))
    assert res["ok"] is False
    assert res["reply"] is None
    assert "没找到 droid 命令" in res["error"]
