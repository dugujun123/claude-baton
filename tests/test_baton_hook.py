"""Characterization tests for scripts/baton_hook.py (the UserPromptSubmit hook)."""
import io
import json
import sys

import pytest

import baton
import baton_hook

OWNER = "owner-session"


def run_hook(monkeypatch, capsys, payload):
    raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    baton_hook.main()
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


def context_of(out):
    return out["hookSpecificOutput"]["additionalContext"]


def history():
    return baton.load_json(baton.HISTORY) or []


# ---------- no relay ----------

def test_no_relay_remembers_prompt_and_stays_silent(env, monkeypatch, capsys):
    env.write_config()
    out = run_hook(monkeypatch, capsys, {"prompt": "帮我写测试", "session_id": "s1"})
    assert out is None
    last = history()[-1]
    assert (last["prompt"], last["session"]) == ("帮我写测试", "s1")
    assert env.calls == []


@pytest.mark.parametrize("injected", [
    "<task-notification>done</task-notification>",
    "  <system-reminder>x</system-reminder>",
    "<cross-session-message from=a>hi",
    "Another Claude session sent a message: hi",
    "[Request interrupted by user]",
])
def test_injected_messages_are_ignored(env, monkeypatch, capsys, injected):
    env.write_config()
    env.write_state(owner="s1")
    out = run_hook(monkeypatch, capsys, {"prompt": injected, "session_id": "s1"})
    assert out is None
    assert history() == []
    assert env.calls == []


def test_suggest_cmd_success_adds_reminder(env, monkeypatch, capsys):
    env.write_config(suggest_cmd="true")
    out = run_hook(monkeypatch, capsys, {"prompt": "改个文件", "session_id": "s1"})
    assert context_of(out) == baton_hook.SUGGEST
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


def test_suggest_cmd_failure_stays_silent(env, monkeypatch, capsys):
    env.write_config(suggest_cmd="false")
    assert run_hook(monkeypatch, capsys, {"prompt": "改个文件", "session_id": "s1"}) is None


def test_no_suggestion_while_another_session_holds_the_relay(env, monkeypatch, capsys):
    env.write_config(suggest_cmd="true")
    env.write_state(owner=OWNER)
    out = run_hook(monkeypatch, capsys, {"prompt": "别的会话的消息", "session_id": "other"})
    assert out is None
    assert env.calls == []  # not forwarded: relay belongs to another session
    assert history()[-1]["prompt"] == "别的会话的消息"


def test_baton_typed_in_one_window_binds_the_relay_to_it(env, monkeypatch, capsys):
    env.write_config()
    run_hook(monkeypatch, capsys, {"prompt": "A 窗口：整理 README", "session_id": "A"})
    run_hook(monkeypatch, capsys, {"prompt": "B 窗口：改个配置", "session_id": "B"})
    run_hook(monkeypatch, capsys, {"prompt": "/baton", "session_id": "A"})
    monkeypatch.setattr(sys, "argv", ["baton.py", "start", "--from-history"])
    with pytest.raises(SystemExit) as e:
        baton.main()
    assert e.value.code == 0
    assert env.calls[0]["text"] == "A 窗口：整理 README"
    assert baton.active_state()["owner"] == "A"


def test_invalid_stdin_is_treated_as_empty_prompt(env, monkeypatch, capsys):
    env.write_config()
    assert run_hook(monkeypatch, capsys, "not json") is None
    assert history() == []


# ---------- relay open in this session ----------

def test_forwards_prompt_verbatim_and_wraps_reply(env, monkeypatch, capsys):
    env.write_config()
    env.write_state(owner=OWNER)
    env.queue.append(env.result(reply="后台的回复"))
    prompt = "  原样转发这句\n  带缩进  "
    out = run_hook(monkeypatch, capsys, {"prompt": prompt, "session_id": OWNER})
    assert env.calls[0]["text"] == prompt
    ctx = context_of(out)
    assert ctx.startswith("【baton 接力回复】")
    body = ctx.split("BEGIN\n", 1)[1].rsplit("\nEND", 1)[0]
    assert body.splitlines()[0] == "后台的回复"
    assert "baton: 成功" in body
    assert baton.load_json(baton.STATE)["turns"] == 2


def test_double_slash_stays_with_front_model(env, monkeypatch, capsys):
    env.write_config()
    env.write_state(owner=OWNER)
    out = run_hook(monkeypatch, capsys, {"prompt": "  // 这句问你", "session_id": OWNER})
    assert "不转发" in context_of(out)
    assert env.calls == []
    assert baton.active_state() is not None


@pytest.mark.parametrize("cmd", ["/baton doctor", "/baton status", "/claude-baton:baton status"])
def test_baton_commands_stay_with_front_model(env, monkeypatch, capsys, cmd):
    env.write_config()
    env.write_state(owner=OWNER)
    out = run_hook(monkeypatch, capsys, {"prompt": cmd, "session_id": OWNER})
    assert "不转发" in context_of(out)
    assert env.calls == []
    assert baton.active_state() is not None


def test_background_child_is_ignored(env, monkeypatch, capsys):
    env.write_config()
    env.write_state(owner=OWNER)
    monkeypatch.setenv("BATON_CHILD", "1")
    out = run_hook(monkeypatch, capsys, {"prompt": "后台自己的消息", "session_id": OWNER})
    assert out is None
    assert env.calls == []
    assert history() == []


@pytest.mark.parametrize("word", ["结束接力", "end relay", " end relay ", "/baton end"])
def test_end_words_close_the_relay(env, monkeypatch, capsys, word):
    env.write_config()
    env.write_state(owner=OWNER, turns=4)
    out = run_hook(monkeypatch, capsys, {"prompt": word, "session_id": OWNER})
    assert "接力已结束，共 4 轮。" in context_of(out)
    assert baton.active_state() is None
    assert env.calls == []


def test_custom_end_words(env, monkeypatch, capsys):
    env.write_config(end_words=["收工"])
    env.write_state(owner=OWNER)
    run_hook(monkeypatch, capsys, {"prompt": "收工", "session_id": OWNER})
    assert baton.active_state() is None


def test_display_block_returns_block_decision(env, monkeypatch, capsys):
    env.write_config(display="block")
    env.write_state(owner=OWNER)
    env.queue.append(env.result(reply="直接显示"))
    out = run_hook(monkeypatch, capsys, {"prompt": "hi", "session_id": OWNER})
    assert out["decision"] == "block"
    assert out["reason"].startswith("直接显示")


def test_adapter_exception_becomes_message(env, monkeypatch, capsys):
    env.write_config()
    env.write_state(owner=OWNER)
    env.queue.append(RuntimeError("进程崩了"))
    out = run_hook(monkeypatch, capsys, {"prompt": "hi", "session_id": OWNER})
    assert "转发出错：RuntimeError: 进程崩了" in context_of(out)


def test_adapter_exit_becomes_fixed_message(env, monkeypatch, capsys):
    env.write_config(adapter="no_such_adapter")
    env.write_state(owner=OWNER)
    out = run_hook(monkeypatch, capsys, {"prompt": "hi", "session_id": OWNER})
    assert "后台 Agent 这一轮没能执行" in context_of(out)


def test_relay_without_owner_never_forwards(env, monkeypatch, capsys):
    # A relay started from a file (`start -f`) has no owner, so the hook
    # leaves every session alone, as the module docstring says.
    env.write_config()
    env.write_state(owner=None)
    assert run_hook(monkeypatch, capsys, {"prompt": "hi", "session_id": OWNER}) is None
    assert env.calls == []
