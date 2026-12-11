"""Run the scripts the way Claude Code does: as separate processes.

hooks/hooks.json calls `python3 scripts/baton_hook.py` with the event JSON on
stdin, and the skill calls `python3 scripts/baton.py ...`. These tests use a
throwaway BATON_HOME and HOME, and never start a relay, so no agent CLI runs.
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
