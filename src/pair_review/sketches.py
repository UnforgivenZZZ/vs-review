"""User-authored design sketches. Only the VS Code bridge publishes user actions."""
from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import core, sketch_document, topics


def _text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode()) > limit:
        raise ValueError(f"{label} must be nonempty UTF-8 text up to {limit} bytes")
    return value


def _path(root: Path, identifier: str, suffix: str = ".json") -> Path:
    if not isinstance(identifier, str) or not core.UUID_RE.fullmatch(identifier):
        raise ValueError("Invalid sketch ID")
    return core.safe(root, f".pair-review/sketches/{identifier}{suffix}", True)


def snapshot_path(root: Path, identifier: str, target: str) -> Path:
    name = Path(target).name or "untitled"
    return _path(root, identifier, f"/{name}.sketch")


def create(root: Path, title: str, prompt: str, session: str | None, agent: str,
           *, sources: list[str] | None = None, language: str | None = None,
           hints: list[str] | None = None, target: str | None = None) -> dict:
    session = topics.validate_session(session) if session is not None else f"session-{uuid.uuid4().hex[:12]}"
    common = {
        "sessionId": session, "title": _text(title, "Title", 512),
        "prompt": _text(prompt, "Prompt", 20_000), "agent": _text(agent, "Agent", 128),
        "language": _text(language, "Language", 100).strip() if language is not None else None,
        "createdAt": core._now(),
    }
    # Finish validation for the entire request before publishing any files.
    documents = sketch_document.prepare(root, sources or [], hints or [], target, common["language"], prompt)
    ids = [str(uuid.uuid4()) for _ in documents]
    entries = []
    for identifier, document in zip(ids, documents):
        topic = topics.topic_for(session, identifier)
        snapshot = snapshot_path(root, identifier, document["target"])
        entries.append({"id": identifier, "sessionId": session, "topic": topic, "topicCursor": "0",
                        "file": str(snapshot), "target": document["target"], "sources": document["sources"],
                        "language": common["language"]})
    # The primary manifest signals VS Code to open this group. Publish it last.
    for entry, document in reversed(list(zip(entries, documents))):
        identifier = entry["id"]
        template = document.pop("template")
        request = {**common, **document, "id": identifier, "topic": entry["topic"],
                   "group": ids, "templateHash": core.hash_value(template)}
        topics.register(root, entry["topic"], session, identifier, identifier)
        core.atomic(entry["file"], template)
        core.json_write(_path(root, identifier), request)
    return {**entries[0], "sketches": entries}


def template(root: Path, request: dict) -> str:
    if "templateHash" not in request:
        return ""  # Original scratch pads stored their drafts only in VS Code.
    text = core.read_text(snapshot_path(root, request["id"], request["target"]))
    if text is None or core.hash_value(text) != request["templateHash"]:
        raise ValueError("Missing or changed .sketch snapshot. Recreate this sketch from the source.")
    return text


def state(root: Path, identifier: str, session: str | None = None) -> dict:
    request = json.loads(_path(root, identifier).read_text(encoding="utf-8"))
    fields = ("sessionId", "title", "prompt", "agent", "createdAt", "id", "topic")
    if not isinstance(request, dict) or not all(isinstance(request.get(key), str) for key in fields):
        raise ValueError("Invalid sketch metadata")
    # Sketches created before source navigation have no location or language fields.
    sources = request.setdefault("sources", [])
    if not isinstance(sources, list) or not isinstance(request.get("language"), (str, type(None))):
        raise ValueError("Invalid sketch context")
    for source in sources:
        if (not isinstance(source, dict) or not isinstance(source.get("path"), str)
                or type(source.get("startLine")) is not int or type(source.get("endLine")) is not int
                or not 1 <= source["startLine"] <= source["endLine"]):
            raise ValueError("Invalid sketch source")
    if "templateHash" in request:
        group = request.get("group")
        if (not isinstance(group, list) or identifier not in group
                or not all(isinstance(item, str) and core.UUID_RE.fullmatch(item) for item in group)
                or not isinstance(request.get("target"), str)):
            raise ValueError("Invalid sketch group")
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
            if current.get("target"):
                question["target"] = current["target"]
            if code:
                question["quotedCode"] = _text(code, "Attached code", core.LIMIT)
            comments.append(question)
        elif action == "submit":
            kind = "sketch-submitted"
            sketch = _text(code, "Sketch", core.LIMIT)
            if core.hash_value(sketch) == current.get("templateHash"):
                raise ValueError("Edit the marked section before submitting")
        elif action == "cancel":
            kind = "sketch-cancelled"
        else:
            raise ValueError("Unknown sketch action")
        topics.publish(
            root, current["topic"], current["sessionId"], identifier, identifier, 1,
            str(uuid.uuid4()), kind=kind, comments=comments, sketch=sketch, target=current.get("target"),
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
