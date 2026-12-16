import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from devbrief.core import checkpoint, log_writer, pipeline, summarizer


def _patch_state(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoint, "CHECKPOINT_PATH", tmp_path / "checkpoint.json")
    monkeypatch.setattr(log_writer, "LOG_PATH", tmp_path / "devbrief.log")


def test_skips_when_no_activity(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])

    result = pipeline.generate_brief_for_project("/fake/repo", date(2026, 1, 15), sources_files={})
    assert result["status"] == "skipped_no_activity"
    assert checkpoint.is_processed("/fake/repo", date(2026, 1, 15)) is True


def test_marks_error_on_summarize_failure_and_allows_retry(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [{"subject": "did a thing"}])

    def boom(repo_name, commits, messages, branch=None):
        raise RuntimeError("claude CLI not found")

    monkeypatch.setattr(pipeline, "summarize", boom)

    result = pipeline.generate_brief_for_project("/fake/repo", date(2026, 1, 15), sources_files={})
    assert result["status"] == "error"
    # Not "done" -> should retry next time.
    assert checkpoint.is_processed("/fake/repo", date(2026, 1, 15)) is False


@pytest.mark.parametrize("operation", ["generate", "preview"])
@pytest.mark.parametrize("fallback", ["codex", "copilot"])
def test_quota_fallback_generates_brief_without_saving_error_text(monkeypatch, tmp_path, operation, fallback):
    _patch_state(monkeypatch, tmp_path)
    day = pipeline.today_local()
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda *args: [{"subject": "Fixed login"}])
    for name in ("claude", "codex", "copilot"):
        monkeypatch.setattr(summarizer, f"_resolve_{name}_bin", lambda name=name: f"/fake/{name}")
    calls = []

    def fake_run(cmd, **kwargs):
        name = cmd[0].split("/")[-1]
        calls.append(name)
        if name == "claude":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({
                "subtype": "success", "is_error": True, "result": "You've hit your limit",
            }), stderr="")
        if name != fallback:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Usage exhausted")
        if name == "codex":
            Path(cmd[cmd.index("-o") + 1]).write_text("- Fixed login.")
        return subprocess.CompletedProcess(cmd, 0, stdout="- Fixed login.", stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    run = pipeline.generate_brief_for_project if operation == "generate" else pipeline.preview_brief_for_project
    result = run("/fake/repo", day, sources_files={})
    assert result["status"] == ("generated" if operation == "generate" else "previewed")
    assert result["text"] == "- Fixed login."
    assert calls == (["claude", "codex"] if fallback == "codex" else ["claude", "codex", "copilot"])
    if operation == "generate":
        assert checkpoint.is_processed("/fake/repo", day)
        assert [entry.text for entry in log_writer.read_all()] == ["- Fixed login."]
    else:
        assert checkpoint.all_entries() == {}
        assert log_writer.read_all() == []


def test_all_providers_fail_then_retry_successfully(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    day = pipeline.today_local()
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda *args: [{"subject": "Fixed login"}])
    for name in ("claude", "codex", "copilot"):
        monkeypatch.setattr(summarizer, f"_resolve_{name}_bin", lambda name=name: f"/fake/{name}")
    monkeypatch.setattr(summarizer.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Usage exhausted"))
    result = pipeline.generate_brief_for_project("/fake/repo", day, sources_files={})
    assert result["status"] == "error"
    assert all(name in result["error"] for name in ("claude", "codex", "copilot"))
    assert not checkpoint.is_processed("/fake/repo", day)
    assert log_writer.read_all() == []

    monkeypatch.setattr(summarizer, "_run_copilot", lambda *args: "- Fixed login.")
    result = pipeline.generate_brief_for_project("/fake/repo", day, sources_files={})
    assert result["status"] == "generated"
    assert checkpoint.is_processed("/fake/repo", day)
    assert [entry.text for entry in log_writer.read_all()] == ["- Fixed login."]


def test_generates_and_writes_log(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    today = pipeline.today_local()
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [{"subject": "did a thing"}])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "extract_day_text",
        lambda files, day: [{"text": "worked on X", "time": None}],
    )
    monkeypatch.setattr(pipeline, "summarize", lambda repo_name, commits, messages, branch=None: "Worked on X today.")

    result = pipeline.generate_brief_for_project("/fake/repo", today, sources_files={"claude_code": []})
    assert result["status"] == "generated"
    assert checkpoint.is_processed("/fake/repo", today) is True

    entries = log_writer.read_all()
    assert len(entries) == 1
    assert entries[0].text == "Worked on X today."


def test_merges_messages_across_multiple_sources(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    today = pipeline.today_local()
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "extract_day",
        lambda files, day: ([{"text": "from claude", "time": 2}], None),
    )
    monkeypatch.setattr(
        pipeline.REGISTRY["codex"], "extract_day_text",
        lambda files, day: [{"text": "from codex", "time": 1}],
    )

    captured = {}

    def fake_summarize(repo_name, commits, messages, branch=None):
        captured["messages"] = messages
        return "ok"

    monkeypatch.setattr(pipeline, "summarize", fake_summarize)

    result = pipeline.generate_brief_for_project(
        "/fake/repo", today, sources_files={"claude_code": [], "codex": []},
    )
    assert result["status"] == "generated"
    # Sorted by time across sources, not grouped by source.
    assert [m["text"] for m in captured["messages"]] == ["from codex", "from claude"]


def test_already_processed_short_circuits(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    checkpoint.mark("/fake/repo", date(2026, 1, 15), status="generated")

    called = {"gitlog": False}

    def fail_if_called(*args, **kwargs):
        called["gitlog"] = True
        raise AssertionError("should not be called when already processed")

    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", fail_if_called)

    result = pipeline.generate_brief_for_project("/fake/repo", date(2026, 1, 15), sources_files={})
    assert result["status"] == "already_processed"
    assert called["gitlog"] is False


def test_run_daily_filters_by_project(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.source_config, "enabled_names", lambda: ["claude_code"])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "discover_projects",
        lambda: {"/fake/repo-a": [], "/fake/repo-b": []},
    )
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])

    results = pipeline.run_daily(day=date(2026, 1, 15), project="repo-a")
    assert [r["repo_root"] for r in results] == ["/fake/repo-a"]


