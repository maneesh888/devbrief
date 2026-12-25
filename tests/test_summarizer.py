import json
import subprocess
from pathlib import Path

import pytest

from devbrief.core import summarizer


def _claude_result(text, **fields):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                       "result": text, **fields})


def test_summarize_builds_prompt_and_invokes_claude_cli(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("Worked on X today.\n"), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    text = summarizer.summarize("my-repo", [{"subject": "did a thing"}], [{"text": "worked on X"}])

    assert text == "Worked on X today."
    cmd = captured["cmd"]
    assert cmd[0] == "/fake/bin/claude"
    assert "-p" in cmd
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[-1] != "my-repo"
    prompt = captured["input"]
    assert "my-repo" in prompt
    assert "did a thing" in prompt
    assert "worked on X" in prompt


def test_summarize_includes_branch_when_given(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("ok"), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    summarizer.summarize("my-repo", [], [], branch="feature/agentic_workflow")

    prompt = captured["input"]
    assert "feature/agentic_workflow" in prompt


def test_summarize_omits_branch_line_when_none(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("ok"), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    summarizer.summarize("my-repo", [], [])

    prompt = captured["input"]
    assert "Branch:" not in prompt


def test_summarize_raises_with_stderr_on_nonzero_exit(monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Not logged in")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    try:
        summarizer.summarize("my-repo", [], [])
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "Not logged in" in str(e)


def test_summarize_reports_launch_error_when_no_fallback_available(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError("claude binary not found")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_copilot_bin", lambda: None)

    with pytest.raises(RuntimeError, match="claude binary not found"):
        summarizer.summarize("my-repo", [], [])


def test_resolve_claude_bin_prefers_env_override(monkeypatch):
    monkeypatch.setenv("DEVBRIEF_CLAUDE_BIN", "/custom/claude")
    assert summarizer._resolve_claude_bin() == "/custom/claude"


def test_resolve_claude_bin_falls_back_to_path_lookup(monkeypatch):
    monkeypatch.delenv("DEVBRIEF_CLAUDE_BIN", raising=False)
    monkeypatch.setattr(summarizer.shutil, "which", lambda name: "/usr/local/bin/claude")
    assert summarizer._resolve_claude_bin() == "/usr/local/bin/claude"


def test_build_env_fills_in_missing_user(monkeypatch):
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.delenv("LOGNAME", raising=False)
    monkeypatch.setattr(summarizer.getpass, "getuser", lambda: "fakeuser")

    env = summarizer._build_env()
    assert env["USER"] == "fakeuser"
    assert env["LOGNAME"] == "fakeuser"


def test_summarize_passes_env_with_user_to_subprocess(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("ok"), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    summarizer.summarize("my-repo", [], [])
    assert captured["env"] is not None
    assert captured["env"].get("USER")


def test_load_system_prompt_falls_back_to_default_when_no_override(tmp_path, monkeypatch):
    monkeypatch.setattr(summarizer.config, "PROMPT_PATH", tmp_path / "prompt_override.txt")
    assert summarizer._load_system_prompt() == summarizer.DEFAULT_SYSTEM_PROMPT


def test_load_system_prompt_falls_back_to_default_when_override_is_blank(tmp_path, monkeypatch):
    override_path = tmp_path / "prompt_override.txt"
    override_path.write_text("   \n")
    monkeypatch.setattr(summarizer.config, "PROMPT_PATH", override_path)
    assert summarizer._load_system_prompt() == summarizer.DEFAULT_SYSTEM_PROMPT


def test_load_system_prompt_uses_override_when_present(tmp_path, monkeypatch):
    override_path = tmp_path / "prompt_override.txt"
    override_path.write_text("Write a haiku about the day's commits.")
    monkeypatch.setattr(summarizer.config, "PROMPT_PATH", override_path)
    assert summarizer._load_system_prompt() == "Write a haiku about the day's commits."


def test_summarize_uses_overridden_prompt(tmp_path, monkeypatch):
    override_path = tmp_path / "prompt_override.txt"
    override_path.write_text("Custom prompt text.")
    monkeypatch.setattr(summarizer.config, "PROMPT_PATH", override_path)

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("ok"), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")

    summarizer.summarize("my-repo", [], [])
    prompt = captured["input"]
    assert prompt.startswith("Custom prompt text.")


def test_summarize_returns_empty_for_no_work_marker(monkeypatch):
    class _R:
        returncode = 0
        stdout = _claude_result(f"{summarizer.NO_WORK_MARKER}\n")
        stderr = ""

    monkeypatch.setattr(summarizer.subprocess, "run", lambda *a, **k: _R())
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")
    assert summarizer.summarize("proj", [], [{"text": "how do I format this?"}]) == ""


def test_resolve_claude_bin_is_none_when_not_installed(monkeypatch, tmp_path):
    monkeypatch.delenv("DEVBRIEF_CLAUDE_BIN", raising=False)
    monkeypatch.setattr(summarizer.shutil, "which", lambda name: None)
    monkeypatch.setattr(summarizer.Path, "home", lambda: tmp_path)

    assert summarizer._resolve_claude_bin() is None


def test_resolve_codex_bin_prefers_env_then_path(monkeypatch):
    monkeypatch.setenv("DEVBRIEF_CODEX_BIN", "/env/codex")
    assert summarizer._resolve_codex_bin() == "/env/codex"

    monkeypatch.delenv("DEVBRIEF_CODEX_BIN")
    monkeypatch.setattr(summarizer.shutil, "which", lambda name: "/usr/bin/codex")
    assert summarizer._resolve_codex_bin() == "/usr/bin/codex"


def test_summarize_falls_back_to_codex_when_claude_missing(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs.get("input")
        out_path = cmd[cmd.index("-o") + 1]
        with open(out_path, "w") as f:
            f.write("- Did X.\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="transcript noise", stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: "/fake/bin/codex")

    text = summarizer.summarize("my-repo", [{"subject": "did a thing"}], [])

    assert text == "- Did X."
    cmd = captured["cmd"]
    assert cmd[:2] == ["/fake/bin/codex", "exec"]
    assert cmd[-1] == "-"
    assert "did a thing" in captured["input"]


def test_summarize_codex_no_work_marker_returns_empty(monkeypatch):
    def fake_run(cmd, **kwargs):
        with open(cmd[cmd.index("-o") + 1], "w") as f:
            f.write("NO_WORK")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: "/fake/bin/codex")

    assert summarizer.summarize("my-repo", [], []) == ""


def test_summarize_codex_nonzero_exit_raises(monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not logged in")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: "/fake/bin/codex")

    try:
        summarizer.summarize("my-repo", [], [])
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "not logged in" in str(e)


def test_summarize_codex_missing_output_file_raises(monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: "/fake/bin/codex")

    try:
        summarizer.summarize("my-repo", [], [])
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "no output" in str(e)


def test_summarize_raises_when_no_cli_installed(monkeypatch):
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: None)
    monkeypatch.setattr(summarizer, "_resolve_copilot_bin", lambda: None)

    try:
        summarizer.summarize("my-repo", [], [])
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "No summarizer found" in str(e)


def _mock_providers(monkeypatch, outcomes):
    calls = []
    for name in ("claude", "codex", "copilot"):
        monkeypatch.setattr(summarizer, f"_resolve_{name}_bin",
                            lambda name=name: f"/fake/{name}" if name in outcomes else None)

        def run(binary, prompt, name=name):
            calls.append((name, prompt))
            outcome = outcomes[name]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        monkeypatch.setattr(summarizer, f"_run_{name}", run)
    return calls


@pytest.mark.parametrize("failure", [
    RuntimeError("usage limit reached"),
    RuntimeError("subscription expired"),
    RuntimeError("subscription required; billing issue"),
    RuntimeError("not logged in"),
    subprocess.TimeoutExpired(["claude", "private evidence"], 60),
    FileNotFoundError("binary removed"),
    PermissionError("binary not executable"),
    "   ",
])
def test_claude_failure_falls_back_to_codex_with_same_evidence(monkeypatch, failure):
    calls = _mock_providers(monkeypatch, {
        "claude": failure, "codex": "- Fixed login.", "copilot": "must not run",
    })
    assert summarizer.summarize("project", [{"subject": "fix login"}],
                                [{"text": "checked login"}], branch="fix/auth") == "- Fixed login."
    assert [name for name, _ in calls] == ["claude", "codex"]
    assert calls[0][1] == calls[1][1]
    assert all(value in calls[1][1] for value in ("project", "fix login", "checked login", "fix/auth"))


def test_falls_back_to_copilot_after_both_providers_fail(monkeypatch):
    calls = _mock_providers(monkeypatch, {
        "claude": RuntimeError("Claude quota exhausted"),
        "codex": RuntimeError("Codex quota exhausted"),
        "copilot": "- Updated the API.",
    })
    assert summarizer.summarize("repo", [], []) == "- Updated the API."
    assert [name for name, _ in calls] == ["claude", "codex", "copilot"]
    assert len({prompt for _, prompt in calls}) == 1


def test_copilot_can_be_the_only_installed_provider(monkeypatch):
    calls = _mock_providers(monkeypatch, {"copilot": "- Updated the API."})
    assert summarizer.summarize("repo", [], []) == "- Updated the API."
    assert [name for name, _ in calls] == ["copilot"]


@pytest.mark.parametrize("env, expected", [
    (None, ["codex", "copilot", "claude"]),
    ("copilot, Codex", ["copilot", "codex"]),
    ("bogus,codex,codex", ["codex"]),
    ("bogus", ["codex", "copilot", "claude"]),
])
def test_provider_order_defaults_to_codex_first_and_honours_env(monkeypatch, env, expected):
    if env is None:
        monkeypatch.delenv("DEVBRIEF_PROVIDERS", raising=False)
    else:
        monkeypatch.setenv("DEVBRIEF_PROVIDERS", env)
    assert summarizer._configured_order() == expected


def test_failed_provider_is_tried_last_for_rest_of_run(monkeypatch):
    calls = _mock_providers(monkeypatch, {
        "claude": RuntimeError("payment past due"), "codex": RuntimeError("offline"), "copilot": "- Done.",
    })
    summarizer.summarize("repo", [], [])
    calls.clear()
    assert summarizer.summarize("repo", [], []) == "- Done."
    assert [name for name, _ in calls] == ["copilot"]

    _mock_providers(monkeypatch, {name: RuntimeError("down") for name in summarizer.PROVIDERS})
    with pytest.raises(RuntimeError, match="claude.*codex.*copilot|copilot.*claude.*codex"):
        summarizer.summarize("repo", [], [])


@pytest.mark.parametrize("provider", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("text, expected", [("- Completed work.", "- Completed work."), (" NO_WORK\n", "")])
def test_success_stops_fallback_including_no_work(monkeypatch, provider, text, expected):
    names = ["claude", "codex", "copilot"]
    calls = _mock_providers(monkeypatch, {name: text for name in names[names.index(provider):]})
    assert summarizer.summarize("repo", [], []) == expected
    assert [name for name, _ in calls] == [provider]


def test_all_failures_report_each_provider_without_timeout_prompt(monkeypatch, caplog):
    _mock_providers(monkeypatch, {
        "claude": RuntimeError("usage limit reached"),
        "codex": subprocess.TimeoutExpired(["codex", "private evidence"], 120),
        "copilot": RuntimeError("not logged in"),
    })
    with pytest.raises(RuntimeError) as caught:
        summarizer.summarize("repo", [], [])
    error = str(caught.value)
    assert "claude: usage limit reached" in error
    assert "codex: timed out after 120 seconds" in error
    assert "copilot: not logged in" in error
    assert "private evidence" not in error + caplog.text


@pytest.mark.parametrize("output", [
    _claude_result("You've hit your limit · resets 3pm", is_error=True),
    _claude_result("API Error: Rate limit reached", is_error=True),
    _claude_result("Subscription expired; renew your subscription", is_error=True),
    _claude_result("Billing error: subscription is not active", is_error=True),
    json.dumps({"subtype": "error_during_execution", "errors": ["service unavailable"]}),
    "not JSON",
    "[]",
    "{}",
    _claude_result(""),
])
def test_claude_error_output_with_zero_exit_triggers_fallback(monkeypatch, output):
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/claude")
    monkeypatch.setattr(summarizer, "_resolve_codex_bin", lambda: "/fake/codex")
    monkeypatch.setattr(summarizer, "_run_codex", lambda *args: "- Fixed the bug.")
    monkeypatch.setattr(summarizer.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 0, stdout=output, stderr=""))
    assert summarizer.summarize("repo", [], []) == "- Fixed the bug."


def test_copilot_invocation_produces_only_response_and_disables_tools(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(cmd=cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="- Tested the API.\n", stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    assert summarizer._run_copilot("/fake/copilot", "evidence") == "- Tested the API."
    cmd = captured["cmd"]
    assert cmd[:3] == ["/fake/copilot", "-p", "evidence"]
    assert "--silent" in cmd
    assert "--available-tools=" in cmd
    assert "--no-ask-user" in cmd
    assert "--no-custom-instructions" in cmd
    assert "--allow-all" not in cmd and "--allow-all-tools" not in cmd
    assert captured["stdin"] == subprocess.DEVNULL
    assert captured["timeout"] == summarizer.TIMEOUT_SECONDS * 2
    assert captured["env"]["USER"]


@pytest.mark.parametrize("provider", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("error", ["Usage limit reached", "Subscription expired", "Billing error"])
def test_provider_reports_error_from_stdout_when_stderr_empty(monkeypatch, provider, error):
    monkeypatch.setattr(summarizer.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 1, stdout=error, stderr=""))
    with pytest.raises(RuntimeError, match=error):
        getattr(summarizer, f"_run_{provider}")(f"/fake/{provider}", "evidence")


def test_resolve_copilot_prefers_env_then_path(monkeypatch):
    monkeypatch.setenv("DEVBRIEF_COPILOT_BIN", "/custom/copilot")
    assert summarizer._resolve_copilot_bin() == "/custom/copilot"
    monkeypatch.delenv("DEVBRIEF_COPILOT_BIN")
    monkeypatch.setattr(summarizer.shutil, "which", lambda name: "/path/copilot")
    assert summarizer._resolve_copilot_bin() == "/path/copilot"


@pytest.mark.parametrize("provider", ["codex", "copilot"])
def test_resolve_fallback_without_shell_path(monkeypatch, tmp_path, provider):
    monkeypatch.delenv(f"DEVBRIEF_{provider.upper()}_BIN", raising=False)
    monkeypatch.setattr(summarizer.shutil, "which", lambda name: None)
    monkeypatch.setattr(summarizer.Path, "home", lambda: tmp_path)
    binary = tmp_path / ".local/bin" / provider
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    assert getattr(summarizer, f"_resolve_{provider}_bin")() == str(binary)


def test_first_executable_skips_non_executable_files_and_directories(tmp_path):
    file = tmp_path / "not-executable"
    file.write_text("contents")
    assert summarizer._first_executable([tmp_path / "missing", tmp_path, file]) is None


def _capture_prompt(monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["prompt"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout=_claude_result("- Did work."), stderr="")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    monkeypatch.setattr(summarizer, "_resolve_claude_bin", lambda: "/fake/bin/claude")
    return captured


def test_prompt_drops_merges_and_keeps_commit_reasons_with_times(monkeypatch):
    captured = _capture_prompt(monkeypatch)
    commits = [
        {"subject": "Merge branch 'develop' into feature", "date": "2026-11-13T09:00:00+04:00", "body": ""},
        {"subject": "Revert \"Show balance first\"", "date": "2026-11-13T16:42:10+04:00",
         "body": "This reverts commit abc123.\n\nBusiness asked to keep due date first.\n\nCo-authored-by: X <x@y>"},
    ]
    summarizer.summarize("repo", commits, [])

    prompt = captured["prompt"]
    assert "Merge branch" not in prompt
    assert "- 16:42 Revert \"Show balance first\" (Business asked to keep due date first.)" in prompt
    assert "Co-authored-by" not in prompt and "This reverts commit" not in prompt


def test_prompt_samples_messages_across_whole_day(monkeypatch):
    from datetime import datetime, timedelta
    captured = _capture_prompt(monkeypatch)
    start = datetime(2026, 11, 13, 8, 0)
    messages = [{"text": f"msg-{i:03d}", "time": start + timedelta(minutes=5 * i)} for i in range(200)]
    summarizer.summarize("repo", [], messages)

    prompt = captured["prompt"]
    assert prompt.count("msg-") == summarizer.MAX_MESSAGES
    assert "- 08:00 msg-000" in prompt
    assert "msg-19" in prompt  # evening messages are no longer cut off


@pytest.mark.parametrize("provider", ["claude", "codex", "copilot"])
def test_providers_run_in_neutral_workdir_not_home(monkeypatch, provider):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="stop")

    monkeypatch.setattr(summarizer.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError):
        getattr(summarizer, f"_run_{provider}")(f"/fake/{provider}", "evidence")

    cwd = Path(captured["cwd"])
    assert cwd == summarizer.config.WORKDIR
    assert cwd.is_dir() and cwd != Path.home()
    assert list(cwd.iterdir()) == []
