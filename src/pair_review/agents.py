from __future__ import annotations

import os
import re
from typing import Any

SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")

# Declarative built-in agent metadata. Add or override an agent in
# .pair-review/wake.json instead of changing Python code.
AGENT_SPECS: dict[str, dict[str, Any]] = {
    "opencode": {
        "aliases": ("opencode-cli",),
        "sessionEnv": ("OPENCODE_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
        "detectEnv": ("OPENCODE_SESSION_ID",),
        "command": ["opencode", "run", "--session", "{session}", "--auto", "{prompt}"],
        "fallback": ["opencode", "run", "--continue", "--auto", "{prompt}"],
    },
    "claude": {
        "aliases": ("claude-code", "claudecode"),
        "sessionEnv": ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
        "detectEnv": ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDECODE"),
        "command": ["claude", "-p", "--permission-mode", "auto", "--resume", "{session}", "{prompt}"],
        "fallback": ["claude", "-p", "--permission-mode", "auto", "--continue", "{prompt}"],
    },
    "codex": {
        "aliases": ("codex-cli",),
        "sessionEnv": ("CODEX_SESSION_ID", "CODEX_THREAD_ID", "PAIR_REVIEW_SESSION_ID"),
        "detectEnv": ("CODEX_SESSION_ID", "CODEX_THREAD_ID"),
        "command": ["codex", "exec", "--sandbox", "workspace-write", "resume", "{session}", "{prompt}"],
        "fallback": ["codex", "exec", "--sandbox", "workspace-write", "resume", "--last", "{prompt}"],
    },
    "qwen": {
        "aliases": ("qwen-code", "qwencode"),
        "sessionEnv": ("QWEN_CODE_SESSION_ID", "QWEN_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
        "detectEnv": ("QWEN_CODE_SESSION_ID", "QWEN_SESSION_ID"),
        "command": ["qwen", "-p", "{prompt}", "--resume", "{session}", "--approval-mode", "auto-edit", "--allowed-tools", "run_shell_command"],
        "fallback": ["qwen", "-p", "{prompt}", "--continue", "--approval-mode", "auto-edit", "--allowed-tools", "run_shell_command"],
    },
}


def _alias_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for name, spec in AGENT_SPECS.items():
        mapping[name] = name
        for alias in spec.get("aliases", ()):
            mapping[str(alias).lower()] = name
    return mapping


_ALIASES = _alias_map()


def canonical_agent(agent: Any) -> str:
    if not isinstance(agent, str):
        return ""
    name = agent.strip().lower()
    return _ALIASES.get(name, name)


def default_adapters() -> dict[str, dict[str, list[str]]]:
    adapters: dict[str, dict[str, list[str]]] = {}
    for name, spec in AGENT_SPECS.items():
        adapter: dict[str, list[str]] = {"command": list(spec["command"])}
        if "fallback" in spec:
            adapter["fallback"] = list(spec["fallback"])
        adapters[name] = adapter
    return adapters


def detect_agent() -> str:
    configured = os.environ.get("PAIR_REVIEW_AGENT", "").strip()
    if configured:
        return canonical_agent(configured)
    for name in ("opencode", "qwen", "claude", "codex"):
        for key in AGENT_SPECS[name].get("detectEnv", ()):
            if os.environ.get(key, "").strip():
                return name
    return "terminal-agent"


def resolve_agent(agent: str | None) -> str:
    if agent and agent.strip():
        return canonical_agent(agent)
    return detect_agent()


def resolve_session(agent: str, session: str | None = None) -> str | None:
    if session is not None:
        value = session.strip()
        return value if value else None
    spec = AGENT_SPECS.get(canonical_agent(agent))
    keys = spec.get("sessionEnv", ("PAIR_REVIEW_SESSION_ID",)) if spec else ("PAIR_REVIEW_SESSION_ID",)
    for key in keys:
        value = os.environ.get(key, "").strip()
        if value and SESSION_RE.fullmatch(value):
            return value
    return None
