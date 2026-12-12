"""Characterization tests for scripts/baton.py: they pin down current behavior."""
import json
import os
import sys
from pathlib import Path

import pytest

import baton


# ---------- small helpers ----------

def test_load_json_missing_and_invalid_return_default(tmp_path):
    assert baton.load_json(tmp_path / "nope.json", {"d": 1}) == {"d": 1}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert baton.load_json(bad) is None


def test_save_json_creates_dirs_and_keeps_non_ascii(tmp_path):
    p = tmp_path / "a" / "b" / "x.json"
    baton.save_json(p, {"词": "接力"})
    raw = p.read_text(encoding="utf-8")
    assert "接力" in raw  # ensure_ascii=False
    assert json.loads(raw) == {"词": "接力"}


def test_expand_resolves_home(home):
    assert baton.expand("~/proj") == (home / "proj").resolve()


def test_inside(tmp_path):
    assert baton.inside(tmp_path / "a" / "b.txt", tmp_path)
    assert not baton.inside(tmp_path.parent / "other.txt", tmp_path)


# ---------- config ----------

def test_config_defaults_without_file(env):
    cfg = baton.config()
    assert cfg["adapter"] == "droid"
    assert cfg["end_words"] == ["结束接力", "end relay"]
    assert cfg["timeout"] == 840
    assert cfg["droid"]["auto"] == "low"


def test_config_merges_nested_dict_and_overrides_scalars(env):
    cfg = env.write_config(timeout=60, droid={"model": "m2"})
    assert cfg["timeout"] == 60
    assert cfg["droid"]["model"] == "m2"
    assert cfg["droid"]["auto"] == "low"  # nested default kept


def test_config_does_not_mutate_defaults(env):
    env.write_config(droid={"model": "m2"})
    baton.config()
    assert baton.DEFAULTS["droid"]["model"] == "claude-opus-5-5"


def test_config_invalid_file_falls_back_to_defaults(env):
    env.conf.mkdir(parents=True)
    baton.CONFIG.write_text("not json", encoding="utf-8")
    assert baton.config()["adapter"] == "droid"


def test_config_non_object_json_falls_back_to_defaults(env):
    env.conf.mkdir(parents=True)
    baton.CONFIG.write_text("[1, 2]", encoding="utf-8")
    assert baton.config()["adapter"] == "droid"


# ---------- adapter loading ----------

def test_adapter_loads_by_name(env):
    ad = baton.adapter({"adapter": "fake", "fake": {"x": 1}})
    assert ad.cfg == {"x": 1}


def test_adapter_unknown_name_exits(env, capsys):
    with pytest.raises(SystemExit) as e:
        baton.adapter({"adapter": "no_such_adapter"})
    assert e.value.code == 2
    assert "no_such_adapter" in capsys.readouterr().err


# ---------- active state ----------

def test_active_state_none_without_file(env):
    assert baton.active_state() is None


def test_active_state_ignores_ended(env):
    env.write_state(ended="2026-01-01T00:00:00")
    assert baton.active_state() is None


def test_active_state_returns_open_relay(env):
    env.write_state()
    assert baton.active_state()["session_id"] == "sess-1"


# ---------- history ----------

def test_remember_prompt_strips_and_records_session(env):
    baton.remember_prompt("  帮我改一下标题  ", "s1")
    h = baton.load_json(baton.HISTORY)
    assert h[-1]["prompt"] == "帮我改一下标题"
    assert h[-1]["session"] == "s1"


@pytest.mark.parametrize("cmd", ["/baton start --from-history", "/baton end",
                                 "/baton status", "/baton auto medium", "/baton say hi", "/baton doctor",
                                 "/claude-baton:baton end", "   "])
def test_remember_prompt_skips_management_and_empty(env, cmd):
    baton.remember_prompt(cmd, "s1")
    assert baton.load_json(baton.HISTORY) is None


def test_remember_prompt_keeps_text_after_baton_prefix(env):
    baton.remember_prompt("/baton 把第三节重写", "s1")
    assert baton.load_json(baton.HISTORY)[-1]["prompt"] == "把第三节重写"


def test_namespaced_plugin_command_is_a_marker(env):
    baton.remember_prompt("/claude-baton:baton", "A")
    assert baton.load_json(baton.HISTORY)[-1]["baton"] is True


