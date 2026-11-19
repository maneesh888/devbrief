import json
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import pytest

from devbrief.core.sources import copilot


@pytest.fixture(autouse=True)
def _isolate_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(copilot, "WORKSPACE_STORAGE_DIR", tmp_path / "no-workspaceStorage")
    monkeypatch.setattr(copilot, "CLI_SESSION_DIR", tmp_path / "no-session-state")


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _make_workspace(workspace_storage: Path, hash_name: str, folder: Path) -> Path:
    workspace_dir = workspace_storage / hash_name
    (workspace_dir / "chatSessions").mkdir(parents=True)
    (workspace_dir / "workspace.json").write_text(
        json.dumps({"folder": f"file://{quote(str(folder))}"})
    )
    return workspace_dir


def _write_session(sessions_dir: Path, name: str, requests: list[tuple[str, str]]) -> Path:
    """requests: list of (text, iso_timestamp)."""
    data = {
        "version": 3, "sessionId": name,
        "requests": [
            {"requestId": f"req_{i}", "message": {"text": text}, "timestamp": _ms(ts)}
            for i, (text, ts) in enumerate(requests)
        ],
    }
    f = sessions_dir / f"{name}.json"
    f.write_text(json.dumps(data))
    return f


def test_discover_projects_resolves_folder_via_workspace_json(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    storage = tmp_path / "workspaceStorage"
    workspace_dir = _make_workspace(storage, "hash1", repo)
    monkeypatch.setattr(copilot, "WORKSPACE_STORAGE_DIR", storage)

    f = _write_session(workspace_dir / "chatSessions", "s1", [("hello", "2026-01-15T09:00:00Z")])

    mapping = copilot.discover_projects()
    assert str(repo) in mapping
    assert mapping[str(repo)] == [f]


def test_discover_projects_skips_non_git_folder(tmp_path, monkeypatch):
    non_git = tmp_path / "no-git-here"
    non_git.mkdir()

    storage = tmp_path / "workspaceStorage"
    workspace_dir = _make_workspace(storage, "hash1", non_git)
    monkeypatch.setattr(copilot, "WORKSPACE_STORAGE_DIR", storage)
    _write_session(workspace_dir / "chatSessions", "s1", [("hello", "2026-01-15T09:00:00Z")])

    assert copilot.discover_projects() == {}


def test_discover_and_extract_vscode_jsonl_mutation_log(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    storage = tmp_path / "workspaceStorage"
    workspace_dir = _make_workspace(storage, "hash1", repo)
    monkeypatch.setattr(copilot, "WORKSPACE_STORAGE_DIR", storage)

    def req(i, text):
        return {"requestId": f"r{i}", "message": {"text": text}, "timestamp": _ms("2026-01-15T09:00:00Z") + i}

    f = workspace_dir / "chatSessions" / "live.jsonl"
    f.write_text("\n".join(json.dumps(line) for line in [
        {"kind": 0, "v": {"requests": [req(0, "initial prompt")]}},
        {"kind": 1, "k": ["inputState", "inputText"], "v": "typing..."},
        {"kind": 2, "k": ["requests"], "v": [req(1, "pushed prompt")]},
        {"kind": 2, "k": ["requests", 1, "response"], "v": [{"value": "assistant reply"}]},
    ]) + "\n")

    assert copilot.discover_projects() == {str(repo): [f]}
    texts = [e["text"] for e in copilot.extract_day_text([f], date(2026, 1, 15))]
    assert texts == ["initial prompt", "pushed prompt"]


def _write_cli_session(root: Path, session_id: str, cwd: Path | None, events: list[dict],
                       yaml_cwd: bool = True) -> Path:
    session_dir = root / session_id
    session_dir.mkdir(parents=True)
    if yaml_cwd and cwd:
        (session_dir / "workspace.yaml").write_text(f"id: {session_id}\ncwd: {cwd}\n")
    start = {"type": "session.start", "data": {"context": {"cwd": str(cwd)}}, "id": "start",
             "timestamp": "2026-01-15T08:00:00Z"}
    f = session_dir / "events.jsonl"
    f.write_text("\n".join(json.dumps(e) for e in [start, *events]) + "\n")
    return f


def _cli_message(event_id: str, ts: str, content: str, source: str | None = None) -> dict:
    data = {"content": content, "transformedContent": f"<current_datetime/>\n{content}"}
    if source:
        data["source"] = source
    return {"type": "user.message", "data": data, "id": event_id, "timestamp": ts}


@pytest.mark.parametrize("yaml_cwd", [True, False])
def test_discover_projects_maps_cli_sessions_by_cwd(tmp_path, monkeypatch, yaml_cwd):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    sessions = tmp_path / "session-state"
    monkeypatch.setattr(copilot, "CLI_SESSION_DIR", sessions)
    f = _write_cli_session(sessions, "s1", repo / "sub", [], yaml_cwd=yaml_cwd)
    _write_cli_session(sessions, "s2", tmp_path, [])  # not a git repo
    (sessions / "s3").mkdir()  # no events.jsonl

    assert copilot.discover_projects() == {str(repo): [f]}


def test_cli_extract_keeps_only_typed_prompts_for_the_day(tmp_path):
    f = _write_cli_session(tmp_path, "s1", tmp_path, [
        _cli_message("m1", "2026-01-15T10:00:00Z", "fix the login bug"),
        _cli_message("m2", "2026-01-15T10:01:00Z", "", source="memory"),
        _cli_message("m3", "2026-01-15T10:02:00Z", "Make the change", source="agent-123"),
        _cli_message("m4", "2026-01-15T10:03:00Z", "<diff-abc>\n:100644 M file.swift"),
        _cli_message("m5", "2026-01-16T10:00:00Z", "other day"),
        {"type": "assistant.message", "data": {"content": "done"}, "id": "a1",
         "timestamp": "2026-01-15T10:04:00Z"},
        _cli_message("m6", "2026-01-15T09:00:00Z", "add a retry button"),
    ])

    entries = copilot.extract_day_text([f], date(2026, 1, 15))
    assert [e["text"] for e in entries] == ["add a retry button", "fix the login bug"]


def test_extract_day_text_picks_matching_day(tmp_path):
    f = _write_session(tmp_path, "s1", [
        ("fix the login bug", "2026-01-15T10:00:00Z"),
        ("other day message", "2026-01-16T10:00:00Z"),
    ])

    entries = copilot.extract_day_text([f], date(2026, 1, 15))
    assert [e["text"] for e in entries] == ["fix the login bug"]


def test_extract_day_text_dedupes_by_request_id_across_files(tmp_path):
    f1 = _write_session(tmp_path, "s1", [("same message", "2026-01-15T09:00:00Z")])
    f2 = tmp_path / "s2.json"
    f2.write_text(f1.read_text())  # same requestId ("req_0") in a second file

    entries = copilot.extract_day_text([f1, f2], date(2026, 1, 15))
    assert len(entries) == 1


def test_extract_day_text_sorted_by_time(tmp_path):
    f = _write_session(tmp_path, "s1", [
        ("second", "2026-01-15T12:00:00Z"),
        ("first", "2026-01-15T09:00:00Z"),
    ])

    entries = copilot.extract_day_text([f], date(2026, 1, 15))
    assert [e["text"] for e in entries] == ["first", "second"]
