# claude-baton

**给 Claude Code 用户用的：主模型用不了的时候，你留在原来的会话里，活交给后台另一个 Agent 命令行接着干。** 后台需要你自己准备一个：Factory 的 droid，或者用 Claude Code 命令行接一个 Anthropic 兼容接口（比如 DeepSeek、Kimi）。
*For Claude Code users: when your main model is unavailable, stay in the same session and let a background agent CLI do the work: Factory's droid, or Claude Code itself pointed at any Anthropic-compatible API.* [English below](#english)

个人项目，不是 Anthropic 官方出品。*Not an official Anthropic project.*

## 它解决什么

额度用完、渠道断了，常见做法是切到别的模型继续。切过去之后，你会发现两个问题：

- 新模型接不住你的那套规则、skill 和习惯，干出来的东西不对味。
- 有的渠道在 Claude Code 里根本接不进去，可它自家的命令行是能用的。

baton 的做法：你留在原来的 Claude Code 会话里，活交给后台的 Agent 命令行去干。你发的每条消息由钩子**原样**转过去，它的回复原样显示回来。前台模型只负责展示，碰不到你的原话。

## 怎么来的

我自己的主渠道额度用完以后，另一个渠道在客户端里被平台拦了，发什么都报错。查下来，这个平台不支持外部客户端直接接，但它官方的命令行可以在后台跑。于是改成：客户端里留一个便宜的模型当前台，活交给官方命令行。

第一版让前台模型自己转发，跑了一篇文章的完整流程，问题全出在转发这一层：它会改写我的原话、往消息里加自己的意见、还自己开了子会话，越转越慢。后来改成由钩子程序转发，前台模型不经手。再测一轮，13 轮回复贴出来的内容和后台原文逐字一致。

## 前提

- Python 3.9 以上。
- Claude Code 里还要留一个能用的模型当前台。它只负责执行 `/baton`、把后台的回复贴出来，不干活，用便宜的就行。主模型用不了时，先在 Claude Code 里换到这个模型，再开始接力。
- 一个后台 Agent 命令行，二选一：
  - **droid**（默认）：Factory 出品的 Agent 命令行。怎么装、API Key 去哪拿，见 Factory 官方文档（docs.factory.ai）。Key 放在环境变量 `FACTORY_API_KEY` 里，或者在配置里用 `api_key_cmd` 写一条取 Key 的命令（比如从钥匙串取）。
  - **claude 后台**：用你已经装好的 Claude Code 命令行（`claude`）在后台干活，但请求发到另一个接口。需要一个 Anthropic 兼容接口的地址和 Key，DeepSeek、Kimi 等都提供这种接口，地址和模型名以对方文档为准。怎么配见下面的「切换到 claude 后台」。

## 安装

### 方式一：用 /plugin 安装（推荐）

在 Claude Code 里依次输入：

```
/plugin marketplace add dugujun123/claude-baton
/plugin install claude-baton@claude-baton
```

装好后按提示重启或重新加载插件。

### 方式二：克隆仓库（备选）

```bash
git clone https://github.com/dugujun123/claude-baton ~/claude-baton
```

加载插件（任选一种）：

- 命令行：`claude --plugin-dir ~/claude-baton`
- 桌面客户端：在 `~/.claude/settings.json` 的 `env` 里加 `"CLAUDE_CODE_PLUGIN_DIRS": "/Users/你/claude-baton"`，重启客户端。

### 配置文件（可选）

不复制配置也能用。没有配置文件时用默认值跑：后台用 droid，权限 `low`，每轮附给后台的说明文件用仓库自带的模板。

想改设置时再复制。复制了配置就把模板也一起复制，因为示例配置里的 `agent_prompt` 指向 `~/.config/baton/agent_prompt.md`：