def test_other_slash_commands_starting_with_baton_are_not_markers(env):
    baton.remember_prompt("/batonx", "A")
    assert "baton" not in baton.load_json(baton.HISTORY)[-1]


def test_remember_prompt_keeps_last_ten(env):
    for i in range(13):
        baton.remember_prompt(f"msg {i}", "s1")
    h = baton.load_json(baton.HISTORY)
    assert len(h) == 10
    assert h[0]["prompt"] == "msg 3"


def test_latest_request_skips_option_picks_and_slash(env):
    baton.remember_prompt("真正的请求", "s1")
    for pick in ("2", "选 1", "第三个", "3。"):
        baton.remember_prompt(pick, "s1")
    baton.save_json(baton.HISTORY, baton.load_json(baton.HISTORY) + [{"prompt": "/clear", "session": "s1"}])
    assert baton.latest_request() == ("真正的请求", "s1")


def test_bare_baton_is_recorded_as_a_marker_not_a_request(env):
    baton.remember_prompt("  /baton  ", "A")
    last = baton.load_json(baton.HISTORY)[-1]
    assert last["baton"] is True
    assert last["session"] == "A"
    assert "prompt" not in last
    assert baton.latest_request() == (None, None)


def test_latest_request_without_marker_is_the_global_latest(env):
    baton.remember_prompt("A 窗口的请求", "A")
    baton.remember_prompt("B 窗口的请求", "B")
    assert baton.latest_request() == ("B 窗口的请求", "B")


def test_latest_request_follows_the_session_that_typed_baton(env):
    baton.remember_prompt("A 窗口的请求", "A")
    baton.remember_prompt("B 窗口的请求", "B")
    baton.remember_prompt("/baton", "A")
    assert baton.latest_request() == ("A 窗口的请求", "A")


def test_latest_request_marker_session_without_request(env):
    baton.remember_prompt("B 窗口的请求", "B")
    baton.remember_prompt("/baton", "A")
    assert baton.latest_request() == (None, None)


def test_latest_request_marker_without_session_falls_back(env):
    baton.remember_prompt("B 窗口的请求", "B")
    baton.remember_prompt("/baton", None)
    assert baton.latest_request() == ("B 窗口的请求", "B")


def test_latest_request_empty(env):
    assert baton.latest_request() == (None, None)


# ---------- one turn ----------

def test_turn_forwards_text_verbatim(env):
    cfg = env.write_config(timeout=99, agent_prompt=str(env.workdir / "rules.md"))
    state = {"session_id": "sess-1", "auto": "medium", "workdir": str(env.workdir)}
    text = "  原话\n第二行  "
    baton.turn(text, state, cfg)
    call = env.calls[0]
    assert call["text"] == text  # not stripped, not rewritten
    assert call["session_id"] == "sess-1"
    assert call["workdir"] == env.workdir.resolve()
    assert call["auto"] == "medium"
    assert call["prompt_file"] == (env.workdir / "rules.md").resolve()
    assert call["timeout"] == 99


def test_turn_logs_run_entry(env):
    cfg = env.write_config()
    env.queue.append(env.result(ok=False, reply=None, error="x" * 400, edits=["a", "b"]))
    baton.turn("第一行\n" + "长" * 200, {"workdir": str(env.workdir)}, cfg)
    entry = env.runs()[0]
    assert entry["adapter"] == "fake"
    assert entry["ok"] is False
    assert entry["edits"] == 2
    assert entry["auto"] == "low"  # default when state has no auto
    assert "\n" not in entry["message"]
    assert len(entry["message"]) == 120
    assert entry["error"] == "x" * 300  # last 300 chars


def test_turn_flags_edits_in_protected_dirs(env):
    protected = env.home / ".claude"
    cfg = env.write_config(protected=[str(protected)])
    inside_edit = str(protected / "settings.json")
    outside_edit = str(env.workdir / "a.md")
    env.queue.append(env.result(edits=[inside_edit, outside_edit, str(protected)]))
    res = baton.turn("改", {"workdir": str(env.workdir)}, cfg)
    assert res["bad"] == [inside_edit, str(protected)]
    assert env.runs()[0]["protected_edits"] == 2


