#!/usr/bin/env python3
"""baton: hand a whole Claude Code session to a background agent CLI.

When your main model channel runs out (quota, outage, a client that stops
working), keep the session you are in and let another agent CLI do the work.
A UserPromptSubmit hook forwards every message verbatim; the front model only
shows the reply. Your instructions file travels with it, so rules and context
are not lost when the model changes.

  baton.py start --from-history [--auto low|medium]   start with the user's last request
  baton.py start -f request.md                        start from a file (hook won't auto-forward)
  baton.py say "text"                                 send one message by hand
  baton.py auto low|medium                            change the permission level
  baton.py status | end                               show / close the relay
  baton.py doctor                                     check the setup, one line per item
"""
import argparse
import datetime as dt
import importlib
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
CONF_DIR = Path(os.environ.get("BATON_HOME", HOME / ".config/baton"))
CONFIG = CONF_DIR / "config.json"
STATE = CONF_DIR / "state.json"
HISTORY = CONF_DIR / "history.json"
RUNS = CONF_DIR / "runs.jsonl"

DEFAULTS = {
    "adapter": "droid",
    "workdir": "",                       # empty: the directory the relay was started from
    "agent_prompt": str(ROOT / "templates/agent_prompt.md"),
    "protected": ["~/.claude"],          # edits here are flagged in the footer
    "display": "context",                # context: front model pastes the reply; block: shown directly
    "end_words": ["结束接力", "end relay"],
    "suggest_cmd": "",                   # optional: exit 0 means "offer the relay before work"
    "timeout": 840,
    "droid": {"model": "claude-opus-5-5", "fallback_model": "", "auto": "low"},
}
BATON_CMD = re.compile(r"^/(?:claude-baton:)?baton(?=\s|$)")  # plugin skills may be namespaced
OPTION_PICK = re.compile(r"^\s*(选)?\s*(第)?\s*[1-3一二三]\s*(个|项|号)?\s*[。.!！]?\s*$")


def die(msg, code=2):
    print(f"baton: {msg}", file=sys.stderr)
    sys.exit(code)


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def config():
    c = json.loads(json.dumps(DEFAULTS))
    user = load_json(CONFIG, {})
    if not isinstance(user, dict):
        user = {}
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(c.get(k), dict):
            c[k].update(v)
        else:
            c[k] = v
    return c


def expand(p):
    return Path(os.path.expanduser(p)).resolve()


def inside(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def edit_path(p, workdir):
    """An edit reported by the agent as an absolute path: expand ~, anchor
    relative paths at the relay's workdir, resolve symlinks and ..."""
    q = Path(os.path.expanduser(str(p)))
    return (q if q.is_absolute() else workdir / q).resolve()


def adapter(cfg):
    name = cfg["adapter"]
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        mod = importlib.import_module(f"adapters.{name}")
    except ImportError:
        die(f"没有名为 {name} 的适配器（scripts/adapters/{name}.py）")
    return mod.Adapter(cfg.get(name, {}))


def active_state():
    s = load_json(STATE)
    return s if s and not s.get("ended") else None


def remember_prompt(prompt, session=None):
    text = prompt.strip()
    marker = False
    m = BATON_CMD.match(text)
    if m:
        text = text[m.end():].strip()
        if text.split(" ", 1)[0] in ("start", "end", "status", "auto", "say", "doctor"):
            return
        marker = not text  # a bare /baton: remember which session asked for the relay
    if not text and not marker:
        return
    item = {"time": dt.datetime.now().isoformat(timespec="seconds"), "session": session}
    if marker:
        item["baton"] = True
    else:
        item["prompt"] = text
    h = load_json(HISTORY, []) or []
    h.append(item)
    save_json(HISTORY, h[-10:])


def latest_request():
    """The user's latest real request. If the newest history entry is a bare
    /baton, only that session's requests count, so a second open window cannot
    hand its message (and its session) to the relay."""
    h = load_json(HISTORY, []) or []
    owner = h[-1].get("session") if h and h[-1].get("baton") else None
    for item in reversed(h):
        if item.get("baton") or (owner is not None and item.get("session") != owner):
            continue
        p = (item.get("prompt") or "").strip()
        if p and not OPTION_PICK.match(p) and not p.startswith("/"):
            return p, item.get("session")
    return None, None


def log_run(entry):
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    with RUNS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def turn(text, state, cfg):
    ad = adapter(cfg)
    workdir = expand(state["workdir"])
    result = ad.run(text, state.get("session_id"), workdir, state.get("auto", "low"),
                    expand(cfg["agent_prompt"]), cfg["timeout"])
    protected = [expand(p) for p in cfg["protected"]]
    bad = [p for p in result["edits"] if any(inside(edit_path(p, workdir), q) for q in protected)]
    entry = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "adapter": cfg["adapter"], "model": result.get("model"), "auto": state.get("auto", "low"),
        "ok": result["ok"], "session_id": result.get("session_id"), "seconds": result.get("seconds"),
        "usage": result.get("usage"), "edits": len(result["edits"]), "protected_edits": len(bad),
        "message": text.strip().replace("\n", " ")[:120],
    }
    if result.get("error"):
        entry["error"] = result["error"][-300:]
    log_run(entry)
    result["bad"] = bad
    return result