```bash
mkdir -p ~/.config/baton
cp ~/claude-baton/config.example.json ~/.config/baton/config.json
cp ~/claude-baton/templates/agent_prompt.md ~/.config/baton/agent_prompt.md   # 可以写上你自己的规则路径
```

用 /plugin 装的，这两个文件可以从 GitHub 仓库页面下载。

### 切换到 claude 后台

在 `~/.config/baton/config.json` 里写（只写要改的字段就行，其余用默认值）：

```json
{
  "adapter": "claude",
  "claude": {
    "base_url": "https://api.deepseek.com/anthropic",
    "model": "deepseek-chat",
    "api_key_cmd": "security find-generic-password -s deepseek -w"
  }
}
```

- `base_url` 和 `model` 换成你用的接口给的地址和模型名。
- Key 可以直接写在 `api_key` 里，也可以用 `api_key_cmd` 写一条取 Key 的命令。后者更稳妥，Key 不落在配置文件里。
- `haiku_model` 可选：Claude Code 内部一些轻量调用用的模型，不写就和 `model` 一样。
- 后台的 claude 不加载你的用户级设置（`~/.claude/settings.json`），免得那里的环境变量把接口地址盖掉；工作目录里的项目设置照常加载。
- 这个后台拿不到改动清单：页脚的「改动文件」会是 0 个，并多一行说明，改了什么请自己核对，受保护目录的警告在这个后台下也不会出现。
- 权限 `low` 只允许改文件，`medium` 再放开 Bash。

### 自检

```bash
python3 ~/claude-baton/scripts/baton.py doctor
```

或者在 Claude Code 里输入 `/baton doctor`，让前台模型替你跑。它检查 Python 版本、后台命令在不在 PATH 里、Key 有没有、配置能不能解析、说明文件在不在、有没有没结束的接力，每项一行，有问题时退出码不是 0：

```
[正常] Python 3.12
[正常] 没有配置文件 /Users/你/.config/baton/config.json，用默认值
[正常] 后台适配器：droid
[正常] 后台命令 droid：/opt/homebrew/bin/droid
[问题] 没有 Key：设好环境变量 FACTORY_API_KEY，或在配置里写 droid.api_key_cmd
[正常] agent_prompt 文件在：/Users/你/claude-baton/templates/agent_prompt.md
[正常] 没有残留的接力
有 1 项问题。
```

注意：在终端里跑看到的是终端的环境变量。桌面客户端启动的钩子不一定拿得到你在 shell 配置里设的 `FACTORY_API_KEY`，这种情况用 `api_key_cmd` 最稳。

## 用法

1. 照常把请求发给 Claude Code。
2. 输入 `/baton`。前台模型确认这件活后台做得了，就开始接力（第一轮会读你的规则文件，可能要几分钟）。
3. 之后正常聊天。每条消息原样转给后台，回复末尾有一行页脚：结果、模型、耗时、权限档、改了哪些文件。
4. 想跟前台模型说话，消息以 `//` 开头；想结束，发「结束接力」。

权限：默认 `low`，后台只能用编辑工具改文件。要装依赖、构建、跑会写文件的脚本时，开场或中途切到 `medium`（`baton.py auto medium`），页脚会列出它跑过的命令。

上次没发「结束接力」就关了窗口，下次开始时会提示已有进行中的接力。前台模型会先用 `baton.py status` 给你看那条接力，再问你要不要加 `--force` 新开一条。

## 验证第一次接力

1. 在一个测试目录里打开 Claude Code，发一句：`在当前目录新建 hello.md，里面写一行：接力成功`
2. 输入 `/baton`，等第一轮跑完。
3. 跑通的样子：先是后台 Agent 的回复，末尾是这样的页脚（模型和耗时以实际为准）：

```
（后台 Agent 的回复）

---
baton: 成功 · claude-opus-5-5 · 48s · 权限 low · 改动文件 1 个
  改动: hello.md
```

用 claude 后台时，页脚里的模型是你配的模型，改动文件一样会列出来。

