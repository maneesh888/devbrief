import json
import os
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path

from devbrief.core.discovery import nearest_git_root

NAME = "opencode"

DB_PATH = (
    Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "opencode" / "opencode.db"
)


def _connect() -> sqlite3.Connection | None:
    """Read-only, so OpenCode's own database is never modified."""
    if not DB_PATH.is_file():
        return None
    try:
        return sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None


def discover_projects() -> dict[str, list[Path]]:
    """Returns {repo_root_path_str: [session_directory, ...]} for every git repo
    that has an OpenCode session. OpenCode keeps all sessions in one SQLite
    database, so the "files" for this source are the session working
    directories that `extract_day_text` later queries by. Sub-agent sessions
    (`parent_id` set) are skipped: their prompts come from the parent agent."""
    mapping: dict[str, list[Path]] = {}
    conn = _connect()
    if conn is None:
        return mapping
    try:
        with conn:
            rows = conn.execute(
                "SELECT DISTINCT directory FROM session_v2 WHERE parent_id IS NULL"
            ).fetchall()
    except sqlite3.Error:
        return mapping
    finally:
        conn.close()

    for (directory,) in rows:
        repo_root = nearest_git_root(Path(directory))
        if repo_root is not None:
            mapping.setdefault(str(repo_root), []).append(Path(directory))
    return mapping


def extract_day_text(directories: list[Path], day: date) -> list[dict]:
    """The user-authored OpenCode prompts for one local calendar day, across
    every session started in any of `directories`."""
    if not directories:
        return []
    conn = _connect()
    if conn is None:
        return []

    start = datetime.combine(day, time.min).astimezone()
    end = datetime.combine(day + timedelta(days=1), time.min).astimezone()
    placeholders = ",".join("?" * len(directories))
    try:
        with conn:
            rows = conn.execute(
                f"""SELECT m.id, m.time_created, m.data
                    FROM session_message m JOIN session_v2 s ON s.id = m.session_id
                    WHERE m.type = 'user' AND s.parent_id IS NULL
                      AND s.directory IN ({placeholders})
                      AND m.time_created >= ? AND m.time_created < ?""",
                [*(str(d) for d in directories), int(start.timestamp() * 1000), int(end.timestamp() * 1000)],
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    entries: list[dict] = []
    for _msg_id, created_ms, raw in rows:
        try:
            text = (json.loads(raw).get("text") or "").strip()
        except (json.JSONDecodeError, AttributeError):
            continue
        if text:
            entries.append({"time": datetime.fromtimestamp(created_ms / 1000).astimezone(), "text": text})

    entries.sort(key=lambda e: e["time"])
    return entries
