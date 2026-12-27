from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from pair_review import core, topics


def test_duplicate_review_id_claims_are_atomic(workspace: Path):
    barrier = threading.Barrier(2)
    results: list[tuple[str, str]] = []

    def claim(proposal: str) -> None:
        barrier.wait()
        try:
            topics.register(workspace, "as1@cr1", "as1", "cr1", proposal)
            results.append(("ok", proposal))
        except ValueError as error:
            results.append(("error", str(error)))

    threads = [threading.Thread(target=claim, args=(f"proposal-{index}",)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(kind == "ok" for kind, _ in results) == 1
    assert sum(kind == "error" for kind, _ in results) == 1
    winner = next(value for kind, value in results if kind == "ok")
    assert topics.resolve(workspace, "as1@cr1", "as1")["proposal"] == winner


def test_topic_identity_is_enforced_on_resolve_publish_and_subscribe(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr1")
    with pytest.raises(ValueError, match="does not belong to this session"):
        topics.resolve(workspace, "as1@cr1", "as2")
    with pytest.raises(ValueError, match="does not belong"):
        topics.publish(workspace, "as1@cr1", "as2", "cr1", proposal["id"], 1, "rev")
    with pytest.raises(ValueError, match="does not belong"):
        topics.publish(workspace, "as1@cr1", "as1", "cr2", proposal["id"], 1, "rev")
    with pytest.raises(ValueError, match="does not belong"):
        topics.publish(workspace, "as1@cr1", "as1", "cr1", "other-proposal", 1, "rev")

    topics.publish(workspace, "as1@cr1", "as1", "cr1", proposal["id"], 1, "rev-1")
    forged = {
        "version": 1,
        "id": "forged-event",
        "topic": "as1@cr1",
        "sessionId": "as2",
        "reviewId": "cr1",
        "proposal": proposal["id"],
        "proposalRevision": 1,
        "revision": "rev-2",
        "kind": "feedback",
        "at": "2026-12-20T00:00:00Z",
    }
    with topics.topic_path(workspace, "as1@cr1").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(forged) + "\n")
    with pytest.raises(ValueError, match="does not belong to this subscriber"):
        topics.subscribe(workspace, "as1@cr1", "as1", after="0", poll=0.01, timeout=0.1)


def test_proposal_identity_cannot_be_redirected(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr1")
    file = workspace / ".pair-review" / "proposals" / f"{proposal['id']}.dff"
    original = json.loads(file.read_text(encoding="utf-8"))

    changed = {**original, "sessionId": "as2"}
    file.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid topic metadata"):
        core.load(workspace, proposal["id"])

    redirected = {**original, "sessionId": "as2", "reviewId": "cr2", "topic": "as2@cr2"}
    file.write_text(json.dumps(redirected), encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown topic"):
        core.load(workspace, proposal["id"])


def test_revise_keeps_session_review_topic_and_publishes_only_there(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr1")
    revised = core.revise(workspace, proposal["id"], "revised")
    assert revised["sessionId"] == "as1"
    assert revised["reviewId"] == "cr1"
    assert revised["topic"] == "as1@cr1"
    loaded = core.load(workspace, proposal["id"])
    assert (loaded["sessionId"], loaded["reviewId"], loaded["topic"]) == ("as1", "cr1", "as1@cr1")
    archive = json.loads(core.revision_path(workspace, proposal["id"], 1).read_text(encoding="utf-8"))
    assert (archive["proposal"]["sessionId"], archive["proposal"]["reviewId"], archive["proposal"]["topic"]) == (
        "as1",
        "cr1",
        "as1@cr1",
    )
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "after revise"})
    core.submit_review(workspace, proposal["id"], "h1")
    event = topics.latest(workspace, "as1@cr1")
    assert event is not None
    assert event["topic"] == "as1@cr1"
    assert event["sessionId"] == "as1"
    assert event["reviewId"] == "cr1"
    assert event["proposalRevision"] == 2


def test_subscribe_catches_up_without_reusing_decisions_across_revisions(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "first", session="session")
    identifier = proposal["id"]
    core.draft(workspace, identifier, "h1", {"decision": "accepted", "body": "First revision"})
    core.submit_review(workspace, identifier)
    core.revise(workspace, identifier, "second")
    assert core.feedback(workspace, identifier, since="0")["decisions"] == []
    core.draft(workspace, identifier, "h1", {"body": "Second revision"})
    core.send_draft_comment(workspace, identifier, "h1")
    event = topics.subscribe(workspace, proposal["topic"], "session", after="0", timeout=1)
    assert event["proposalRevision"] == 2
    assert event["decisions"] == []
    assert [item["proposalRevision"] for item in event["comments"]] == [1, 2]