4. 再发一句「hello.md 里写了什么」，这次回复同样带页脚，说明钩子在转发。最后发「结束接力」。

页脚是「失败」，或者多一行「提示：接力没开起来」，先跑一遍自检。

## 记录了什么

- 钩子会把你发的每条消息记到 `~/.config/baton/history.json`，只留最近 10 条，没开接力时也记。用途是 `/baton` 开场时从这里取你最近一条请求的原话。
- 每轮接力的摘要（时间、模型、耗时、改动文件数、消息前 120 个字）追加到 `~/.config/baton/runs.jsonl`，当前接力的状态在 `~/.config/baton/state.json`。
- 这些文件都只在本机，不上传。

## 配置（`~/.config/baton/config.json`）

| 字段 | 作用 |
|---|---|
| `adapter` | 用哪个后台 Agent：`droid` 或 `claude`，对应 `scripts/adapters/<名字>.py` |
| `workdir` | 后台的工作目录，留空就用开始接力时的目录 |
| `agent_prompt` | 每轮附给后台 Agent 的说明文件，写你的规则在哪、哪些目录只读 |
| `protected` | 后台改到这些目录里的文件时，页脚给出警告 |
| `display` | `context`：前台模型原样贴回复（默认）；`block`：钩子直接显示，不经前台模型 |
| `end_words` | 结束接力的词 |
| `suggest_cmd` | 可选。一条命令，返回 0 时，前台模型会在动手前先问你要不要接力（比如判断当前用的是不是某个渠道） |
| `timeout` | 后台每轮最多跑多少秒，默认 840 |
| `droid.model` / `fallback_model` | 主模型；撞上用量上限时这一轮换用的模型 |
| `droid.api_key_cmd` | 可选。取 Factory Key 的命令，不写就用环境变量 `FACTORY_API_KEY` |
| `claude.base_url` / `model` / `haiku_model` | 接口地址；模型；轻量调用用的模型（可选） |
| `claude.api_key` / `api_key_cmd` | 接口的 Key，或取 Key 的命令 |
| `droid.auto` / `claude.auto` | 默认权限档，`low` 或 `medium` |
## 后台 Agent 做不了的

- 看截图、图片（客户端里的图片传不过去，存成本地文件写路径可以）。
- 只在 Claude Code 里才有的工具：MCP、页面发布、提问弹窗。
- 读 Claude Code 的会话记录。

## 已测与未测

- 作者自用版在 macOS、Claude 桌面客户端、droid 适配器下实测过：一篇文章从选题到成稿的完整写作流程，以及改文件、跑命令的非写作活。开源版是从自用版整理出来的，做过冒烟测试（开场、转发、`//` 旁路、其他会话不受影响、结束、改动清单）。
- 自动化测试 168 条，不需要 droid、claude 和任何 API Key，后台一律用假子进程代替：`pip install -r requirements-dev.txt && python3 -m pytest`。
- claude 后台在 macOS 上真机测过：经本机网关接 Gemini 3.8 Flash，开始、续聊、建文件、结束都走通，页脚能列出改动文件；DeepSeek、Kimi 的接口还没实测。`/plugin` 安装实测能装上，命令名是 `/claude-baton:baton`，直接打 `/baton` 也能用。`display: block` 模式、Linux 下的实际使用未测。欢迎提适配器：在 `scripts/adapters/` 下实现一个 `Adapter.run()`，接口写在 `scripts/adapters/__init__.py`。

## 更新记录

### 0.2.0（2026-12-11）

