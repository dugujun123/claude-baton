"""Tests for scripts/adapters/claude.py.

`claude -p` is never run: subprocess.run is replaced by FakeClaude, which
records the command, environment and keyword arguments and returns canned
`--output-format json` output. No endpoint or real key is needed.
"""
import json
import subprocess
import types

import pytest

from adapters import claude

CFG = {"base_url": "https://api.example.test/anthropic", "model": "m1", "api_key": "dummy-key-for-tests"}


def result(text="好了", sid="sid-1", **kw):
    base = {"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": sid,
            "usage": {"input_tokens": 3, "output_tokens": 5}, "total_cost_usd": 0.012}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def tool_use(name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": "…"},
                                                         {"type": "tool_use", "name": name, "input": inp}]}}


class FakeClaude:
    def __init__(self):
        self.calls = []
        self.responses = []
        self.key_output = ""

    def respond(self, stdout="", stderr="", returncode=0, raises=None):
        self.responses.append(dict(stdout=stdout, stderr=stderr, returncode=returncode, raises=raises))

    def __call__(self, cmd, **kw):
        if kw.get("shell"):  # api_key_cmd
            return types.SimpleNamespace(stdout=self.key_output, stderr="", returncode=0)
        self.calls.append(dict(cmd=cmd, **kw))
        r = self.responses.pop(0) if self.responses else dict(stdout=result(), stderr="", returncode=0, raises=None)
        if r["raises"] is not None:
            raise r["raises"]
        return types.SimpleNamespace(stdout=r["stdout"], stderr=r["stderr"], returncode=r["returncode"])


@pytest.fixture
def fake(monkeypatch):
    f = FakeClaude()
    monkeypatch.setattr(claude.subprocess, "run", f)
    monkeypatch.setattr(claude.shutil, "which", lambda name: None)
    return f


def run(adapter, workdir, text="hi", session_id=None, auto="low", prompt_file=None, timeout=30):
    return adapter.run(text, session_id, workdir, auto, prompt_file, timeout)


# ---------- command line ----------

def test_command_for_new_session(fake, tmp_path):
    run(claude.Adapter(CFG), tmp_path, text="  原话  ", timeout=7)
    call = fake.calls[0]
    assert call["cmd"] == ["claude", "-p", "  原话  ", "--model", "m1", "--output-format", "json", "--verbose",
                           "--permission-mode", "acceptEdits", "--setting-sources", "project,local"]
    assert call["timeout"] == 7
    assert call["cwd"] == str(tmp_path)
    assert call["stdin"] is subprocess.DEVNULL


def test_command_with_prompt_file_session_and_medium(fake, tmp_path):
    rules = tmp_path / "rules.md"
    rules.write_text("规则", encoding="utf-8")
    run(claude.Adapter(CFG), tmp_path, session_id="sid-1", auto="medium", prompt_file=rules)
    assert fake.calls[0]["cmd"] == ["claude", "-p", "hi", "--model", "m1", "--output-format", "json", "--verbose",
                                    "--permission-mode", "acceptEdits", "--append-system-prompt-file", str(rules),
                                    "--setting-sources", "project,local", "--allowedTools", "Bash",
                                    "--resume", "sid-1"]


def test_missing_prompt_file_is_not_passed(fake, tmp_path):
    run(claude.Adapter(CFG), tmp_path, prompt_file=tmp_path / "nope.md")
    assert "--append-system-prompt-file" not in fake.calls[0]["cmd"]


@pytest.mark.parametrize("session_id,expect", [(None, False), ("", False), ("sid-2", True)])
def test_resume_only_with_session_id(fake, tmp_path, session_id, expect):
    run(claude.Adapter(CFG), tmp_path, session_id=session_id)
    cmd = fake.calls[0]["cmd"]
    assert ("--resume" in cmd) is expect
    if expect:
        assert cmd[cmd.index("--resume") + 1] == "sid-2"