def test_run_daily_only_queries_enabled_sources(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.source_config, "enabled_names", lambda: ["claude_code"])
    monkeypatch.setattr(pipeline.REGISTRY["claude_code"], "discover_projects", lambda: {"/fake/repo": []})

    def fail_if_called():
        raise AssertionError("disabled source should not be discovered")

    monkeypatch.setattr(pipeline.REGISTRY["codex"], "discover_projects", fail_if_called)
    monkeypatch.setattr(pipeline.REGISTRY["copilot"], "discover_projects", fail_if_called)
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])

    results = pipeline.run_daily(day=date(2026, 1, 15))
    assert [r["repo_root"] for r in results] == ["/fake/repo"]


def test_wait_for_network_polls_until_reachable(monkeypatch):
    attempts = []

    def connect(address, timeout):
        attempts.append(address[0])
        if len(attempts) < 4:
            raise OSError("offline")
        return type("Conn", (), {"close": lambda self: None})()

    monkeypatch.setattr(pipeline.socket, "create_connection", connect)
    monkeypatch.setattr(pipeline.time, "sleep", lambda seconds: None)
    assert pipeline.wait_for_network(timeout=60) is True
    assert len(attempts) == 4


def test_wait_for_network_gives_up_after_timeout(monkeypatch):
    monkeypatch.setattr(pipeline.socket, "create_connection",
                        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(pipeline.time, "sleep", lambda seconds: None)
    assert pipeline.wait_for_network(timeout=0) is False


def test_run_catchup_retries_failed_past_days_and_skips_done_ones(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    today = pipeline.today_local()
    failed_day, done_day = today - timedelta(days=2), today - timedelta(days=1)
    monkeypatch.setattr(pipeline.source_config, "enabled_names", lambda: ["claude_code"])
    monkeypatch.setattr(pipeline.REGISTRY["claude_code"], "discover_projects", lambda: {"/fake/repo": []})
    checkpoint.mark("/fake/repo", failed_day, status="error", error="quota")
    checkpoint.mark("/fake/repo", done_day, status="generated")
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day",
                        lambda repo, day: [{"subject": "Fixed login"}] if day == failed_day else [])
    monkeypatch.setattr(pipeline, "summarize", lambda *args, **kwargs: "- Fixed login.")

    results = pipeline.run_catchup(days=3)
    assert [(r["date"], r["status"]) for r in results] == [
        (failed_day.isoformat(), "generated"),
        (done_day.isoformat(), "already_processed"),
        (today.isoformat(), "skipped_no_activity"),
    ]
    assert [entry.text for entry in log_writer.read_all()] == ["- Fixed login."]


def test_preview_does_not_touch_checkpoint_or_log(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    today = pipeline.today_local()
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [{"subject": "did a thing"}])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "extract_day_text",
        lambda files, day: [{"text": "worked on X", "time": None}],
    )
    monkeypatch.setattr(pipeline, "summarize", lambda repo_name, commits, messages, branch=None: "Worked on X today.")

    result = pipeline.preview_brief_for_project("/fake/repo", today, sources_files={"claude_code": []})
    assert result["status"] == "previewed"
    assert result["text"] == "Worked on X today."
    assert checkpoint.is_processed("/fake/repo", today) is False
    assert log_writer.read_all() == []