- 新增 claude 后台（`scripts/adapters/claude.py`）：用 Claude Code 命令行在后台接任意 Anthropic 兼容接口，配置示例见 `config.example.json`
- 新增自检命令 `baton.py doctor`（Claude Code 里输入 `/baton doctor` 也行）：逐项检查 Python、后台命令、Key、配置、说明文件、残留接力
- 支持用 `/plugin marketplace add` 和 `/plugin install` 安装（新增 `.claude-plugin/marketplace.json`）
- README 重写第一屏、前提、安装和用法：写清前台模型、后台怎么准备、配置可选、怎么验证第一次接力、本机记录了什么
- skill 补上开始步骤：第一轮命令放到后台跑，等结果出来再贴；遇到没结束的旧接力，先看状态再问要不要 `--force`
- 页脚里适配器的附加说明统一用「说明：」开头（原来写的是「换模型:」）
- 配置文件是合法 JSON 但不是对象时，回落到默认值，不再报错
- 插件带前缀的写法 `/claude-baton:baton` 也认作开始接力
- 自动化测试增加到 168 条

### 0.1.1（2026-12-11）

- 同时开着多个 Claude Code 窗口时，接力绑定到输入 `/baton` 的那个窗口，不会再拿走另一个窗口刚说的话
- 受保护目录告警认得 `~` 和相对路径
- 开始接力时后台没返回会话号，页脚会提示接力没开起来
- 错误信息里出现 429 不再一律换模型，只认 HTTP 状态码那种写法
- 没装 droid 时给出明确提示，不再打出 Python 报错
- 新增 116 条自动化测试

### 0.1.0

- 首个开源版本

## 许可

MIT

## 其他作品

