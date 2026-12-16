import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from devbrief.core.discovery import nearest_git_root

NAME = "copilot"

WORKSPACE_STORAGE_DIR = (
    Path.home() / "Library" / "Application Support" / "Code" / "User" / "workspaceStorage"
)
CLI_SESSION_DIR = Path.home() / ".copilot" / "session-state"
CLI_EVENTS_FILE = "events.jsonl"

# Copilot CLI injects context (diffs, side chats...) as user messages wrapped in a tag.
_INJECTED_RE = re.compile(r"^<[\w-]+>")


def _workspace_folder(workspace_dir: Path) -> str | None:
    """Each workspaceStorage/<hash>/workspace.json carries a file:// URI
    pointing at the actual project folder for that hash."""
    try:
        data = json.loads((workspace_dir / "workspace.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None
    folder_uri = data.get("folder")
    if not folder_uri:
        return None
    parsed = urlparse(folder_uri)
    if parsed.scheme != "file":
        return None
    return unquote(parsed.path)


def _cli_session_cwd(session_dir: Path) -> str | None:
    """workspace.yaml has a top-level `cwd:`; older sessions lack it, so fall
    back to the session.start event's context.cwd."""
    try:
        for line in (session_dir / "workspace.yaml").read_text().splitlines():
            if line.startswith("cwd:"):
                return line.split(":", 1)[1].strip().strip("'\"") or None
    except OSError:
        pass
    try:
        with (session_dir / CLI_EVENTS_FILE).open() as f:
            first = json.loads(f.readline())
    except (OSError, json.JSONDecodeError):
        return None
    if first.get("type") != "session.start":
        return None
    return ((first.get("data") or {}).get("context") or {}).get("cwd")


def discover_projects() -> dict[str, list[Path]]:
    """Returns {repo_root_path_str: [session_file, ...]} for every git repo with
    a VS Code Copilot Chat session (`chatSessions/*.json` / `*.jsonl`) or a
    Copilot CLI session (`~/.copilot/session-state/<id>/events.jsonl`)."""
    mapping: dict[str, list[Path]] = {}

    if WORKSPACE_STORAGE_DIR.is_dir():
        for workspace_dir in WORKSPACE_STORAGE_DIR.iterdir():
            sessions_dir = workspace_dir / "chatSessions"
            if not sessions_dir.is_dir():
                continue
            files = sorted([*sessions_dir.glob("*.json"), *sessions_dir.glob("*.jsonl")])
            folder = _workspace_folder(workspace_dir) if files else None
            repo_root = nearest_git_root(Path(folder)) if folder else None
            if repo_root is not None:
                mapping.setdefault(str(repo_root), []).extend(files)

    if CLI_SESSION_DIR.is_dir():
        for session_dir in sorted(CLI_SESSION_DIR.iterdir()):
            events = session_dir / CLI_EVENTS_FILE
            if not events.is_file():
                continue
            cwd = _cli_session_cwd(session_dir)
            repo_root = nearest_git_root(Path(cwd)) if cwd else None
            if repo_root is not None:
                mapping.setdefault(str(repo_root), []).append(events)

    return mapping


def _vscode_requests(f: Path) -> list[dict]:
    """`.json` is a finished session snapshot; `.jsonl` is a mutation log whose
    first line is the initial snapshot and whose `kind: 2` lines with
    `k == ["requests"]` append new requests."""
    if f.suffix == ".json":
        try:
            return json.loads(f.read_text()).get("requests", [])
        except (OSError, json.JSONDecodeError, AttributeError):
            return []
    requests: list[dict] = []
    try:
        fh = f.open()
    except OSError:
        return []
    with fh:
        for line in fh:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            if record.get("kind") == 0:
                requests.extend((record.get("v") or {}).get("requests") or [])
            elif record.get("kind") == 2 and record.get("k") == ["requests"]:
                value = record.get("v")
                requests.extend(value if isinstance(value, list) else [value])
    return [r for r in requests if isinstance(r, dict)]


def _vscode_entries(f: Path, day: date):
    for req in _vscode_requests(f):
        ts_ms = req.get("timestamp")
        if not ts_ms:
            continue
        local_dt = datetime.fromtimestamp(ts_ms / 1000).astimezone()
        if local_dt.date() == day:
            yield req.get("requestId"), local_dt, ((req.get("message") or {}).get("text") or "").strip()


def _cli_entries(f: Path, day: date):
    """Only messages the developer typed: they have no `source` (agents,
    memory, autopilot and system messages set one) and aren't tag-wrapped
    injected context."""
    try:
        handle = f.open()
    except OSError:
        return
    with handle:
        for line in handle:
            if '"user.message"' not in line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            data = event.get("data") or {}
            if event.get("type") != "user.message" or data.get("source"):
                continue
            text = (data.get("content") or "").strip()
            if not text or _INJECTED_RE.match(text):
                continue
            try:
                local_dt = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).astimezone()
            except (KeyError, AttributeError, ValueError):
                continue
            if local_dt.date() == day:
                yield event.get("id"), local_dt, text


def extract_day_text(files: list[Path], day: date) -> list[dict]:
    """Merges this repo's own user-authored Copilot prompts (VS Code Chat and
    Copilot CLI) for one local calendar day, deduped by request/event id."""
    entries: list[dict] = []
    seen_ids: set[str] = set()

    for f in files:
        source = _cli_entries(f, day) if f.name == CLI_EVENTS_FILE else _vscode_entries(f, day)
        for entry_id, local_dt, text in source:
            if not text or (entry_id and entry_id in seen_ids):
                continue
            if entry_id:
                seen_ids.add(entry_id)
            entries.append({"time": local_dt, "text": text})

    entries.sort(key=lambda e: e["time"])
    return entries
