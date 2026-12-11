"""Shared fixtures.

Every test runs against a throwaway BATON_HOME and HOME, so nothing touches
the real ~/.config/baton or ~/.factory. The background agent is replaced by
FakeAdapter, so no droid binary or API key is needed.
"""
import json
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import baton  # noqa: E402


class FakeAdapter:
    """Stands in for a background agent CLI. Records every call and returns
    whatever the test queued, or a default successful reply."""

    calls = []
    queue = []

    def __init__(self, cfg):
        self.cfg = cfg

    def run(self, text, session_id, workdir, auto, prompt_file, timeout):
        FakeAdapter.calls.append(dict(text=text, session_id=session_id, workdir=workdir, auto=auto,
                                      prompt_file=prompt_file, timeout=timeout))
        if FakeAdapter.queue:
            item = FakeAdapter.queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        return result()


def result(**kw):
    """A complete adapter result with sensible defaults."""
    base = {"ok": True, "reply": "done", "error": None, "session_id": "sess-1", "usage": {},
            "seconds": 1.2, "edits": [], "commands": [], "model": "fake-model"}
    base.update(kw)
    return base


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fake HOME for ~ expansion and Path.home()."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture
def env(tmp_path, home, monkeypatch):
    """Point every baton state file at a temp dir and register the fake adapter."""
    conf = tmp_path / "baton-home"
    monkeypatch.setattr(baton, "CONF_DIR", conf)
    monkeypatch.setattr(baton, "CONFIG", conf / "config.json")
    monkeypatch.setattr(baton, "STATE", conf / "state.json")
    monkeypatch.setattr(baton, "HISTORY", conf / "history.json")
    monkeypatch.setattr(baton, "RUNS", conf / "runs.jsonl")

    mod = types.ModuleType("adapters.fake")
    mod.Adapter = FakeAdapter
    monkeypatch.setitem(sys.modules, "adapters.fake", mod)
    FakeAdapter.calls = []
    FakeAdapter.queue = []

    workdir = tmp_path / "work"
    workdir.mkdir()
    ns = types.SimpleNamespace(conf=conf, home=home, workdir=workdir, calls=FakeAdapter.calls,
                               queue=FakeAdapter.queue, result=result)

    def write_config(**kw):
        cfg = {"adapter": "fake", "workdir": str(workdir)}
        cfg.update(kw)
        conf.mkdir(parents=True, exist_ok=True)
        (conf / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return baton.config()

    def write_state(**kw):
        state = {"session_id": "sess-1", "owner": "owner-session", "auto": "low",
                 "workdir": str(workdir), "turns": 1}
        state.update(kw)
        baton.save_json(baton.STATE, state)
        return state

    def runs():
        if not baton.RUNS.exists():
            return []
        return [json.loads(line) for line in baton.RUNS.read_text(encoding="utf-8").splitlines()]

    ns.write_config = write_config
    ns.write_state = write_state
    ns.runs = runs
    return ns