- [claude-niang-desktop](https://github.com/dugujun123/claude-niang-desktop)：Claude 娘桌宠，待在桌面上跟着 Claude Code 干活
- [claude-pet](https://github.com/dugujun123/claude-pet)：Claude 娘侧边宠物，待在 Claude Code 侧边
- [claude-niang-stickers](https://github.com/dugujun123/claude-niang-stickers)：Claude 娘表情包 16 张

---

## English

**claude-baton** is for Claude Code users. When your main model is unavailable, you stay in your Claude Code session and a background agent CLI does the work. You bring the background agent: Factory's `droid`, or the Claude Code CLI itself pointed at any Anthropic-compatible API (DeepSeek, Kimi and others offer one).

- A `UserPromptSubmit` hook forwards every message **verbatim** to the background agent and hands its reply back. The front model only displays it, so it cannot reword your request or add its own opinions.
- Your instructions file (`agent_prompt`) is attached every turn, so your rules, skills and conventions survive the model change.
- The relay is bound to the session that started it; other sessions are untouched. `//` talks to the front model, `结束接力` / `end relay` stops.
- A footer lists the model, time, permission level and every file the agent edited, with a warning for protected paths.

**Why:** when one channel stopped working inside the client, its official CLI still worked in the background. Letting the front model relay messages failed: it reworded prompts, injected its own notes and spawned extra sessions. Moving the relay into a hook fixed it: in testing, 13 of 13 replies matched the background output exactly.

**Prerequisites:**
- Python 3.9+.
- A model that still works inside Claude Code, as the front model. It only runs `/baton` and pastes replies, so a cheap one is fine. Switch to it in Claude Code before starting the relay.
- One background agent CLI:
  - `droid` (default): Factory's agent CLI. For installation and where to get the API key, see Factory's official docs (docs.factory.ai). Put the key in `FACTORY_API_KEY`, or set `api_key_cmd` to a command that prints it.
  - `claude` backend: the Claude Code CLI you already have, sending requests to another endpoint. You need the address and key of an Anthropic-compatible API; check the provider's docs for the address and model names.

**Install:**
- Recommended, inside Claude Code: `/plugin marketplace add dugujun123/claude-baton`, then `/plugin install claude-baton@claude-baton`, then restart or reload plugins when prompted.
- Alternative: `git clone https://github.com/dugujun123/claude-baton ~/claude-baton` and load it with `claude --plugin-dir ~/claude-baton` (or `CLAUDE_CODE_PLUGIN_DIRS` in `~/.claude/settings.json` `env` for the desktop app).
- The config file is optional. Without one, defaults are used: droid backend, permission `low`, the bundled `agent_prompt` template. To customise, copy `config.example.json` to `~/.config/baton/config.json`, and also copy `templates/agent_prompt.md` to `~/.config/baton/agent_prompt.md`, because the example config points there.

**Switch to the claude backend:** in `~/.config/baton/config.json` set `"adapter": "claude"` and a `"claude"` block with `base_url`, `model` and `api_key` or `api_key_cmd` (optional `haiku_model`; see `config.example.json`). The background `claude` skips your user-level settings (`~/.claude/settings.json`) so their `env` cannot override the endpoint; project settings in the working directory still load. This backend cannot list edited files: the footer shows 0 edited files plus a note, and protected-path warnings do not fire. `low` allows edit tools only; `medium` adds Bash.

**Check your setup:** `python3 ~/claude-baton/scripts/baton.py doctor`, or type `/baton doctor` in Claude Code. One line per check (Python version, backend command on PATH, key present or `api_key_cmd` output non-empty, config parses, `agent_prompt` exists, no leftover relay); exits non-zero when anything is wrong. Run from a terminal it sees your shell's environment; hooks started by the desktop app may not, so `api_key_cmd` is the safest way to supply a key.

**Use:** send your request, type `/baton`, then keep chatting. Permission level `low` (edit tools only) by default; switch to `medium` with `baton.py auto medium` when the agent needs to run commands that write files. If a previous relay was never ended, the front model shows it with `baton.py status` and asks before starting a new one with `--force`.

**Verify the first relay:** in a scratch directory send `create hello.md here containing one line: relay works`, type `/baton`, and wait for the first turn. Success looks like the agent's reply followed by:

```
---
baton: 成功 · claude-opus-5-5 · 48s · 权限 low · 改动文件 1 个
  改动: hello.md
```

With the claude backend the footer shows the model you configured, and edited files are listed the same way. Send one more message to see the hook forward it, then `end relay`. If the footer says `失败` or adds `提示：接力没开起来`, run the doctor.

**What is stored locally:** the hook records your last 10 messages in `~/.config/baton/history.json`, also when no relay is running, so `/baton` can start from your exact words. Each turn appends a summary (time, model, duration, edit count, first 120 characters of the message) to `runs.jsonl`; the current relay lives in `state.json`. Nothing is uploaded.

**Can't relay:** images in the chat, Claude Code–only tools (MCP, page publishing, question dialogs), reading Claude Code transcripts.

**Tested:** the author's own version on macOS, Claude desktop app, droid adapter (a full writing workflow plus file and command tasks); this open version is a cleaned-up extract with a smoke test. The claude backend was run for real on macOS through a local gateway to Gemini 3.8 Flash (start, follow-up, file edit, end; the footer lists edited files); DeepSeek and Kimi endpoints are not tested yet. Installing via `/plugin` works; the command is `/claude-baton:baton`, and plain `/baton` also resolves to it. Untested: `display: block`, real use on Linux.

**Tests:** 168 automated tests, no droid, claude or API key needed (background agents are fake subprocesses): `pip install -r requirements-dev.txt && python3 -m pytest`.

**0.2.0:** new claude backend for any Anthropic-compatible API; `baton.py doctor` (or `/baton doctor`); install with `/plugin`; rewritten README first screen, prerequisites, install and usage; the skill runs the first turn in the background and asks before `--force`; adapter notes in the footer start with `说明：`; a config that is valid JSON but not an object falls back to defaults; `/claude-baton:baton` also starts a relay. Adapter contract: `scripts/adapters/__init__.py`.

**0.1.1:** the relay binds to the window where you typed `/baton`, even with several windows open; protected-path warnings understand `~` and relative paths; a missing session id or a missing `droid` binary is reported in plain words; a 429 only triggers the fallback model when it reads like an HTTP status.

License: MIT
