import sys
from datetime import date

import pytest

from devbrief import cli
from devbrief.core import log_writer


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["devbrief", *argv])
    return cli.main()


def _result(status, **kw):
    return {"repo_root": "/r/repo", "date": "2026-01-15", "status": status, **kw}


def test_preview_exit_1_on_error(monkeypatch, capsys):
    monkeypatch.setattr(cli.pipeline, "preview_daily", lambda day, project=None: [
        _result("previewed", text="ok brief"), _result("error", error="boom")])
    assert _run(monkeypatch, "generate", "--preview", "--date", "2026-01-15") == 1
    out = capsys.readouterr()
    assert "ok brief" in out.out
    assert "boom" in out.err


def test_preview_exit_0_without_errors(monkeypatch):
    monkeypatch.setattr(cli.pipeline, "preview_daily", lambda day, project=None: [
        _result("previewed", text="t"), _result("skipped_no_activity")])
    assert _run(monkeypatch, "generate", "--preview", "--date", "2026-01-15") == 0


def test_generate_exit_0_even_with_error(monkeypatch):
    monkeypatch.setattr(cli.pipeline, "run_daily", lambda day=None, project=None: [_result("error")])
    assert _run(monkeypatch, "generate", "--date", "2026-01-15") == 0


def test_bad_date_is_clean_error(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "generate", "--date", "bad")
    assert exc.value.code == 2
    assert "invalid date" in capsys.readouterr().err


def test_bad_since_is_clean_error(monkeypatch):
    with pytest.raises(SystemExit):
        _run(monkeypatch, "log", "--since", "nope")


def test_log_output_format(monkeypatch, capsys):
    entry = log_writer.LogEntry(date(2026, 1, 15), "repo", "/r/repo", "line1\n\nline2")
    monkeypatch.setattr(cli.log_writer, "read_filtered", lambda **kw: [entry])
    assert _run(monkeypatch, "log") == 0
    assert capsys.readouterr().out == "=== 2026-01-15 | repo | /r/repo ===\nline1\n\nline2\n\n"


def test_log_no_entries(monkeypatch, capsys):
    monkeypatch.setattr(cli.log_writer, "read_filtered", lambda **kw: [])
    _run(monkeypatch, "log")
    assert capsys.readouterr().out.strip() == "(no entries)"
