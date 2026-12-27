"""Prepare a separate, annotated source snapshot for each file in a sketch request."""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from pygments import lex
from pygments.token import Comment

from . import core
from .views import sketch_lexer


def _delimiters(language: str | None, filename: str) -> tuple[str, str]:
    lexer = sketch_lexer(language, filename)
    name = lexer.aliases[0] if lexer.aliases else "text"
    # Prefer idiomatic markers where the lexer recognizes more than one style.
    if name in {"html", "xml", "vue", "svelte", "markdown", "svg"}:
        return "<!-- ", " -->"
    if name in {"css", "scss", "less"}:
        return "/* ", " */"
    if name in {"json", "json5", "js", "jsx", "tsx", "typescript", "javascript"}:
        return "// ", ""
    if name in {"sql", "tsql", "mysql", "postgresql", "plpgsql", "lua", "haskell"}:
        return "-- ", ""
    if name in {"python", "ruby", "perl", "bash", "powershell", "r", "yaml", "toml"}:
        return "# ", ""
    for left, right in [("// ", ""), ("# ", ""), ("-- ", ""), ("% ", ""), ("; ", ""),
                        ("' ", ""), ("(* ", " *)"), ("/* ", " */"), ("! ", ""), (";; ", "")]:
        sample = left + "SKETCH" + right
        if any(kind in Comment and kind not in Comment.Preproc and "SKETCH" in value
               for kind, value in lex(sample + "\n", lexer)):
            return left, right
    return "# ", ""


def _parse(spec: str) -> dict:
    match = re.fullmatch(r"([^:\r\n]+):([1-9][0-9]*)(?:-([1-9][0-9]*))?", spec)
    if not match:
        raise ValueError("Expected --source PATH:LINE or PATH:START-END (1-based)")
    relative, first, last = match.groups()
    start, end = int(first), int(last or first)
    if end < start:
        raise ValueError(f"Reversed sketch source range: {spec}")
    return {"path": relative, "startLine": start, "endLine": end}


def _annotate(text: str, ranges: Iterable[tuple[dict, str]], language: str | None, filename: str) -> tuple[str, list[dict]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    left, right = _delimiters(language, filename)
    output, marks = [], []
    cursor = 0
    for number, (source, hint) in enumerate(sorted(ranges, key=lambda item: item[0]["startLine"]), 1):
        start, end = source["startLine"] - 1, source["endLine"]
        if end > len(lines):
            raise ValueError(f"Sketch source range exceeds file length: {filename}:{end}")
        if start < cursor:
            raise ValueError(f"Overlapping sketch ranges in {filename}. Combine them into one --source.")
        output.extend(lines[cursor:start])
        indent = lines[start][:len(lines[start]) - len(lines[start].lstrip(" \t"))]
        hint = " ".join(hint.split()) or "Edit this section"
        if right:
            hint = hint.replace(right.strip(), " ")
        if left.startswith("<!--"):
            hint = hint.replace("--", "–")
        marker = f"{indent}{left}BEGIN SKETCH {number} · {hint}{right}"
        marks.append({**source, "marker": marker, "hint": hint})
        output.append(marker)
        output.extend(lines[start:end])
        output.append(f"{indent}{left}END SKETCH {number}{right}")
        cursor = end
    output.extend(lines[cursor:])
    template = "\n".join(output)
    if len(template.encode("utf-8")) > core.LIMIT:
        raise ValueError("Annotated sketch exceeds 1 MiB")
    return template, marks


def prepare(root: Path, specs: list[str], hints: list[str], target: str | None,
            language: str | None, prompt: str) -> list[dict]:
    if hints and len(hints) != max(1, len(specs)):
        raise ValueError("Supply one --hint per --source, in the same order")
    if target is not None and specs:
        raise ValueError("Use --target only for new files, or --source for existing files")
    groups: dict[str, list] = {}
    for index, spec in enumerate(specs):
        source = _parse(spec)
        hint = hints[index] if hints else (prompt if len(specs) == 1 else "Edit this section")
        groups.setdefault(source["path"], []).append((source, hint))
    if not specs:
        if target is not None and core.safe(root, target).exists():
            raise ValueError("Target exists. Use --source with its current line range.")
        groups[target or ""] = [({"path": target or "", "startLine": 1, "endLine": 1},
                                 hints[0] if hints else prompt)]

    documents = []
    for filename, ranges in groups.items():
        text = ""
        if specs:
            path = core.safe(root, filename)
            if not path.is_file() or (text := core.read_text(path)) is None:
                raise ValueError(f"Sketch source file not found: {filename}")
        template, marks = _annotate(text, ranges, language, filename)
        documents.append({"target": filename, "sources": [s for s, _ in ranges] if specs else [],
                          "marks": marks, "template": template})
    return documents