def test_turn_flags_protected_edits_given_as_tilde_or_relative(env):
    protected = env.home / ".claude"
    cfg = env.write_config(protected=["~/.claude"])
    rel = os.path.relpath(protected / "agents.md", env.workdir)  # ../home/.claude/agents.md
    env.queue.append(env.result(edits=["~/.claude/settings.json", rel, "notes/today.md"]))
    res = baton.turn("改", {"workdir": str(env.workdir)}, cfg)
    assert res["bad"] == ["~/.claude/settings.json", rel]
    assert env.runs()[0]["protected_edits"] == 2


# ---------- rendering ----------

def test_render_success_footer(env):
    res = env.result(reply="你好", seconds=12.6, edits=[str(env.workdir / "doc" / "a.md")], bad=[])
    out = baton.render(res, {"auto": "low"}, env.workdir)
    lines = out.splitlines()
    assert lines[0] == "你好"
    assert "---" in lines
    assert "baton: 成功 · fake-model · 13s · 权限 low · 改动文件 1 个" in out
    assert "  改动: doc/a.md" in out


def test_render_failure_shows_error_and_zero_seconds(env):
    res = env.result(ok=False, reply=None, error="boom", seconds=None, bad=[])
    out = baton.render(res, {}, env.workdir)
    assert "后台 Agent 这一轮出错：boom" in out
    assert "baton: 失败 · fake-model · 0s · 权限 low" in out


def test_render_commands_only_in_medium(env):
    res = env.result(commands=["npm test"], bad=[])
    assert "命令: npm test" not in baton.render(res, {"auto": "low"}, env.workdir)
    assert "  命令: npm test" in baton.render(res, {"auto": "medium"}, env.workdir)


def test_render_caps_edits_and_commands(env):
    res = env.result(edits=[f"/x/{i}" for i in range(60)], commands=[f"c{i}" for i in range(30)], bad=[])
    out = baton.render(res, {"auto": "medium"}, env.workdir)
    assert out.count("  改动: ") == 50
    assert out.count("  命令: ") == 20
    assert "改动文件 60 个" in out


def test_render_note_and_protected_warning(env):
    res = env.result(note="换成 m2", bad=["/home/x/.claude/a"])
    out = baton.render(res, {}, env.workdir)
    assert "说明：换成 m2" in out
    assert "警告：后台 Agent 改了受保护目录里的文件，请核对：" in out
    assert "  /home/x/.claude/a" in out


# ---------- start / say / end ----------

def test_do_start_saves_state_on_success(env):
    cfg = env.write_config()
    env.queue.append(env.result(session_id="new-sess"))
    res, state = baton.do_start("开始", cfg, owner="owner-1", auto="medium")
    saved = baton.load_json(baton.STATE)
    assert saved["session_id"] == "new-sess"
    assert saved["owner"] == "owner-1"
    assert saved["auto"] == "medium"
    assert saved["turns"] == 1
    assert env.calls[0]["session_id"] is None  # a fresh session


def test_do_start_auto_defaults_to_adapter_config(env):
    cfg = env.write_config(fake={"auto": "medium"})
    baton.do_start("开始", cfg)
    assert env.calls[0]["auto"] == "medium"


def test_do_start_workdir_defaults_to_cwd(env, monkeypatch):
    cfg = env.write_config(workdir="")
    monkeypatch.chdir(env.workdir)
    _, state = baton.do_start("开始", cfg)
    assert Path(state["workdir"]) == env.workdir


def test_do_start_failure_does_not_open_relay(env):
    cfg = env.write_config()
    env.queue.append(env.result(ok=False, reply=None, error="no quota"))
    baton.do_start("开始", cfg)
    assert baton.active_state() is None


def test_do_start_success_without_session_id_does_not_open_relay(env):
    # A successful first turn that reports no session id prints the reply but
    # leaves no relay open (the footer says so, see the next test).
    cfg = env.write_config()
    env.queue.append(env.result(session_id=None))
    res, _ = baton.do_start("开始", cfg)
    assert res["ok"] is True
    assert baton.active_state() is None


def test_do_start_without_session_id_says_so_in_footer(env):
    cfg = env.write_config()
    env.queue.append(env.result(session_id=None))
    res, state = baton.do_start("开始", cfg)
    out = baton.render(res, state, env.workdir)
    assert "提示：接力没开起来：后台没返回会话号，后续消息不会转发。" in out


def test_do_start_with_session_id_has_no_warning(env):
    cfg = env.write_config()
    res, state = baton.do_start("开始", cfg)
    assert "接力没开起来" not in baton.render(res, state, env.workdir)