def test_preview_skips_when_no_activity_without_marking_checkpoint(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])

    result = pipeline.preview_brief_for_project("/fake/repo", date(2026, 1, 15), sources_files={})
    assert result["status"] == "skipped_no_activity"
    assert checkpoint.is_processed("/fake/repo", date(2026, 1, 15)) is False


def test_preview_runs_even_when_already_generated(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    today = pipeline.today_local()
    checkpoint.mark("/fake/repo", today, status="generated")
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [{"subject": "did a thing"}])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "extract_day_text",
        lambda files, day: [{"text": "worked on X", "time": None}],
    )
    monkeypatch.setattr(pipeline, "summarize", lambda repo_name, commits, messages, branch=None: "Worked on X today.")

    # Unlike generate_brief_for_project, preview ignores the checkpoint entirely.
    result = pipeline.preview_brief_for_project("/fake/repo", today, sources_files={"claude_code": []})
    assert result["status"] == "previewed"


def test_preview_marks_error_without_touching_checkpoint(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)

    def boom(repo_name, commits, messages, branch=None):
        raise RuntimeError("claude CLI not found")

    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [{"subject": "did a thing"}])
    monkeypatch.setattr(pipeline, "summarize", boom)

    result = pipeline.preview_brief_for_project("/fake/repo", date(2026, 1, 15), sources_files={})
    assert result["status"] == "error"
    assert checkpoint.is_processed("/fake/repo", date(2026, 1, 15)) is False


def test_preview_daily_filters_by_project(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline.source_config, "enabled_names", lambda: ["claude_code"])
    monkeypatch.setattr(
        pipeline.REGISTRY["claude_code"], "discover_projects",
        lambda: {"/fake/repo-a": [], "/fake/repo-b": []},
    )
    monkeypatch.setattr(pipeline.gitlog, "commits_for_day", lambda repo, day: [])

    results = pipeline.preview_daily(day=date(2026, 1, 15), project="repo-a")
    assert [r["repo_root"] for r in results] == ["/fake/repo-a"]


def test_clear_all_data_removes_log_and_checkpoint(monkeypatch, tmp_path):
    _patch_state(monkeypatch, tmp_path)
    checkpoint.mark("/fake/repo", date(2026, 1, 15), status="generated")
    log_writer.append("/fake/repo", date(2026, 1, 15), "some brief")

    pipeline.clear_all_data()

    assert checkpoint.all_entries() == {}
    assert log_writer.read_all() == []
