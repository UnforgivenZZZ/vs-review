from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

PROMPT = (
    "[pair-review] Reviewer published new feedback for proposal {proposal} "
    "(proposal revision {proposalRevision}). Call the pair-review feedback tool for this "
    "proposal, reply to all new comments with reply/reply_thread, and write a complete "
    "candidate and call revise if changes are requested. Only submitted decisions are "
    "approval; this message is not approval. Do not delete files. When finished, end your "
    "turn without polling."
)

AGENT_ALIASES = {
    "opencode": "opencode",
    "opencode-cli": "opencode",
    "claude": "claude",
    "claude-code": "claude",
    "claudecode": "claude",
    "codex": "codex",
    "codex-cli": "codex",
    "qwen": "qwen",
    "qwen-code": "qwen",
    "qwencode": "qwen",
}

DEFAULT_ADAPTERS: dict[str, dict[str, list[str]]] = {
    "opencode": {
        "command": ["opencode", "run", "--session", "{session}", "--auto", "{prompt}"],
        "fallback": ["opencode", "run", "--continue", "--auto", "{prompt}"],
    },
    "claude": {
        "command": ["claude", "-p", "--resume", "{session}", "{prompt}"],
        "fallback": ["claude", "-p", "--continue", "{prompt}"],
    },
    "codex": {
        "command": ["codex", "exec", "--sandbox", "workspace-write", "resume", "{session}", "{prompt}"],
        "fallback": ["codex", "exec", "--sandbox", "workspace-write", "resume", "--last", "{prompt}"],
    },
    "qwen": {
        "command": ["qwen", "-p", "{prompt}", "--resume", "{session}"],
        "fallback": ["qwen", "-p", "{prompt}", "--continue"],
    },
}

SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")


def canonical_agent(agent: Any) -> str:
    if not isinstance(agent, str):
        return ""
    name = agent.strip().lower()
    return AGENT_ALIASES.get(name, name)


def _root(root: str | Path) -> Path:
    return Path(root).resolve()


def _wake_dir(root: str | Path) -> Path:
    return _root(root) / ".pair-review" / "wake"


def outbox_dir(root: str | Path) -> Path:
    return _wake_dir(root) / "outbox"


