---
name: pair-review
description: Use Pair Review when the user asks for proposal-first coding, candidate review, VS Code approval, or says to use pair-review; submit complete candidates through the pair-review CLI and collaborate only on published feedback without editing reviewed source files.
---

# Pair Review

Use the local `pair-review` CLI from the project root to submit complete candidate files for review in the user's current VS Code window. There is no MCP server, no polling command, and no built-in agent wake adapter. Pair Review provides a local topic pub/sub channel; you run your own background monitor using your harness's background-task facility so that a completed monitor wakes this same session.

All commands print JSON to stdout. Errors print JSON to stderr and return a non-zero exit code.

## Propose one logical change

1. Confirm the `pair-review` CLI is available in your shell. If it is unavailable, ask the user to install/link it rather than falling back to direct source edits.
2. Read the current source file and write the **complete modified file** under `.pair-review/candidates/` in the project. Keep each proposal focused on one understandable logical change.
3. Run:
   ```bash
   pair-review propose \
     --target src/example.py \
     --candidate .pair-review/candidates/src/example.py \
     --title "Describe the intent" \
     --agent opencode \
     --session "$OPENCODE_SESSION_ID" \
     --review-id cr1
   ```
   - `--target` is the project-relative source path.
   - `--candidate` is the complete candidate path inside the workspace.
   - `--session` is your stable agent session ID (for example your harness session ID; if omitted, Pair Review generates a unique one). Never reuse another agent session's ID.
   - `--review-id` is an optional ID unique within this session (for example `cr1`); if omitted, the proposal ID is used. Pair Review derives the immutable topic as `<session>@<review>` (for example `as1@cr1`). Different sessions may use the same review ID without sharing a topic; the same session cannot reuse a review ID.
   - The JSON response contains `id`, `sessionId`, `reviewId`, `topic`, `topicCursor`, `file`, `hunks`, and `revision`.
4. Return the proposal ID, topic, and purpose to the user. The VS Code extension automatically opens the review panel and full diff. Do not run `code`, `code -n`, or `open -a`, and do not switch workspaces.

A candidate's existence is not authorization. Keep source files unchanged until reviewer submission. Tests, formatters, and other scripts must not bypass review by writing targets. Do not delete files.

## Start your own background monitor, then end the turn

After `propose`, `revise`, `reply`, or `reply-thread`, start a **background task** using your harness's background execution facility that notifies/wakes this session when the task completes. The monitor command is:

```bash
pair-review subscribe <topic> --session <sessionId> --after <topicCursor>
```

Use the latest `sessionId`, `topic`, and `topicCursor` returned by `propose`, `revise`, or `feedback`. The topic is bound to that session and review; subscribing with a different `--session` is rejected. The command blocks locally without calling any model. When a newer published feedback event arrives on the topic (an event with an ID different from `topicCursor`), it prints one JSON event (containing `sessionId`, `reviewId`, `topic`, `proposal`, `proposalRevision`, `revision`, `id`) and exits. Your harness's completion notification then wakes this session. If `topicCursor` is not available, omit `--after` to wait for the next event published after subscribing.

- Do not run `pair-review subscribe` as a foreground blocking call.
- Do not use plain shell `&` or `nohup` if your harness will not wake this session when that process exits.
- Do not poll or repeatedly check feedback.
- If your harness cannot run background tasks that wake an idle session, tell the user rather than polling.
- Start one monitor per active proposal/topic. After handling a wake-up, start a new monitor with the new `topicCursor` (and stop or ignore stale monitors for the same topic).
- End your turn after the background monitor is running.

When a background monitor completion arrives:

1. Read the event's proposal ID and call:
   ```bash
   pair-review feedback <proposal_id>
   ```
   Act only on submitted decisions and published comments returned by `feedback`. Accept/Reject drafts, `inlineDrafts`, and `state` are private to the reviewer; do not read, modify, or act on them.
2. Answer comments first:
   - Inline threads: `pair-review reply-thread <proposal_id> --thread-id <threadId> --body-file -` (pipe the body on stdin). Match `threadId` and preserve `side`, `startLine`, `endLine`, and `quotedCode` when understanding the location.
   - Hunk/general discussion: `pair-review reply <proposal_id> --hunk <hunk> --body-file -`.
3. If changes are requested, reread the current source, write a complete candidate, and run:
   ```bash
   pair-review revise <proposal_id> --candidate <candidate_path>
   ```
   Session ID, review ID, and topic are immutable for this proposal and discussion history is preserved. Reserve `propose` for an independent review/change.
4. Arm a fresh background monitor with the new `topicCursor` returned by `revise` or `feedback`, then end your turn again.
5. The user may submit one hunk at a time and may withdraw previously submitted decisions. Reread `feedback` and the current source file again before continuing any change.

While preparing a response, publish a short user-facing reasoning/work summary for the same hunk or thread:
```bash
pair-review progress <proposal_id> --hunk <h1|general> --summary "Checking the call graph"
```
Update that summary as your understanding advances. Share concise hypotheses, checks, and next steps rather than hidden chain-of-thought or private internal reasoning. A successful formal reply automatically hides its corresponding progress summary. If you stop without replying, clear it:
```bash
pair-review clear-progress <proposal_id> --hunk <h1|general>
```
Your own replies and progress events do not publish topic events and are not new user tasks.

When multiple proposals remain active, keep a monitor per topic and process every event that wakes you; do not assume an older thread was resolved. Without a concrete development task, wait for the user instead of choosing code changes yourself.