@pytest.mark.parametrize("auto,expect", [("low", False), ("medium", True)])
def test_bash_only_in_medium(fake, tmp_path, auto, expect):
    run(claude.Adapter(CFG), tmp_path, auto=auto)
    cmd = fake.calls[0]["cmd"]
    assert ("--allowedTools" in cmd) is expect
    assert ("Bash" in cmd) is expect


def test_prompt_starting_with_dash_goes_after_double_dash(fake, tmp_path):
    run(claude.Adapter(CFG), tmp_path, text="- 第一条", session_id="sid-1")
    cmd = fake.calls[0]["cmd"]
    assert cmd[:3] == ["claude", "-p", "--model"]
    assert cmd[-2:] == ["--", "- 第一条"]


def test_uses_claude_on_path_when_found(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(claude.shutil, "which", lambda name: "/opt/bin/claude")
    run(claude.Adapter(CFG), tmp_path)
    assert fake.calls[0]["cmd"][0] == "/opt/bin/claude"


# ---------- environment ----------

def test_env_is_cleaned_and_set(fake, tmp_path, monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_SMALL_FAST_MODEL",
              "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.setenv(k, "from-parent")
    monkeypatch.setenv("KEEP_ME", "yes")
    run(claude.Adapter(CFG), tmp_path)
    env = fake.calls[0]["env"]
    assert env["KEEP_ME"] == "yes"
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_SMALL_FAST_MODEL", "ANTHROPIC_CUSTOM_HEADERS",
              "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_SESSION_ID"):
        assert k not in env
    assert {k: v for k, v in env.items() if k.startswith("ANTHROPIC_")} == {
        "ANTHROPIC_BASE_URL": "https://api.example.test/anthropic",
        "ANTHROPIC_AUTH_TOKEN": "dummy-key-for-tests",
        "ANTHROPIC_MODEL": "m1",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "m1",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "m1",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "m1",
    }
    assert env["CLAUDE_CODE_ATTRIBUTION_HEADER"] == "0"
    assert env["BATON_CHILD"] == "1"


def test_haiku_model_can_be_set_separately(fake, tmp_path):
    run(claude.Adapter(dict(CFG, haiku_model="m-small")), tmp_path)
    env = fake.calls[0]["env"]
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "m-small"
    assert env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "m1"


def test_api_key_cmd_is_used_without_api_key(fake, tmp_path):
    fake.key_output = "dummy-from-cmd\n"
    cfg = {k: v for k, v in CFG.items() if k != "api_key"}
    run(claude.Adapter(dict(cfg, api_key_cmd="print-key")), tmp_path)
    assert fake.calls[0]["env"]["ANTHROPIC_AUTH_TOKEN"] == "dummy-from-cmd"


@pytest.mark.parametrize("drop,word", [("base_url", "没配接口地址"), ("model", "没配模型"), ("api_key", "没有 Key")])
def test_incomplete_config_is_reported_without_running(fake, tmp_path, drop, word):
    cfg = {k: v for k, v in CFG.items() if k != drop}
    res = run(claude.Adapter(cfg), tmp_path)
    assert fake.calls == []
    assert res["ok"] is False
    assert word in res["error"]


def test_empty_api_key_cmd_output_means_no_key(fake, tmp_path):
    cfg = {k: v for k, v in CFG.items() if k != "api_key"}
    res = run(claude.Adapter(dict(cfg, api_key_cmd="print-key")), tmp_path)
    assert fake.calls == []
    assert "没有 Key" in res["error"]


# ---------- parsing the output ----------

def test_result_is_parsed(fake, tmp_path):
    fake.respond(stdout=result("完成了", sid="sid-7"))
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is True
    assert res["reply"] == "完成了"
    assert res["error"] is None
    assert res["session_id"] == "sid-7"
    assert res["usage"] == {"input_tokens": 3, "output_tokens": 5, "cost_usd": 0.012}
    assert res["model"] == "m1"
    assert res["seconds"] >= 0
    assert res["edits"] == [] and res["commands"] == []
    assert res["note"] == claude.NO_TOOL_LOG


def test_result_without_usage_or_cost(fake, tmp_path):
    fake.respond(stdout=json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                                    "session_id": "sid-1"}))
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is True and res["usage"] == {}


