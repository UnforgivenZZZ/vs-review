---
name: pair-sketch
description: Use when the user chooses pair-sketch or asks to personally sketch the core classes, functions or algorithms in VS Code before AI implements each module. For ordinary candidate or diff approval use pair-review instead.
---

# Pair Sketch

Let the user design each core module in their own style. Work from the target project's VS Code workspace root. Use the local `pair-review` CLI. This workflow is independent of the proposal review skill. Use the user's language in prompts, discussion and reports.

## Choose the next decision

Read the relevant code, tests and project instructions first. Record the original working changes so you can distinguish your work during final review. Explain briefly which decisions matter, in dependency order. Choose one coherent algorithm or interface at a time. Group mechanical wiring with its module. Do not implement the task in advance, prepare a full candidate, or have another agent do so.

Start **one module** before changing source or tests. Ask for a rough class, function, data flow or pseudocode. State the contract and one useful edge case. Leave the solution open.

Inspect current source and pass `--source path/to/file:START-END` with exact workspace-relative, inclusive 1-based line numbers. Put the primary file first. For each range, pass a short `--hint` in the user's language describing the decision at that location. Keep ranges focused and non-overlapping. Recheck line numbers after each module. Only include files the user should design.

```sh
pair-review sketch --title "Cache eviction" --prompt "What happens at capacity?" \
  --source src/cache.py:24-31 --hint "Sketch how a hit changes recency" \
  --source src/cache.py:42-47 --hint "Decide which entry to evict" \
  --source tests/test_cache.py:15-22 --hint "Cover updating an existing key"
```

For a new file, use a separate request with `--target src/new_cache.py --language python` and the appropriate title and prompt. Never create empty source files to open the UI. For an unnamed new module use `--language` alone.

Reuse a stable `--session` ID if available. Otherwise keep the generated `sessionId`. Iterate **all entries** in the returned `sketches` array. Top-level identifiers duplicate the first entry. Each target has its own `id`, `topic`, `topicCursor`, and `.sketch` snapshot. The UI groups ranges for the same file in a single source copy. Explain where to edit between the comment markers. Reopen a file with **Pair Sketch: Open Sketch**.

## Discuss before implementing

Start one background listener per open file using its own values, then end the turn. Use the harness mode that wakes this session on completion. Keep the other files listening when one wakes.

```sh
pair-review subscribe "$topic" --session "$sessionId" --after "$topicCursor"
```

If background wake-up is unavailable, explain the limitation and pause until the user resumes the conversation. Recover with `pair-review sketch-status "$id" --session "$sessionId"`. If the CLI or UI is unavailable, explain what is missing and leave source untouched. Never inspect private drafts, manufacture a user action or repeatedly poll from the model.

On wake-up, match `proposal` to the file’s sketch ID and check `topic`, `target` and `kind`. Advance only this file’s cursor. Never send a reply to another file’s discussion. A burst may include several questions and a terminal action.

- **sketch-cancelled** (status `cancelled`) closes only that file. Stop its listener and leave its source unchanged. Continue other files independently. If a cancelled change is essential to a submitted one, explain the dependency and wait for direction.
- Answer every published question in `comments`, including questions delivered with Submit. On recovery use `messages` and skip questions already answered via `questionId`. Refer to `quotedCode` when present. Give a concrete explanation, hint or small example. Leave the core design to the user. Send one reply per question using its `id`:
  ```sh
  pair-review sketch-reply "$id" --session "$sessionId" --question "$questionId" --body-file - <<'ANSWER'
  Your answer here
  ANSWER
  ```
- **sketch-question** (status `open`) allows discussion only. Re-arm the listener with the last *consumed* cursor after replying. Closing the tab, silence, attached code and timeouts never authorize edits.
- **sketch-submitted** (status `submitted`) with a nonempty `sketch` authorizes only this file’s design. Stop listening to this sketch. If a reply races cancellation, recheck status before proceeding. On ambiguous events or after losing context, recover with `sketch-status`.

## Implement one module

Compare the submitted sketch with its generated snapshot. Read the edited sections as design intent. Never execute the sketch, copy BEGIN/END SKETCH comments to source, or overwrite a file with the snapshot. Reread live source and preserve intervening changes. Preserve the user's names, decomposition, control flow and conventions where they fit the repository. Repair syntax, bugs and edge cases. Explain meaningful departures. If a change would replace their algorithm or alter the agreed contract, open a focused follow-up sketch first.

Implement submitted files and their necessary integration and tests. Do not modify another pending or cancelled target. Account for all open files in this module before moving on. Walk through one example from input to output, pointing to the actual functions and any important invariant. Then request the next core sketch. Do not treat a submission as permission for remaining modules.

## Finish with two independent agents

After all changes are in place, launch two **separate subagents in parallel** using the harness's delegation tools. Give both the original task, submitted design decisions, workspace and the exact final change scope, including new files. Exclude unrelated pre-existing changes. Neither agent should edit source, commit, publish a PR or start another sketch.

1. **Test agent** runs relevant tests and checks, expands to the full suite when feasible, and reports exact commands, pass/fail counts, failures, skipped coverage and environment limitations.
2. **PR reviewer** independently reads the actual changes and surrounding code against the requested behavior and sketches. Check correctness, regressions, boundary cases, design deviations and missing tests. Report actionable findings ordered by severity with file and line, impact, reproduction and suggested fix. Explicitly say when there are no findings and describe residual risk.

Wait for both results. Verify findings, address in-scope defects and have both agents recheck the final revision if code changed. Reopen a sketch for a new core design decision. Report the implemented logic, test results, review findings and resolution, and remaining risks to the user. If delegation is unavailable, disclose this and perform the two checks locally where possible. Never present local checks as independent subagent results.