def render(res, state, workdir):
    lines = []
    if res.get("reply") is not None:
        lines.append(res["reply"])
    if res.get("error"):
        lines.append(f"后台 Agent 这一轮出错：{res['error']}")
    lines += ["", "---",
              f"baton: {'成功' if res['ok'] else '失败'} · {res.get('model')} · {res.get('seconds') or 0:.0f}s"
              f" · 权限 {state.get('auto', 'low')} · 改动文件 {len(res['edits'])} 个"]
    if res.get("note"):
        lines.append(f"说明：{res['note']}")
    if res.get("warn"):
        lines.append(f"提示：{res['warn']}")
    for p in res["edits"][:50]:
        lines.append(f"  改动: {str(p).replace(str(workdir) + '/', '')}")
    if state.get("auto") == "medium":
        for c in res.get("commands", [])[:20]:
            lines.append(f"  命令: {c}")
    if res.get("bad"):
        lines.append("警告：后台 Agent 改了受保护目录里的文件，请核对：")
        lines += [f"  {p}" for p in res["bad"]]
    return "\n".join(lines)


def do_start(text, cfg, owner=None, auto=None, force=False):
    if active_state() and not force:
        die(f"已有进行中的接力 {active_state().get('session_id')}。继续发消息即可；确定要新开加 --force。")
    state = {"session_id": None, "owner": owner, "auto": auto or cfg.get(cfg["adapter"], {}).get("auto", "low"),
             "workdir": str(expand(cfg["workdir"]) if cfg["workdir"] else Path.cwd())}
    res = turn(text, state, cfg)
    if res["ok"] and res.get("session_id"):
        state.update(session_id=res["session_id"], started=dt.datetime.now().isoformat(timespec="seconds"), turns=1)
        save_json(STATE, state)
    elif res["ok"]:
        res["warn"] = "接力没开起来：后台没返回会话号，后续消息不会转发。"
    return res, state


def do_say(text, cfg):
    state = active_state()
    if not state:
        die("没有进行中的接力，先 start。")
    res = turn(text, state, cfg)
    state["turns"] = state.get("turns", 0) + 1
    state["last"] = dt.datetime.now().isoformat(timespec="seconds")
    save_json(STATE, state)
    return res, state


def do_end():
    state = active_state()
    if not state:
        return "没有进行中的接力。"
    state["ended"] = dt.datetime.now().isoformat(timespec="seconds")
    save_json(STATE, state)
    return f"接力已结束，共 {state.get('turns')} 轮。"


def doctor():
    """Print one line per check and return the number of problems."""
    rows = []
    v = sys.version_info
    rows.append((True, f"Python {v.major}.{v.minor}") if v >= (3, 9) else
                (False, f"Python {v.major}.{v.minor} 太旧，需要 3.9 以上"))
    if not CONFIG.exists():
        rows.append((True, f"没有配置文件 {CONFIG}，用默认值"))
    elif isinstance(load_json(CONFIG), dict):
        rows.append((True, f"配置文件能解析：{CONFIG}"))
    else:
        rows.append((False, f"配置文件解析不了（不是合法的 JSON 对象）：{CONFIG}，现在用的是默认值"))
    cfg = config()
    name = cfg["adapter"]
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        mod = importlib.import_module(f"adapters.{name}")
    except ImportError:
        mod = None
        rows.append((False, f"没有名为 {name} 的适配器（scripts/adapters/{name}.py）"))
    if mod:
        rows.append((True, f"后台适配器：{name}"))
        ad = mod.Adapter(cfg.get(name, {}))
        rows += ad.checks() if hasattr(ad, "checks") else []
    if cfg["workdir"] and not expand(cfg["workdir"]).is_dir():
        rows.append((False, f"配置里的 workdir 不存在：{cfg['workdir']}"))
    prompt = expand(cfg["agent_prompt"])
    rows.append((True, f"agent_prompt 文件在：{prompt}") if prompt.is_file() else
                (False, f"agent_prompt 文件不存在：{prompt}（把模板复制过去，或从配置里删掉这一项用自带模板）"))
    s = active_state()
    if s:
        rows.append((False, f"有一个没结束的接力（会话 {s.get('session_id')}，开始于 {s.get('started')}，"
                            f"共 {s.get('turns')} 轮）。确定不用了就运行 baton.py end"))
    else:
        rows.append((True, "没有残留的接力"))
    for ok, msg in rows:
        print(f"[{'正常' if ok else '问题'}] {msg}")
    bad = sum(1 for ok, _ in rows if not ok)
    print(f"有 {bad} 项问题。" if bad else "全部正常。")
    return bad


def main():
    ap = argparse.ArgumentParser(description="baton：把整个会话交给后台 Agent 接力")
    ap.add_argument("cmd", choices=["start", "say", "status", "end", "auto", "doctor"])
    ap.add_argument("text", nargs="?")
    ap.add_argument("-f", "--file")
    ap.add_argument("--from-history", action="store_true")
    ap.add_argument("--auto", choices=["low", "medium"])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd == "doctor":
        sys.exit(1 if doctor() else 0)
    cfg = config()

    if a.cmd == "status":
        s = load_json(STATE)
        print(json.dumps(s, ensure_ascii=False, indent=2) if s else "没有接力记录。")
        return
    if a.cmd == "end":
        print(do_end())
        return
    if a.cmd == "auto":
        state = active_state()
        if not state or a.text not in ("low", "medium"):
            die("用法：baton.py auto low|medium（需要进行中的接力）")
        state["auto"] = a.text
        save_json(STATE, state)
        print(f"权限已改为 {a.text}，下一轮起生效。")
        return

    owner = None
    if a.cmd == "start" and a.from_history:
        text, owner = latest_request()
        if not text:
            die("钩子没记到用户的请求。请用户把请求再发一遍。")
    elif a.file:
        text = Path(a.file).expanduser().read_text(encoding="utf-8")
    else:
        text = a.text or ""
    if not text.strip():
        die("没有消息内容")

    res, state = do_start(text, cfg, owner, a.auto, a.force) if a.cmd == "start" else do_say(text, cfg)
    print(render(res, state, expand(state["workdir"])))
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
