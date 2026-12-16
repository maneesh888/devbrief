import os
import subprocess
import threading
import time
from datetime import date
from pathlib import Path

from devbrief.core import checkpoint, config, gitlog, log_writer, pipeline, transcripts
from devbrief.core.sources import codex, copilot


def _patch(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoint, "CHECKPOINT_PATH", tmp_path / "checkpoint.json")
    monkeypatch.setattr(log_writer, "LOG_PATH", tmp_path / "devbrief.log")
    monkeypatch.setattr(config, "LOCK_PATH", tmp_path / ".lock")


def test_atomic_writes_leave_no_tmp(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    checkpoint.mark("/r", date(2026, 1, 1), "generated")
    log_writer.append("/r", date(2026, 1, 1), "x")
    assert sorted(p.name for p in tmp_path.iterdir() if p.name != ".lock") == ["checkpoint.json", "devbrief.log"]


def test_concurrent_marks_keep_all_keys(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    days = [date(2026, 1, i + 1) for i in range(12)]
    threads = [threading.Thread(target=checkpoint.mark, args=("/r", d, "generated")) for d in days]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(checkpoint.all_entries()["/r"]) == 12


def test_concurrent_appends_keep_all_entries(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    threads = [threading.Thread(target=log_writer.append, args=("/r", date(2026, 1, i + 1), f"t{i}")) for i in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(log_writer.read_all()) == 10


def test_prune_called_once(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(pipeline.log_writer, "prune_older_than", lambda d: calls.append(d) or 0)
    monkeypatch.setattr(pipeline, "_resolve_projects", lambda p: {"/a": {}, "/b": {}})
    monkeypatch.setattr(pipeline, "generate_brief_for_project", lambda *a, **k: {"status": "x"})
    pipeline.run_daily(day=date(2026, 1, 1))
    assert len(calls) == 1
    pipeline.run_catchup()
    assert len(calls) == 2


def _line(ts, uuid, text="hi", branch="main"):
    import json
    return json.dumps({"type": "user", "uuid": uuid, "timestamp": ts, "gitBranch": branch,
                       "message": {"role": "user", "content": text}})


def test_extract_day_single_pass_matches_wrappers(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join([_line("2026-01-15T10:00:00Z", "a", branch="dev"),
                            _line("2026-01-15T11:00:00Z", "b", branch="dev"),
                            _line("2026-01-15T12:00:00Z", "c", branch="x")]) + "\n")
    day = date(2026, 1, 15)
    entries, branch = transcripts.extract_day([f], day)
    assert entries == transcripts.extract_day_text([f], day)
    assert branch == transcripts.dominant_branch([f], day) == "dev"


def test_old_mtime_file_skipped(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(_line("2026-01-15T10:00:00Z", "a") + "\n")
    old = time.mktime((2026, 1, 1, 0, 0, 0, 0, 0, -1))
    os.utime(f, (old, old))
    assert transcripts.extract_day([f], date(2026, 1, 15)) == ([], None)


def test_git_author_escaped(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        out = "a.b+c@x.com\n" if "config" in cmd else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(gitlog.subprocess, "run", fake_run)
    assert gitlog.commits_for_day("/r", date(2026, 1, 1)) == []
    cmd, kw = seen[-1]
    assert cmd[cmd.index("--author") + 1] == r"<a\.b\+c@x\.com>"
    assert all(k["timeout"] == 30 for _, k in seen)


def test_git_no_email_returns_empty(monkeypatch):
    monkeypatch.setattr(gitlog, "_resolve_author_email", lambda r: None)
    monkeypatch.setattr(gitlog.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert gitlog.commits_for_day("/r", date(2026, 1, 1)) == []


def test_git_missing_or_timeout_returns_empty(monkeypatch):
    def boom(cmd, **kw):
        raise FileNotFoundError("git")
    monkeypatch.setattr(gitlog.subprocess, "run", boom)
    assert gitlog.commits_for_day("/r", date(2026, 1, 1)) == []

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 30)
    monkeypatch.setattr(gitlog.subprocess, "run", slow)
    assert gitlog.commits_for_day("/r", date(2026, 1, 1)) == []
