"""Run the scripts the way Claude Code does: as separate processes.

hooks/hooks.json calls `python3 scripts/baton_hook.py` with the event JSON on
stdin, and the skill calls `python3 scripts/baton.py ...`. These tests use a
throwaway BATON_HOME and HOME, and never start a relay, so no agent CLI runs;
doctor only looks for the commands on PATH (stub scripts here).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(script, *args, stdin="", tmp_path):
    env = dict(os.environ, BATON_HOME=str(tmp_path / "baton-home"), HOME=str(tmp_path))
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], input=stdin,
                          capture_output=True, text=True, env=env, timeout=30)


def test_hook_process_records_prompt(tmp_path):
    r = run("baton_hook.py", stdin=json.dumps({"prompt": "帮我补测试", "session_id": "s1"}), tmp_path=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    history = json.loads((tmp_path / "baton-home" / "history.json").read_text(encoding="utf-8"))
    assert history[-1]["prompt"] == "帮我补测试"


def test_hook_process_survives_garbage_stdin(tmp_path):
    r = run("baton_hook.py", stdin="not json", tmp_path=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""


def test_hook_process_double_slash_while_relaying(tmp_path):
    home = tmp_path / "baton-home"
    home.mkdir()
    (home / "state.json").write_text(json.dumps({"session_id": "x", "owner": "s1", "workdir": str(tmp_path)}),
                                     encoding="utf-8")
    r = run("baton_hook.py", stdin=json.dumps({"prompt": "// 问前台", "session_id": "s1"}), tmp_path=tmp_path)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert "不转发" in out["hookSpecificOutput"]["additionalContext"]


def test_cli_process_status_and_end(tmp_path):
    r = run("baton.py", "status", tmp_path=tmp_path)
    assert r.returncode == 0
    assert "没有接力记录" in r.stdout
    r = run("baton.py", "end", tmp_path=tmp_path)
    assert "没有进行中的接力" in r.stdout


def test_cli_process_rejects_unknown_command(tmp_path):
    r = run("baton.py", "launch", tmp_path=tmp_path)
    assert r.returncode == 2
    assert "invalid choice" in r.stderr


def test_start_without_droid_installed_prints_a_message_not_a_traceback(tmp_path):
    home = tmp_path / "baton-home"
    home.mkdir()
    (home / "config.json").write_text(json.dumps({"adapter": "droid", "workdir": str(tmp_path)}), encoding="utf-8")
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    env = dict(os.environ, BATON_HOME=str(home), HOME=str(tmp_path), PATH=str(empty_bin))
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "baton.py"), "start", "帮我改个文件"],
                       capture_output=True, text=True, env=env, timeout=30)
    assert "Traceback" not in r.stderr
    assert r.returncode == 1
    assert "没找到 droid 命令" in r.stdout


# ---------- baton.py doctor ----------

def fake_bin(tmp_path, *names):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    for name in names:
        p = d / name
        p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        p.chmod(0o755)
    return d


def doctor(tmp_path, config=None, raw_config=None, state=None, path=None, **extra_env):
    home = tmp_path / "baton-home"
    home.mkdir(exist_ok=True)
    if config is not None:
        (home / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    if raw_config is not None:
        (home / "config.json").write_text(raw_config, encoding="utf-8")
    if state is not None:
        (home / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_API_KEY" and not k.startswith("ANTHROPIC_")}
    env.update(BATON_HOME=str(home), HOME=str(tmp_path), PATH=str(path or fake_bin(tmp_path, "droid")))
    env.update(extra_env)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "baton.py"), "doctor"],
                          capture_output=True, text=True, env=env, timeout=30)


def problems(r):
    return [line for line in r.stdout.splitlines() if line.startswith("[问题]")]


def test_doctor_all_good_with_defaults(tmp_path):
    r = doctor(tmp_path, FACTORY_API_KEY="dummy-key-for-tests")
    assert r.returncode == 0, r.stdout + r.stderr
    assert problems(r) == []
    assert "没有配置文件" in r.stdout and "全部正常" in r.stdout
    assert all(line.startswith(("[正常]", "全部正常")) for line in r.stdout.splitlines())


def test_doctor_empty_path(tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    r = doctor(tmp_path, path=empty, FACTORY_API_KEY="dummy-key-for-tests")
    assert r.returncode == 1
    assert "Traceback" not in r.stderr
    assert len(problems(r)) == 1
    assert "没找到 droid 命令" in problems(r)[0]


def test_doctor_without_key(tmp_path):
    r = doctor(tmp_path)
    assert r.returncode == 1
    assert len(problems(r)) == 1
    assert "没有 Key" in problems(r)[0] and "FACTORY_API_KEY" in problems(r)[0]


def test_doctor_api_key_cmd_with_empty_output(tmp_path):
    r = doctor(tmp_path, config={"droid": {"api_key_cmd": "printf ''"}}, FACTORY_API_KEY="dummy-key-for-tests")
    assert r.returncode == 1
    assert [p for p in problems(r) if "api_key_cmd 的输出是空的" in p]


def test_doctor_api_key_cmd_with_output(tmp_path):
    r = doctor(tmp_path, config={"droid": {"api_key_cmd": "printf dummy-key-for-tests"}})
    assert r.returncode == 0, r.stdout
    assert "api_key_cmd 能取到 Key" in r.stdout
    assert "dummy-key-for-tests" not in r.stdout


def test_doctor_broken_config(tmp_path):
    r = doctor(tmp_path, raw_config="{not json", FACTORY_API_KEY="dummy-key-for-tests")
    assert r.returncode == 1
    assert "Traceback" not in r.stderr
    assert len(problems(r)) == 1
    assert "配置文件解析不了" in problems(r)[0]


def test_doctor_leftover_relay(tmp_path):
    r = doctor(tmp_path, FACTORY_API_KEY="dummy-key-for-tests",
               state={"session_id": "sid-old", "owner": "s1", "workdir": str(tmp_path), "turns": 3,
                      "started": "2026-12-01T10:00:00"})
    assert r.returncode == 1
    assert len(problems(r)) == 1
    assert "没结束的接力" in problems(r)[0] and "sid-old" in problems(r)[0] and "baton.py end" in problems(r)[0]


def test_doctor_ended_relay_is_not_a_problem(tmp_path):
    r = doctor(tmp_path, FACTORY_API_KEY="dummy-key-for-tests",
               state={"session_id": "sid-old", "workdir": str(tmp_path), "ended": "2026-12-01T11:00:00"})
    assert r.returncode == 0, r.stdout
    assert "没有残留的接力" in r.stdout


def test_doctor_missing_agent_prompt(tmp_path):
    r = doctor(tmp_path, config={"agent_prompt": str(tmp_path / "nope.md")}, FACTORY_API_KEY="dummy-key-for-tests")
    assert r.returncode == 1
    assert "agent_prompt 文件不存在" in problems(r)[0]


def test_doctor_unknown_adapter(tmp_path):
    r = doctor(tmp_path, config={"adapter": "nope"})
    assert r.returncode == 1
    assert "没有名为 nope 的适配器" in r.stdout


def test_doctor_claude_backend(tmp_path):
    cfg = {"adapter": "claude", "claude": {"base_url": "https://api.example.test/anthropic", "model": "m1",
                                           "api_key": "dummy-key-for-tests"}}
    r = doctor(tmp_path, config=cfg, path=fake_bin(tmp_path, "claude"))
    assert r.returncode == 0, r.stdout
    assert "后台命令 claude" in r.stdout
    assert "dummy-key-for-tests" not in r.stdout


def test_doctor_claude_backend_incomplete(tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    r = doctor(tmp_path, config={"adapter": "claude"}, path=empty)
    assert r.returncode == 1
    text = "\n".join(problems(r))
    for word in ("没找到 claude 命令", "没配接口地址", "没配模型", "没有 Key"):
        assert word in text


def test_start_with_claude_backend_through_a_stub_cli(tmp_path):
    """The whole start path with adapter "claude"; the stub stands in for `claude -p`."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "claude"
    stub.write_text("#!/bin/sh\n"
                    "printf '%s\\n' \"$@\" > \"$STUB_ARGS\"\n"
                    "pwd > \"$STUB_CWD\"\n"
                    "printf '%s' \"$ANTHROPIC_BASE_URL $ANTHROPIC_MODEL $BATON_CHILD\" > \"$STUB_ENV\"\n"
                    "printf '%s' '{\"type\":\"result\",\"subtype\":\"success\",\"is_error\":false,"
                    "\"result\":\"后台答的\",\"session_id\":\"sid-x\"}'\n", encoding="utf-8")
    stub.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    home = tmp_path / "baton-home"
    home.mkdir()
    (home / "config.json").write_text(json.dumps({
        "adapter": "claude", "workdir": str(work),
        "claude": {"base_url": "https://api.example.test/anthropic", "model": "m1", "api_key": "dummy-key-for-tests"},
    }), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
    env.update(BATON_HOME=str(home), HOME=str(tmp_path), PATH=f"{bindir}:/usr/bin:/bin",
               STUB_ARGS=str(tmp_path / "args"), STUB_CWD=str(tmp_path / "cwd"), STUB_ENV=str(tmp_path / "env"))
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "baton.py"), "start", "帮我改个文件"],
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.startswith("后台答的\n")
    assert "baton: 成功 · m1 · " in r.stdout and " · 权限 low · 改动文件 0 个" in r.stdout
    assert "说明：claude 的 json 输出里没有工具调用记录" in r.stdout
    args = (tmp_path / "args").read_text(encoding="utf-8").splitlines()
    assert args[:2] == ["-p", "帮我改个文件"] and "--resume" not in args
    assert Path((tmp_path / "cwd").read_text(encoding="utf-8").strip()).resolve() == work.resolve()
    assert (tmp_path / "env").read_text(encoding="utf-8") == "https://api.example.test/anthropic m1 1"
    state = json.loads((home / "state.json").read_text(encoding="utf-8"))
    assert state["session_id"] == "sid-x"
