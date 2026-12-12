"""claude adapter: runs the Claude Code CLI (`claude -p`) in the background
against any Anthropic-compatible endpoint (DeepSeek, Kimi, ...).

Config (config.json -> "claude"):
  base_url      the endpoint's Anthropic-compatible address
  model         model id, passed to --model and the ANTHROPIC_*_MODEL variables
  haiku_model   optional; model for haiku-tier background calls (default: model)
  api_key       the endpoint's key, or
  api_key_cmd   a shell command printing it (e.g. from the keychain)
  auto          default permission level: low (edit tools only) | medium (also Bash)
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

DROP_ENV = ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_SESSION_ID")
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
NO_TOOL_LOG = "claude 的 json 输出里没有工具调用记录，改动文件和命令列不出来，请自己核对"


def key_from_cmd(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def parse(out):
    """The result object and, when the output is the full message list
    (as with --verbose), the tool calls in it; None when there is no list."""
    data = None
    try:
        data = json.loads(out.strip())
    except json.JSONDecodeError:
        for line in reversed(out.splitlines()):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    messages = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    result = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("type") == "result"), None)
    if not isinstance(data, list):
        return result, None
    calls = []
    for m in messages:
        msg = m.get("message") if isinstance(m, dict) and m.get("type") == "assistant" else None
        for b in (msg.get("content") or []) if isinstance(msg, dict) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                calls.append((b.get("name"), b.get("input") or {}))
    return result, calls


class Adapter:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bin = shutil.which("claude") or "claude"

    def key(self):
        if self.cfg.get("api_key"):
            return str(self.cfg["api_key"]).strip()
        cmd = self.cfg.get("api_key_cmd")
        return key_from_cmd(cmd) if cmd else ""

    def missing(self, key):
        out = []
        if not self.cfg.get("base_url"):
            out.append("没配接口地址（claude.base_url）")
        if not self.cfg.get("model"):
            out.append("没配模型（claude.model）")
        if not key:
            out.append("没有 Key（claude.api_key 为空，api_key_cmd 也没取到）")
        return out

    def checks(self):
        """Rows for `baton.py doctor`: (ok, message)."""
        found = shutil.which("claude")
        rows = [(True, f"后台命令 claude：{found}") if found else
                (False, "没找到 claude 命令：先安装 Claude Code 命令行，并确认它在 PATH 里")]
        base, model = self.cfg.get("base_url"), self.cfg.get("model")
        rows.append((True, f"接口地址：{base}") if base else (False, "没配接口地址（claude.base_url）"))
        rows.append((True, f"模型：{model}") if model else (False, "没配模型（claude.model）"))
        if self.cfg.get("api_key"):
            rows.append((True, "Key 已写在配置里（claude.api_key）"))
        elif self.cfg.get("api_key_cmd"):
            rows.append((True, "api_key_cmd 能取到 Key") if self.key() else (False, "api_key_cmd 的输出是空的"))
        else:
            rows.append((False, "没有 Key：在配置里写 claude.api_key，或写 claude.api_key_cmd 取 Key"))
        return rows

    def env(self, model, key):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_") and k not in DROP_ENV}
        env.update({
            "ANTHROPIC_BASE_URL": self.cfg["base_url"],
            "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": self.cfg.get("haiku_model") or model,
            # Without this the CLI puts a per-request marker at the very start of
            # the system prompt, so the endpoint's prefix cache never hits.
            "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
            "BATON_CHILD": "1",
        })
        return env

    def command(self, text, session_id, auto, prompt_file, model):
        # A prompt that starts with "-" would be read as an option, so it goes after "--".
        cmd = [self.bin, "-p"] + ([] if text.startswith("-") else [text])
        # --verbose turns the json output into the full message list, so edited files
        # and commands can be listed in the footer (and protected paths flagged).
        cmd += ["--model", model, "--output-format", "json", "--verbose", "--permission-mode", "acceptEdits"]
        if prompt_file and Path(prompt_file).exists():
            cmd += ["--append-system-prompt-file", str(prompt_file)]
        # User-level settings are skipped so their env block cannot override the endpoint.
        cmd += ["--setting-sources", "project,local"]
        if auto == "medium":
            cmd += ["--allowedTools", "Bash"]
        if session_id:
            cmd += ["--resume", session_id]
        if text.startswith("-"):
            cmd += ["--", text]
        return cmd

    def run(self, text, session_id, workdir, auto, prompt_file, timeout):
        model = self.cfg.get("model") or ""
        res = {"ok": False, "reply": None, "error": None, "session_id": session_id, "usage": {},
               "seconds": 0.0, "edits": [], "commands": [], "model": model or "（未配模型）"}
        key = self.key()
        miss = self.missing(key)
        if miss:
            res["error"] = "claude 后台配置不全：" + "；".join(miss)
            return res
        if not Path(workdir).is_dir():
            res["error"] = f"工作目录不存在：{workdir}"
            return res
        t0 = time.time()
        try:
            r = subprocess.run(self.command(text, session_id, auto, prompt_file, model),
                               env=self.env(model, key), cwd=str(workdir), stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            res["error"] = f"没找到 claude 命令（{self.bin}）：先安装 Claude Code 命令行，并确认它在 PATH 里"
        except subprocess.TimeoutExpired:
            res["error"] = f"claude 超过 {timeout} 秒没答完，这一轮作废（可以调大配置里的 timeout）"
        res["seconds"] = time.time() - t0
        if res["error"]:
            return res

        result, calls = parse(r.stdout or "")
        if result is None:
            tail = ((r.stderr or "").strip() or (r.stdout or "").strip())[-500:]
            res["error"] = f"claude 出错（退出码 {r.returncode}）：{tail}" if tail else "claude 没有输出"
            return res
        res["session_id"] = result.get("session_id") or session_id
        usage = dict(result.get("usage") or {})
        if result.get("total_cost_usd") is not None:
            usage["cost_usd"] = result["total_cost_usd"]
        res["usage"] = usage
        body = result.get("result")
        if result.get("is_error") or result.get("subtype", "success") != "success":
            detail = body or "；".join(str(e) for e in result.get("errors") or []) or result.get("subtype") or ""
            res["error"] = f"接口报错：{detail}" if result.get("subtype", "success") == "success" \
                else f"claude 没答完（{result.get('subtype')}）：{detail}"
            return res
        res.update(ok=True, reply=body or "")
        if calls is None:
            res["note"] = NO_TOOL_LOG
            return res
        edits, commands = [], []
        for name, inp in calls:
            path = inp.get("file_path") or inp.get("notebook_path")
            if name in EDIT_TOOLS and path:
                edits.append(path)
            elif name == "Bash" and inp.get("command"):
                commands.append(inp["command"].strip().replace("\n", " ")[:160])
        res.update(edits=sorted(set(edits)), commands=commands)
        return res