def log_path(root: str | Path) -> Path:
    return _wake_dir(root) / "wake.log"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_json(file: Path, value: Any) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(f".{file.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, file)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _log(root: str | Path, message: str) -> None:
    try:
        file = log_path(root)
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as stream:
            stream.write(f"{_now()} {message}\n")
    except OSError:
        pass


def _validate_command(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{label} must be a non-empty list of strings")
    return list(value)


def _normalize_adapter(value: Any, name: str) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        raise ValueError(f"Adapter {name} must be an object")
    adapter = {"command": _validate_command(value.get("command"), f"Adapter {name} command")}
    if value.get("fallback") is not None:
        adapter["fallback"] = _validate_command(value.get("fallback"), f"Adapter {name} fallback")
    return adapter


def load_config(root: str | Path) -> dict[str, Any]:
    workspace = _root(root)
    user: dict[str, Any] = {}
    file = workspace / ".pair-review" / "wake.json"
    if file.exists():
        try:
            loaded = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Invalid wake config: {error}") from None
        if not isinstance(loaded, dict):
            raise ValueError("Invalid wake config: expected an object")
        user = loaded
    enabled = user.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid wake config: enabled must be a boolean")
    prompt = user.get("prompt", PROMPT)
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Invalid wake config: prompt must be a non-empty string")
    adapters: dict[str, dict[str, list[str]]] = {
        name: {key: list(value) for key, value in adapter.items()}
        for name, adapter in DEFAULT_ADAPTERS.items()
    }
    overrides = user.get("adapters", {})
    if not isinstance(overrides, dict):
        raise ValueError("Invalid wake config: adapters must be an object")
    for raw_name, value in overrides.items():
        name = canonical_agent(raw_name)
        if not name:
            raise ValueError("Invalid wake config: empty adapter name")
        if value is None or value is False or (isinstance(value, dict) and value.get("disabled")):
            adapters.pop(name, None)
            continue
        adapters[name] = _normalize_adapter(value, name)
    if isinstance(user.get("disableAgents"), list):
        for raw_name in user["disableAgents"]:
            adapters.pop(canonical_agent(raw_name), None)
    return {"enabled": enabled, "prompt": prompt, "adapters": adapters}


def resolve_adapter(agent: Any, config: dict[str, Any]) -> dict[str, list[str]] | None:
    return config["adapters"].get(canonical_agent(agent))


def enqueue(root: str | Path, proposal: dict[str, Any], reason: str = "published") -> dict[str, Any] | None:
    if os.environ.get("PAIR_REVIEW_DISABLE_WAKE", "").lower() in ("1", "true", "yes"):
        return None
    try:
        config = load_config(root)
    except ValueError as error:
        _log(root, f"config error: {error}")
        return None
    if not config["enabled"] or resolve_adapter(proposal.get("agent"), config) is None:
        return None
    session = proposal.get("sessionId")
    if session is not None and not (isinstance(session, str) and SESSION_RE.fullmatch(session)):
        _log(root, f"invalid session for proposal {proposal.get('id')}")
        session = None
    event = {
        "version": 1,
        "id": str(uuid.uuid4()),
        "proposal": proposal["id"],
        "proposalRevision": proposal.get("proposalRevision", 1),
        "agent": proposal.get("agent"),
        "sessionId": session,
        "reason": reason,
        "status": "pending",
        "at": _now(),
    }
    _atomic_json(outbox_dir(root) / f"{event['at'].replace(':', '-').replace('.', '-')}-{event['id']}.json", event)
    return event


def _substitute(template: str, values: dict[str, Any]) -> str:
    result = template
    for key, value in values.items():
        result = result.replace("{" + key + "}", "" if value is None else str(value))
    return result


def command_for(event: dict[str, Any], config: dict[str, Any]) -> tuple[list[str], str]:
    adapter = resolve_adapter(event.get("agent"), config)
    if adapter is None:
        raise ValueError(f"No wake adapter configured for agent {event.get('agent')!r}")
    session = event.get("sessionId")
    if session is not None and not (isinstance(session, str) and SESSION_RE.fullmatch(session)):
        session = None
    template = adapter.get("command")
    if not session:
        fallback = adapter.get("fallback")
        if fallback:
            template = fallback
        elif template is None or any("{session}" in item for item in template):
            raise ValueError("No session ID and no fallback wake command configured")
    if template is None:
        raise ValueError("Wake adapter has no command")
    prompt = _substitute(
        config["prompt"],
        {
            "proposal": event.get("proposal"),
            "proposalRevision": event.get("proposalRevision"),
            "agent": event.get("agent"),
            "session": session,
        },
    )
    if not prompt.strip():
        raise ValueError("Wake prompt is empty")
    values = {
        "session": session,
        "prompt": prompt,
        "proposal": event.get("proposal"),
        "proposalRevision": event.get("proposalRevision"),
        "agent": event.get("agent"),
    }
    command = [_substitute(item, values) for item in template]
    if any("{session}" in item for item in command):
        raise ValueError("Wake command requires a session ID")
    return command, prompt


def _fail_events(root: str | Path, items: list[tuple[Path, dict[str, Any]]], error: str) -> None:
    for file, event in items:
        failed = {**event, "status": "failed", "error": error, "failedAt": _now()}
        try:
            _atomic_json(file, failed)
        except OSError:
            pass
        _log(root, f"proposal {event.get('proposal')} wake failed: {error}")


def _default_spawn(argv: list[str], root: str | Path, event: dict[str, Any]) -> subprocess.Popen[bytes]:
    workspace = _root(root)
    logs = _wake_dir(workspace) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    proposal = re.sub(r"[^A-Za-z0-9._-]", "_", str(event.get("proposal", "proposal")))[:64]
    path = logs / f"{proposal}-{int(time.time() * 1000)}.log"
    stream = path.open("ab")
    options: dict[str, Any] = {
        "cwd": str(workspace),
        "stdin": subprocess.DEVNULL,
        "stdout": stream,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "posix":
        options["start_new_session"] = True
    try:
        return subprocess.Popen(argv, **options)
    finally:
        stream.close()


def dispatch_once(
    root: str | Path,
    spawn: Callable[[list[str], Path, dict[str, Any]], Any] | None = None,
    running: set[str] | tuple[str, ...] | list[str] = (),
) -> list[dict[str, Any]]:
    workspace = _root(root)
    try:
        config = load_config(workspace)
    except ValueError as error:
        _log(workspace, f"config error: {error}")
        return []
    if not config["enabled"]:
        return []
    directory = outbox_dir(workspace)
    if not directory.exists():
        return []
    pending: list[tuple[Path, dict[str, Any]]] = []
    for file in directory.glob("*.json"):
        try:
            event = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(event, dict) or event.get("status", "pending") != "pending":
            continue
        if not isinstance(event.get("proposal"), str):
            continue
        pending.append((file, event))
    pending.sort(key=lambda item: (item[1].get("at", ""), item[0].name))
    groups: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for file, event in pending:
        groups.setdefault(event["proposal"], []).append((file, event))
    active = set(running)
    runner = spawn or _default_spawn
    dispatched: list[dict[str, Any]] = []
    for proposal_id, items in groups.items():
        if proposal_id in active:
            continue
        latest = items[-1][1]
        try:
            argv, prompt = command_for(latest, config)
        except ValueError as error:
            _fail_events(workspace, items, str(error))
            continue
        try:
            handle = runner(argv, workspace, latest)
        except Exception as error:
            _fail_events(workspace, items, f"{type(error).__name__}: {error}")
            continue
        for file, _event in items:
            try:
                file.unlink()
            except OSError:
                pass
        dispatched.append(
            {
                "proposal": proposal_id,
                "argv": argv,
                "prompt": prompt,
                "handle": handle,
                "events": [event for _file, event in items],
            }
        )
    return dispatched


class WakeWorker:
    def __init__(self, root: str | Path):
        self.root = _root(root)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._notice = threading.Event()
        self._lock = threading.Lock()
        self._processes: dict[str, Any] = {}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="pair-review-wake", daemon=True)
            self._thread.start()

    def notify(self) -> None:
        self._notice.set()

    def stop(self) -> None:
        self._stop.set()
        self._notice.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)

    def tick(self) -> list[dict[str, Any]]:
        for proposal, handle in list(self._processes.items()):
            try:
                code = handle.poll()
            except Exception:
                code = 0
            if code is not None:
                self._processes.pop(proposal, None)
                _log(self.root, f"proposal {proposal} wake finished with exit code {code}")
        dispatched = dispatch_once(self.root, running=set(self._processes))
        for item in dispatched:
            proposal = item["proposal"]
            handle = item["handle"]
            event = item["events"][-1]
            pid = getattr(handle, "pid", None)
            _log(self.root, f"woke {event.get('agent')} proposal {proposal} pid {pid} command {item['argv'][:1]}")
            if handle is not None and hasattr(handle, "poll"):
                self._processes[proposal] = handle
        return dispatched

    def _run(self) -> None:
        while not self._stop.is_set():
            self._notice.wait(0.5)
            self._notice.clear()
            if self._stop.is_set():
                break
            try:
                self.tick()
            except Exception as error:
                _log(self.root, f"worker error: {type(error).__name__}: {error}")
                try:
                    sys.stderr.write(f"Pair Review wake error: {error}\n")
                    sys.stderr.flush()
                except Exception:
                    pass
