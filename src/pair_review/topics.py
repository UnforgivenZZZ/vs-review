from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")


def validate_topic(topic: Any) -> str:
    if not isinstance(topic, str) or not TOPIC_RE.fullmatch(topic):
        raise ValueError("Invalid topic")
    return topic


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def topic_path(root: str | Path, topic: str) -> Path:
    workspace = Path(root).resolve()
    return workspace / ".pair-review" / "topics" / f"{validate_topic(topic)}.jsonl"


def publish(
    root: str | Path,
    topic: str,
    proposal: str,
    proposal_revision: int,
    revision: str,
    kind: str = "feedback",
) -> dict[str, Any]:
    event = {
        "version": 1,
        "id": str(uuid.uuid4()),
        "topic": validate_topic(topic),
        "proposal": proposal,
        "proposalRevision": proposal_revision,
        "revision": revision,
        "kind": kind,
        "at": _now(),
    }
    path = topic_path(root, topic)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def latest(root: str | Path, topic: str) -> dict[str, Any] | None:
    path = topic_path(root, topic)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            return event
    return None


def subscribe(
    root: str | Path,
    topic: str,
    since: str | None = None,
    poll: float = 0.2,
    timeout: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    validate_topic(topic)
    if poll <= 0:
        raise ValueError("Poll interval must be positive")
    baseline_id: str | None = None
    if since is None:
        baseline = latest(root, topic)
        baseline_id = baseline.get("id") if baseline is not None else None
    deadline = None if timeout is None else clock() + timeout
    while True:
        event = latest(root, topic)
        if since is None:
            if event is not None and event.get("id") != baseline_id:
                return event
        elif event is not None and event.get("revision") != since:
            return event
        if deadline is not None and clock() >= deadline:
            raise TimeoutError("Timed out waiting for topic update")
        sleep(poll)
