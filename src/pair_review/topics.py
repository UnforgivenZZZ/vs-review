from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
REVIEW_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,255}$")


def validate_session(session: Any) -> str:
    if not isinstance(session, str) or not SESSION_RE.fullmatch(session):
        raise ValueError("Invalid session ID")
    return session


def validate_review(review: Any) -> str:
    if not isinstance(review, str) or not REVIEW_RE.fullmatch(review):
        raise ValueError("Invalid review ID")
    return review


def topic_for(session: str, review: str) -> str:
    return f"{validate_session(session)}@{validate_review(review)}"


def parse_topic(topic: Any) -> tuple[str, str]:
    if not isinstance(topic, str) or not TOPIC_RE.fullmatch(topic):
        raise ValueError("Invalid topic")
    parts = topic.split("@")
    if len(parts) != 2:
        raise ValueError("Invalid topic")
    return validate_session(parts[0]), validate_review(parts[1])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def topic_path(root: str | Path, topic: str) -> Path:
    session, review = parse_topic(topic)
    workspace = Path(root).resolve()
    return workspace / ".pair-review" / "topics" / f"{topic_for(session, review)}.jsonl"


def meta_path(root: str | Path, topic: str) -> Path:
    session, review = parse_topic(topic)
    workspace = Path(root).resolve()
    return workspace / ".pair-review" / "topics" / f"{topic_for(session, review)}.json"


def check_available(root: str | Path, topic: str) -> None:
    if meta_path(root, topic).exists():
        raise ValueError("Review ID already exists for this session")


def register(root: str | Path, topic: str, session: str, review: str, proposal: str) -> dict[str, Any]:
    if topic != topic_for(session, review):
        raise ValueError("Invalid topic")
    meta = {"version": 1, "topic": topic, "sessionId": session, "reviewId": review, "proposal": proposal}
    path = meta_path(root, topic)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError("Review ID already exists for this session") from None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
    except BaseException:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return meta