def test_result_after_other_output_lines(fake, tmp_path):
    fake.respond(stdout="some warning\n" + result("ok", sid="sid-3") + "\n")
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is True and res["session_id"] == "sid-3"


def test_session_id_kept_when_output_has_none(fake, tmp_path):
    fake.respond(stdout=json.dumps({"type": "result", "subtype": "success", "result": "ok"}))
    assert run(claude.Adapter(CFG), tmp_path, session_id="sid-old")["session_id"] == "sid-old"


def test_message_list_gives_edits_and_commands(fake, tmp_path):
    long_cmd = "echo " + "x" * 300
    out = [{"type": "system", "subtype": "init", "session_id": "sid-9"},
           tool_use("Edit", file_path="/w/b.md"), tool_use("Write", file_path="/w/a.md"),
           tool_use("Edit", file_path="/w/b.md"), tool_use("MultiEdit", file_path="/w/c.md"),
           tool_use("NotebookEdit", notebook_path="/w/d.ipynb"), tool_use("Read", file_path="/w/ignored.md"),
           tool_use("Edit"), tool_use("Bash", command="  npm\ntest  "), tool_use("Bash", command=long_cmd),
           {"type": "user", "message": {"content": "tool result"}},
           json.loads(result("改好了", sid="sid-9"))]
    fake.respond(stdout=json.dumps(out))
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is True and res["reply"] == "改好了"
    assert res["edits"] == ["/w/a.md", "/w/b.md", "/w/c.md", "/w/d.ipynb"]
    assert res["commands"] == ["npm test", long_cmd[:160]]
    assert "note" not in res


def test_api_error_result(fake, tmp_path):
    fake.respond(stdout=result("API Error: 401 invalid api key", is_error=True), returncode=1)
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is False
    assert res["reply"] is None
    assert res["error"] == "接口报错：API Error: 401 invalid api key"
    assert res["session_id"] == "sid-1"


def test_unfinished_result(fake, tmp_path):
    fake.respond(stdout=result(None, subtype="error_max_turns", is_error=True), returncode=1)
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is False
    assert "claude 没答完（error_max_turns）" in res["error"]


def test_non_json_output_uses_stderr_tail(fake, tmp_path):
    fake.respond(stdout="", stderr="e" * 600, returncode=1)
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is False
    assert res["error"] == "claude 出错（退出码 1）：" + "e" * 500


def test_no_output_at_all(fake, tmp_path):
    fake.respond(stdout="", stderr="")
    assert run(claude.Adapter(CFG), tmp_path)["error"] == "claude 没有输出"


# ---------- failures ----------

def test_missing_claude_binary_is_reported_not_raised(fake, tmp_path):
    fake.respond(raises=FileNotFoundError(2, "No such file or directory", "claude"))
    res = run(claude.Adapter(CFG), tmp_path)
    assert res["ok"] is False
    assert res["reply"] is None
    assert "没找到 claude 命令" in res["error"]
    assert res["edits"] == [] and res["commands"] == []


def test_timeout(fake, tmp_path):
    fake.respond(raises=subprocess.TimeoutExpired(["claude"], 5, output=b"partial"))
    res = run(claude.Adapter(CFG), tmp_path, session_id="sid-t", timeout=5)
    assert res["ok"] is False
    assert "超过 5 秒" in res["error"]
    assert res["session_id"] == "sid-t"


def test_missing_workdir(fake, tmp_path):
    res = run(claude.Adapter(CFG), tmp_path / "gone")
    assert fake.calls == []
    assert "工作目录不存在" in res["error"]


def test_result_keys_match_the_adapter_contract(fake, tmp_path):
    res = run(claude.Adapter(CFG), tmp_path)
    assert {"ok", "reply", "error", "session_id", "usage", "seconds", "edits", "commands", "model"} <= set(res)