def test_do_start_refuses_second_relay_without_force(env, capsys):
    cfg = env.write_config()
    env.write_state()
    with pytest.raises(SystemExit) as e:
        baton.do_start("再开一个", cfg)
    assert e.value.code == 2
    assert "已有进行中的接力" in capsys.readouterr().err
    assert env.calls == []


def test_do_start_force_replaces_relay(env):
    cfg = env.write_config()
    env.write_state(session_id="old")
    env.queue.append(env.result(session_id="new"))
    baton.do_start("重开", cfg, force=True)
    assert baton.active_state()["session_id"] == "new"


def test_do_say_requires_relay(env, capsys):
    cfg = env.write_config()
    with pytest.raises(SystemExit):
        baton.do_say("hi", cfg)
    assert "没有进行中的接力" in capsys.readouterr().err


def test_do_say_counts_turns_even_on_failure(env):
    cfg = env.write_config()
    env.write_state(turns=3)
    env.queue.append(env.result(ok=False, reply=None, error="x"))
    baton.do_say("hi", cfg)
    saved = baton.load_json(baton.STATE)
    assert saved["turns"] == 4
    assert "last" in saved
    assert env.calls[0]["session_id"] == "sess-1"


def test_do_end(env):
    assert baton.do_end() == "没有进行中的接力。"
    env.write_state(turns=5)
    assert baton.do_end() == "接力已结束，共 5 轮。"
    assert baton.active_state() is None
    assert "ended" in baton.load_json(baton.STATE)


# ---------- command line ----------

def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["baton.py", *args])
    try:
        baton.main()
    except SystemExit as e:
        return e.code
    return 0


def test_cli_status_without_record(env, monkeypatch, capsys):
    assert run_cli(monkeypatch, "status") == 0
    assert "没有接力记录" in capsys.readouterr().out


def test_cli_status_prints_state(env, monkeypatch, capsys):
    env.write_state()
    run_cli(monkeypatch, "status")
    assert json.loads(capsys.readouterr().out)["session_id"] == "sess-1"


def test_cli_end(env, monkeypatch, capsys):
    env.write_state(turns=2)
    run_cli(monkeypatch, "end")
    assert "接力已结束，共 2 轮。" in capsys.readouterr().out


def test_cli_auto_changes_level(env, monkeypatch, capsys):
    env.write_state()
    run_cli(monkeypatch, "auto", "medium")
    assert baton.active_state()["auto"] == "medium"
    assert "权限已改为 medium" in capsys.readouterr().out


@pytest.mark.parametrize("with_state,level", [(False, "medium"), (True, "high")])
def test_cli_auto_rejects_bad_use(env, monkeypatch, with_state, level):
    if with_state:
        env.write_state()
    assert run_cli(monkeypatch, "auto", level) == 2


def test_cli_start_from_history_uses_users_words(env, monkeypatch, capsys):
    env.write_config()
    baton.remember_prompt("把 README 改成中英双语", "owner-9")
    assert run_cli(monkeypatch, "start", "--from-history") == 0
    assert env.calls[0]["text"] == "把 README 改成中英双语"
    assert baton.active_state()["owner"] == "owner-9"
    assert "baton: 成功" in capsys.readouterr().out


def test_cli_start_from_history_without_history_exits(env, monkeypatch):
    env.write_config()
    assert run_cli(monkeypatch, "start", "--from-history") == 2
    assert env.calls == []


def test_cli_start_from_file_has_no_owner(env, monkeypatch):
    env.write_config()
    req = env.workdir / "req.md"
    req.write_text("文件里的请求", encoding="utf-8")
    run_cli(monkeypatch, "start", "-f", str(req))
    assert env.calls[0]["text"] == "文件里的请求"
    assert baton.active_state()["owner"] is None


def test_cli_say_exit_code_follows_result(env, monkeypatch):
    env.write_config()
    env.write_state()
    assert run_cli(monkeypatch, "say", "hi") == 0
    env.queue.append(env.result(ok=False, reply=None, error="x"))
    assert run_cli(monkeypatch, "say", "hi") == 1


def test_cli_empty_message_exits(env, monkeypatch):
    env.write_config()
    env.write_state()
    assert run_cli(monkeypatch, "say", "   ") == 2
    assert env.calls == []
