---
name: pair-sketch
description: Use when the user chooses pair-sketch or asks to personally sketch the core classes, functions or algorithms in VS Code before AI implements each module. For ordinary candidate or diff approval use pair-review instead.
---

# Pair Sketch

Let the user design each core module in their own style. Work from the target project's VS Code workspace root. Use the local `pair-review` CLI. This workflow is independent of the proposal review skill. Use the user's language in prompts, discussion and reports.

## Choose the next decision

Read the relevant code, tests and project instructions first. Record the original working changes so you can distinguish your work during final review. Explain briefly which decisions matter, in dependency order. Choose one coherent algorithm or interface at a time. Group mechanical wiring with its module. Do not implement the task in advance, prepare a full candidate, or have another agent do so.

Open **one** sketch before changing source or tests. Use the actual module name, its inputs, expected behavior, existing constraints and one useful edge case. Ask for a rough class, function, data flow or pseudocode. Leave the solution open.

For existing code, inspect the current source and pass `--source path/to/file:START-END` for each section this change will touch. Use exact workspace-relative paths and inclusive 1-based line numbers. Put the primary implementation first, then related sections. Repeat the flag for multiple files or multiple sections of one file. Recheck line numbers after each module. VS Code opens the files alongside the sketch and highlights the selected lines. The sketch follows the chosen source's language.

For a new module without a file, pass `--language python` (substitute the actual implementation language). If integrating with existing code, include its real `--source` locations too. An explicit language overrides source detection. Never create placeholder files or invent line numbers to open the panel.

Example for an existing cache module

```sh
pair-review sketch --title "Cache eviction" --source src/cache.py:24-47 --source tests/test_cache.py:15-22 --prompt "get and put share a capacity limit. Sketch how you keep track of recency. What happens when an existing key is updated at capacity?"
```

If available, pass a stable `--session` ID. Otherwise reuse the generated `sessionId` for later modules. Keep the returned `id`, `topic` and `topicCursor`. Tell the user what to sketch. The extension opens a panel automatically. To reopen it, use **Pair Sketch: Open Sketch** in the VS Code command palette.

## Discuss before implementing

Run the following in a harness background task that wakes this same session on completion, then end the turn. Substitute the returned values. Keep one listener per open sketch.

```sh
pair-review subscribe "$topic" --session "$sessionId" --after "$topicCursor"
```

If background wake-up is unavailable, explain the limitation and pause until the user resumes the conversation. Recover with `pair-review sketch-status "$id" --session "$sessionId"`. If the CLI or UI is unavailable, explain what is missing and leave source untouched. Never inspect private drafts, manufacture a user action or repeatedly poll from the model.

On wake-up, check the sketch identity and event `kind`. Use the returned `topicCursor` for the next wait. A burst may include several questions and a terminal action.

- **sketch-cancelled** (status `cancelled`) ends the workflow. Leave this module untouched. Summarize any earlier completed modules and keep those changes intact.
- Answer every published question in `comments`, including questions delivered with Submit. On recovery use `messages` and skip questions already answered via `questionId`. Refer to `quotedCode` when present. Give a concrete explanation, hint or small example. Leave the core design to the user. Send one reply per question using its `id`:
  ```sh
  pair-review sketch-reply "$id" --session "$sessionId" --question "$questionId" --body-file - <<'ANSWER'
  Your answer here
  ANSWER
  ```
- **sketch-question** (status `open`) allows discussion only. Re-arm the listener with the last *consumed* cursor after replying. Closing the tab, silence, attached code and timeouts never authorize edits.
- **sketch-submitted** (status `submitted`) with a nonempty `sketch` authorizes implementation of that module. Stop listening to this sketch. If a reply races cancellation, recheck status before proceeding. On ambiguous events or after losing context, recover with `sketch-status`.

## Implement one module

Read the sketch as design intent. Never run it verbatim. Preserve the user's names, decomposition, control flow and conventions where they fit the repository. Repair syntax, bugs and edge cases. Explain meaningful departures. If a change would replace their algorithm or alter the agreed contract, open a focused follow-up sketch first.

Implement only this module and its necessary integration and tests in the workspace. Walk through one example from input to output, pointing to the actual functions and any important invariant. Then request the next core sketch. Do not treat a submission as permission for remaining modules.

## Finish with two independent agents

After all changes are in place, launch two **separate subagents in parallel** using the harness's delegation tools. Give both the original task, submitted design decisions, workspace and the exact final change scope, including new files. Exclude unrelated pre-existing changes. Neither agent should edit source, commit, publish a PR or start another sketch.

1. **Test agent** runs relevant tests and checks, expands to the full suite when feasible, and reports exact commands, pass/fail counts, failures, skipped coverage and environment limitations.
2. **PR reviewer** independently reads the actual changes and surrounding code against the requested behavior and sketches. Check correctness, regressions, boundary cases, design deviations and missing tests. Report actionable findings ordered by severity with file and line, impact, reproduction and suggested fix. Explicitly say when there are no findings and describe residual risk.

Wait for both results. Verify findings, address in-scope defects and have both agents recheck the final revision if code changed. Reopen a sketch for a new core design decision. Report the implemented logic, test results, review findings and resolution, and remaining risks to the user. If delegation is unavailable, disclose this and perform the two checks locally where possible. Never present local checks as independent subagent results.
