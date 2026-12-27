"""User-authored design sketches. Only the VS Code bridge publishes user actions."""
from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import core, topics


def _text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode()) > limit:
        raise ValueError(f"{label} must be nonempty UTF-8 text up to {limit} bytes")
    return value


def _path(root: Path, identifier: str, suffix: str = ".json") -> Path:
    if not isinstance(identifier, str) or not core.UUID_RE.fullmatch(identifier):
        raise ValueError("Invalid sketch ID")
    return core.safe(root, f".pair-review/sketches/{identifier}{suffix}", True)


def create(root: Path, title: str, prompt: str, session: str | None, agent: str) -> dict:
    identifier = str(uuid.uuid4())
    session = session if session is not None else f"session-{uuid.uuid4().hex[:12]}"
    topic = topics.topic_for(session, identifier)
    request = {
        "id": identifier, "sessionId": session, "topic": topic,
        "title": _text(title, "Title", 512), "prompt": _text(prompt, "Prompt", 20_000),
        "agent": _text(agent, "Agent", 128), "createdAt": core._now(),
    }
    path = _path(root, identifier)
    # Register before the file watcher can open the panel.
    topics.register(root, topic, session, identifier, identifier)
    core.json_write(path, request)
    return {"id": identifier, "sessionId": session, "topic": topic, "topicCursor": "0", "file": str(path)}


def state(root: Path, identifier: str, session: str | None = None) -> dict:
    request = json.loads(_path(root, identifier).read_text(encoding="utf-8"))
    fields = ("sessionId", "title", "prompt", "agent", "createdAt", "id", "topic")
    if not isinstance(request, dict) or not all(isinstance(request.get(key), str) for key in fields):
        raise ValueError("Invalid sketch metadata")
    topic = topics.topic_for(request["sessionId"], identifier)
    meta = topics.resolve(root, topic, session)
    if request["id"] != identifier or request["topic"] != topic or meta["proposal"] != identifier:
        raise ValueError("Invalid sketch metadata")
    # The topic log is the single source of truth for questions and the final action.
    events = topics.events_after(root, topic, "0")
    latest = events[-1] if events else {}
    status = {"sketch-submitted": "submitted", "sketch-cancelled": "cancelled"}.get(latest.get("kind"), "open")
    messages = topics.aggregate(events)["comments"]
    for file in _path(root, identifier, "").glob("*.json"):
        if core.UUID_RE.fullmatch(file.stem):
            reply = _path(root, identifier, f"/{file.name}")
            messages.append(json.loads(reply.read_text(encoding="utf-8")))
    messages.sort(key=lambda item: (item["at"], item["id"]))
    return {
        **request, "status": status, "messages": messages,
        "topicCursor": latest.get("id", "0"), "sketch": latest.get("sketch"),
    }


@contextmanager
def _writer(root: Path, identifier: str):
    # Serialize multiple VS Code windows and CLI replies. Closing releases the OS lock.
    with _path(root, identifier, ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def act(root: Path, identifier: str, action: str, body: str = "", code: str = "") -> dict:
    with _writer(root, identifier):
        current = state(root, identifier)
        if current["status"] != "open":
            raise ValueError("This sketch is already closed")
        comments = []
        sketch = None
        if action == "ask":
            kind = "sketch-question"
            question = {
                "id": str(uuid.uuid4()), "author": "user", "body": _text(body, "Question", 20_000),
                "at": core._now(),
            }
            if code:
                question["quotedCode"] = _text(code, "Attached code", core.LIMIT)
            comments.append(question)
        elif action == "submit":
            kind = "sketch-submitted"
            sketch = _text(code, "Sketch", core.LIMIT)
        elif action == "cancel":
            kind = "sketch-cancelled"
        else:
            raise ValueError("Unknown sketch action")
        topics.publish(
            root, current["topic"], current["sessionId"], identifier, identifier, 1,
            str(uuid.uuid4()), kind=kind, comments=comments, sketch=sketch,
        )
        return state(root, identifier)


def reply(root: Path, identifier: str, session: str, question: str, body: str) -> dict:
    with _writer(root, identifier):
        current = state(root, identifier, session)
        if current["status"] == "cancelled":
            raise ValueError("This sketch was cancelled")
        if not any(m["id"] == question and m["author"] == "user" for m in current["messages"]):
            raise ValueError("Unknown sketch question")
        item = {
            "id": str(uuid.uuid4()), "author": "agent", "questionId": question,
            "body": _text(body, "Reply", 20_000), "at": core._now(),
        }
        core.json_write(_path(root, identifier, f"/{item['id']}.json"), item)
        return item
