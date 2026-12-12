"""Adapters: one module per background agent CLI.

Each module defines `Adapter(cfg)` with
    run(text, session_id, workdir, auto, prompt_file, timeout) -> dict
returning: ok, reply, error, session_id, usage, seconds, edits (paths),
commands (shell commands run), model, and optionally note (one line shown
in the footer, e.g. a model switch or why edits could not be listed).

Optionally, `checks() -> [(ok, message), ...]` adds adapter-specific rows to
`baton.py doctor` (command on PATH, key present, required settings).
"""
