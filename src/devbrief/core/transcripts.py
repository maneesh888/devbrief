import json
import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Iterator

# Claude Code system-generated markers that land in "user" turns but aren't
# anything the user actually typed (e.g. a tool-use interruption banner).
_SYSTEM_MARKER_RE = re.compile(r"^\[Request interrupted.*\]$")

# Newer Claude Code versions store typed prompts as plain strings, mixed with
# system-injected ones: XML-ish wrappers (<command-name>, <local-command-stdout>,
# <task-notification>, <system-reminder>...) and the compaction continuation summary.
_SYSTEM_STRING_RE = re.compile(
    r"^(<(command-name|command-message|local-command-\w+|task-notification|system-reminder)\b"
    r"|This session is being continued from a previous conversation)"
)


def _lines_for_day(jsonl_files: list[Path], day: date) -> Iterator[dict]:
    """Yields every parsed JSON line (any type) whose timestamp falls on `day`."""
    for f in jsonl_files:
        try:
            # A file last modified before `day` can't contain lines from `day`.
            if datetime.fromtimestamp(f.stat().st_mtime).date() < day:
                continue
            fh = f.open()
        except OSError:
            continue
        with fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    d = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(d, dict):
                    continue

                ts = d.get("timestamp")
                if not ts:
                    continue
                try:
                    local_dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
                except ValueError:
                    continue
                if local_dt.date() != day:
                    continue

                d["_local_dt"] = local_dt
                yield d


def extract_day(jsonl_files: list[Path], day: date) -> tuple[list[dict], str | None]:
    """Merges this repo's own user-authored transcript text for one local
    calendar day, across all of its session files, deduped by message uuid,
    plus the most common `gitBranch` that day, in a single pass."""
    entries: list[dict] = []
    seen_uuids: set[str] = set()
    branches: Counter = Counter()

    for d in _lines_for_day(jsonl_files, day):
        if d.get("gitBranch"):
            branches[d["gitBranch"]] += 1
        if d.get("type") != "user" or d.get("isMeta"):
            continue

        content = d.get("message", {}).get("content")
        if isinstance(content, str):
            text = content.strip()
            if _SYSTEM_STRING_RE.match(text):
                continue
        elif isinstance(content, list):
            text = " ".join(
                block["text"]
                for block in content
                if isinstance(block, dict) and block.get("type") == "text" and block.get("text")
            ).strip()
        else:
            continue

        uid = d.get("uuid")
        if not text or (uid and uid in seen_uuids) or _SYSTEM_MARKER_RE.match(text):
            continue
        if uid:
            seen_uuids.add(uid)
        entries.append({"time": d["_local_dt"], "text": text})

    entries.sort(key=lambda e: e["time"])
    branch = branches.most_common(1)[0][0] if branches else None
    return entries, branch


def extract_day_text(jsonl_files: list[Path], day: date) -> list[dict]:
    return extract_day(jsonl_files, day)[0]


def dominant_branch(jsonl_files: list[Path], day: date) -> str | None:
    """The most common `gitBranch` value across that day's transcript lines —
    a cheap, honest signal of what initiative/branch the work belongs to,
    for the summarizer to use as framing context (never invented)."""
    return extract_day(jsonl_files, day)[1]