def resolve(root: str | Path, topic: str, session: str | None = None) -> dict[str, Any]:
    parsed_session, parsed_review = parse_topic(topic)
    try:
        meta = json.loads(meta_path(root, topic).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("Unknown topic") from None
    except (OSError, json.JSONDecodeError):
        raise ValueError("Invalid topic metadata") from None
    if (
        not isinstance(meta, dict)
        or meta.get("version") != 1
        or meta.get("topic") != topic
        or meta.get("sessionId") != parsed_session
        or meta.get("reviewId") != parsed_review
        or not isinstance(meta.get("proposal"), str)
    ):
        raise ValueError("Invalid topic metadata")
    if session is not None and meta["sessionId"] != validate_session(session):
        raise ValueError("Topic does not belong to this session")
    return meta


def publish(
    root: str | Path,
    topic: str,
    session: str,
    review: str,
    proposal: str,
    proposal_revision: int,
    revision: str,
    kind: str = "feedback",
    decisions: list[dict[str, Any]] | None = None,
    comments: list[dict[str, Any]] | None = None,
    sketch: str | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    meta = resolve(root, topic, session)
    if meta["reviewId"] != review or meta["proposal"] != proposal:
        raise ValueError("Topic does not belong to this proposal")
    event = {
        "version": 1,
        "id": str(uuid.uuid4()),
        "topic": topic,
        "sessionId": session,
        "reviewId": review,
        "proposal": proposal,
        "proposalRevision": proposal_revision,
        "revision": revision,
        "kind": kind,
        "decisions": list(decisions or []),
        "comments": list(comments or []),
        "at": _now(),
    }
    if target:
        event["target"] = target
    if sketch is not None:
        event["sketch"] = sketch
    path = topic_path(root, topic)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def _events(root: str | Path, topic: str, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    meta = meta or resolve(root, topic)
    path = topic_path(root, topic)
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except FileNotFoundError:
        return []
    events: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if not _matches(event, meta):
            raise ValueError("Topic event does not belong to this subscriber")
        events.append(event)
    return events


def latest(root: str | Path, topic: str) -> dict[str, Any] | None:
    path = topic_path(root, topic)
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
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


def _matches(event: dict[str, Any], meta: dict[str, Any]) -> bool:
    return (
        event.get("topic") == meta["topic"]
        and event.get("sessionId") == meta["sessionId"]
        and event.get("reviewId") == meta["reviewId"]
        and event.get("proposal") == meta["proposal"]
    )


def cursor(root: str | Path, topic: str) -> str:
    event = latest(root, topic)
    return str(event.get("id")) if event is not None and event.get("id") else "0"


def aggregate(events: list[dict[str, Any]], proposal_revision: int | None = None) -> dict[str, Any]:
    # A revision reuses hunk IDs. Keep discussion history, but only current decisions.
    if proposal_revision is None and events:
        proposal_revision = events[-1].get("proposalRevision")
    decisions: dict[str, str] = {}
    comments: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in events:
        raw_decisions = event.get("decisions")
        if event.get("proposalRevision") == proposal_revision and isinstance(raw_decisions, list):
            for item in raw_decisions:
                if isinstance(item, dict) and isinstance(item.get("hunk"), str):
                    decisions[item["hunk"]] = item.get("status") if item.get("status") in ("accepted", "rejected", "pending") else "pending"
        raw_comments = event.get("comments")
        if isinstance(raw_comments, list):
            for item in raw_comments:
                if not isinstance(item, dict):
                    continue
                identity = str(item.get("id")) if item.get("id") is not None else None
                if identity is not None and identity in seen:
                    continue
                if identity is not None:
                    seen.add(identity)
                comments.append(item)
    return {"decisions": [{"hunk": hunk, "status": status} for hunk, status in decisions.items()], "comments": comments}


def events_after(root: str | Path, topic: str, after: str | None) -> list[dict[str, Any]]:
    meta = resolve(root, topic)
    events = _events(root, topic, meta)
    if after is None or str(after) == "0":
        return events
    for index, event in enumerate(events):
        if str(event.get("id")) == str(after):
            return events[index + 1 :]
    raise ValueError("Unknown topic cursor")


def subscribe(
    root: str | Path,
    topic: str,
    session: str,
    after: str | None = None,
    poll: float = 0.2,
    timeout: float | None = None,
    settle: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    meta = resolve(root, topic, session)
    if poll <= 0:
        raise ValueError("Poll interval must be positive")
    if settle < 0:
        raise ValueError("Settle interval must be nonnegative")
    baseline = cursor(root, topic) if after is None else str(after)
    if after is None:
        baseline_event = latest(root, topic)
        if baseline_event is not None and not _matches(baseline_event, meta):
            raise ValueError("Topic event does not belong to this subscriber")
    deadline = None if timeout is None else clock() + timeout
    first: dict[str, Any] | None = None
    while first is None:
        event = latest(root, topic)
        if event is not None:
            if not _matches(event, meta):
                raise ValueError("Topic event does not belong to this subscriber")
            if str(event.get("id")) != baseline:
                first = event
                break
        if deadline is not None and clock() >= deadline:
            raise TimeoutError("Timed out waiting for topic update")
        sleep(poll)
    last_id = str(first.get("id"))
    quiet_since = clock()
    while settle > 0:
        elapsed = clock() - quiet_since
        if elapsed >= settle:
            break
        sleep(min(poll, settle - elapsed))
        event = latest(root, topic)
        if event is not None:
            if not _matches(event, meta):
                raise ValueError("Topic event does not belong to this subscriber")
            if str(event.get("id")) != last_id:
                last_id = str(event.get("id"))
                quiet_since = clock()
        if deadline is not None and clock() >= deadline:
            raise TimeoutError("Timed out waiting for topic update")
    # Several questions or review actions may arrive between two observations.
    # Read the entire interval once and advance only to the last delivered event.
    collected = events_after(root, topic, baseline)
    if not collected:
        raise ValueError("Topic changed while collecting events")
    changes = aggregate(collected)
    latest_event = collected[-1]
    return {
        **latest_event,
        "topicCursor": str(latest_event.get("id")),
        "decisions": changes["decisions"],
        "comments": changes["comments"],
    }
