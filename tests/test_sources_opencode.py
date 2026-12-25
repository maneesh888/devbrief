import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

from devbrief.core.sources import opencode


def _make_db(db: Path, sessions: list[tuple[str, str, str | None]], messages: list[tuple]) -> None:
    """sessions: (id, directory, parent_id); messages: (id, session_id, type, local_iso, data)."""
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT NOT NULL, parent_id TEXT)")
    conn.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
        "type TEXT NOT NULL, time_created INTEGER NOT NULL, data TEXT NOT NULL)"
    )
    conn.executemany("INSERT INTO session_v2 VALUES (?, ?, ?)", sessions)
    for msg_id, session_id, mtype, local_iso, data in messages:
        ms = int(datetime.fromisoformat(local_iso).astimezone().timestamp() * 1000)
        conn.execute(
            "INSERT INTO session_message VALUES (?, ?, ?, ?, ?)",
            (msg_id, session_id, mtype, ms, json.dumps(data)),
        )
    conn.commit()
    conn.close()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    return repo


def test_discover_projects_maps_session_directory_to_repo(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    (repo / "sub").mkdir()
    db = tmp_path / "opencode.db"
    _make_db(db, [("s1", str(repo / "sub"), None)], [])
    monkeypatch.setattr(opencode, "DB_PATH", db)

    assert opencode.discover_projects() == {str(repo): [repo / "sub"]}


def test_discover_projects_skips_non_git_and_subagent_sessions(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    db = tmp_path / "opencode.db"
    _make_db(db, [("s1", str(plain), None), ("s2", str(repo), "s1")], [])
    monkeypatch.setattr(opencode, "DB_PATH", db)

    assert opencode.discover_projects() == {}


def test_missing_database_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(opencode, "DB_PATH", tmp_path / "nope.db")
    assert opencode.discover_projects() == {}
    assert opencode.extract_day_text([tmp_path], date(2026, 1, 15)) == []


def test_extract_day_text_returns_only_user_prompts_for_that_day(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    other = tmp_path / "other"
    db = tmp_path / "opencode.db"
    _make_db(
        db,
        [("s1", str(repo), None), ("s2", str(repo), "s1"), ("s3", str(other), None)],
        [
            ("m2", "s1", "user", "2026-01-15T10:00:00", {"text": "  second  "}),
            ("m1", "s1", "user", "2026-01-15T09:00:00", {"text": "first"}),
            ("m3", "s1", "assistant", "2026-01-15T09:30:00", {"text": "assistant reply"}),
            ("m4", "s1", "synthetic", "2026-01-15T09:31:00", {"text": "injected"}),
            ("m5", "s1", "user", "2026-01-14T23:59:00", {"text": "yesterday"}),
            ("m6", "s1", "user", "2026-01-16T00:00:00", {"text": "tomorrow"}),
            ("m7", "s1", "user", "2026-01-15T11:00:00", {"text": "   "}),
            ("m8", "s2", "user", "2026-01-15T12:00:00", {"text": "from subagent"}),
            ("m9", "s3", "user", "2026-01-15T13:00:00", {"text": "other repo"}),
        ],
    )
    monkeypatch.setattr(opencode, "DB_PATH", db)

    entries = opencode.extract_day_text([repo], date(2026, 1, 15))
    assert [e["text"] for e in entries] == ["first", "second"]
    assert entries[0]["time"].hour == 9
