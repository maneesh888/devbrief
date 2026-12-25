import getpass
import json
import logging
import re
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config

MODEL = "haiku"
MAX_MESSAGES = 80
MAX_COMMIT_BODY_CHARS = 200
MAX_MESSAGE_CHARS = 300
TIMEOUT_SECONDS = 60
NO_WORK_MARKER = "NO_WORK"
logger = logging.getLogger(__name__)
PROVIDERS = ("claude", "codex", "copilot")
DEFAULT_PROVIDER_ORDER = ("codex", "copilot", "claude")


def _configured_order() -> list[str]:
    """DEVBRIEF_PROVIDERS (e.g. "copilot,codex") sets the order; providers it
    leaves out are not used. Unknown names are ignored."""
    raw = os.environ.get("DEVBRIEF_PROVIDERS", "")
    names = [n.strip().lower() for n in raw.split(",") if n.strip().lower() in PROVIDERS]
    return list(dict.fromkeys(names)) or list(DEFAULT_PROVIDER_ORDER)


_provider_order = _configured_order()

DEFAULT_SYSTEM_PROMPT = (
    "Write timesheet Description entries for one day of work on one project, using "
    "the commits and session notes given. Describe only what they show. The date "
    "heading is added separately, so do not write one.\n\n"
    "Format:\n"
    "- One line per distinct piece of work, each starting with '- ' (no numbers or "
    "times). A full day usually needs 8-12 lines; use fewer only when the evidence "
    "is thin. Merge true duplicates, but keep separate steps of a task separate.\n"
    "- Order the lines chronologically from morning to evening using the times "
    "given, and cover the whole day, not just the start.\n"
    "- Each line is one sentence that can stand alone as a record Description and "
    "names the specific screen, feature, API or component involved.\n"
    "- When the evidence shows why something changed, say so in the same line: a "
    "change that was reverted or redone and why, an updated or clarified "
    "requirement, a defect found during testing, or a review comment addressed. "
    "For example: 'Reworked the profile header layout after the requirement "
    "changed to show the company name first.'\n"
    "- Cover what was built, fixed, tested, verified or reviewed, including testing "
    "of backend APIs where that happened.\n\n"
    "Style rules:\n"
    "- Explain the work only. Write positive, factual statements in past tense.\n"
    "- No negative or filler statements such as 'nothing else was done', 'no "
    "changes finished', 'not completed', and no blockers.\n"
    "- Leave out version-control housekeeping: merging, rebasing, cherry-picking, "
    "committing, pushing, branch creation or cleanup, pull requests and resolving "
    "merge conflicts. Describe the code change itself instead.\n"
    "- Don't mention AI tools, agents, assistants, prompts, skills or workflows built "
    "around them. If a commit is about such tooling, describe it as development "
    "process or tooling improvements. Don't add verification steps the commits or "
    "session notes don't show.\n"
    "- The session notes are the developer's own chat messages. Use them only as "
    "evidence of work actually carried out. Messages that direct a change (fix, add, "
    "update, revert, correct a defect, adjust behaviour) show that work happened; "
    "describe it as completed work. Pure questions, requests for information, "
    "comparisons, explanations and plans are not work done on their own, but they "
    "can explain why a later change was made.\n"
    "- Output only the lines, with no headline, heading or closing summary.\n"
    "- If the evidence shows no concrete work carried out, output exactly "
    f"{NO_WORK_MARKER} and nothing else, with no explanation."
)


def _load_system_prompt() -> str:
    """The menu-bar app lets the user override the prompt by writing to
    config.PROMPT_PATH. Fall back to the built-in default if that file is
    missing or empty."""
    try:
        override = config.PROMPT_PATH.read_text().strip()
    except FileNotFoundError:
        return DEFAULT_SYSTEM_PROMPT
    return override or DEFAULT_SYSTEM_PROMPT


def _resolve_claude_bin() -> str | None:
    """launchd jobs don't inherit the shell PATH, so `claude` may not be
    found via PATH lookup alone — fall back to this machine's known
    install location (`~/.local/bin/claude`). None when not installed."""
    if override := os.environ.get("DEVBRIEF_CLAUDE_BIN"):
        return override
    if found := shutil.which("claude"):
        return found
    fallback = Path.home() / ".local" / "bin" / "claude"
    return str(fallback) if fallback.exists() else None


def _resolve_codex_bin() -> str | None:
    """Find Codex even with launchd's minimal PATH."""
    if override := os.environ.get("DEVBRIEF_CODEX_BIN"):
        return override
    if found := shutil.which("codex"):
        return found
    return _first_executable([
        Path.home() / ".local/bin/codex",
        Path("/opt/homebrew/bin/codex"),
        Path("/usr/local/bin/codex"),
        Path("/Applications/Codex.app/Contents/Resources/codex"),
        Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
    ])


def _resolve_copilot_bin() -> str | None:
    """Find the standalone GitHub Copilot CLI, not the legacy gh extension."""
    if override := os.environ.get("DEVBRIEF_COPILOT_BIN"):
        return override
    if found := shutil.which("copilot"):
        return found
    return _first_executable([
        Path.home() / ".local/bin/copilot",
        Path("/opt/homebrew/bin/copilot"),
        Path("/usr/local/bin/copilot"),
    ])


def _first_executable(paths: list[Path]) -> str | None:
    return next((str(path) for path in paths if path.is_file() and os.access(path, os.X_OK)), None)


def _workdir() -> str:
    """Empty, stable cwd for the provider CLIs. They inspect their working
    directory, and from $HOME that walks into protected folders (Music,
    OneDrive...), triggering macOS permission prompts. Stable so Claude keeps
    reusing a single project folder under ~/.claude/projects."""
    config.WORKDIR.mkdir(parents=True, exist_ok=True)
    return str(config.WORKDIR)


def _build_env() -> dict:
    """`claude` reports "Not logged in" if $USER is missing — even with a
    valid stored login — and launchd jobs aren't guaranteed to set it. Fill
    in USER/LOGNAME/HOME explicitly rather than trusting the ambient env."""
    env = os.environ.copy()
    user = env.get("USER") or getpass.getuser()
    env["USER"] = user
    env.setdefault("LOGNAME", user)
    env.setdefault("HOME", str(Path.home()))
    return env


_MERGE_RE = re.compile(r"^Merge (branch|pull request|remote-tracking branch|tag|commit)\b")
_TRAILER_RE = re.compile(r"^[A-Za-z][\w-]*-by: ")
_REVERT_BODY_RE = re.compile(r"^This reverts commit [0-9a-f]+\.?$")


def _is_merge(commit: dict) -> bool:
    return bool(_MERGE_RE.match(commit.get("subject", "")))


def _commit_line(commit: dict) -> str:
    """Time, subject and the body's first lines: bodies often carry the reason
    for a change (e.g. why it was reverted), which the brief should mention."""
    when = commit.get("date") or ""
    clock = f"{when[11:16]} " if len(when) >= 16 else ""
    body = " ".join(
        line.strip() for line in (commit.get("body") or "").splitlines()
        if line.strip() and not _REVERT_BODY_RE.match(line.strip()) and not _TRAILER_RE.match(line.strip())
    )
    detail = f" ({body[:MAX_COMMIT_BODY_CHARS]})" if body else ""
    return f"- {clock}{commit['subject']}{detail}"


def _clock(when) -> str:
    return f"{when:%H:%M} " if hasattr(when, "strftime") else ""


def _spread(items: list, limit: int) -> list:
    """Evenly samples a long day so evening messages aren't cut off."""
    if len(items) <= limit:
        return items
    step = len(items) / limit
    return [items[int(i * step)] for i in range(limit)]


def summarize(repo_name: str, commits: list[dict], messages: list[dict], branch: str | None = None) -> str:
    """Try Codex, Copilot, then Claude (or DEVBRIEF_PROVIDERS) using their existing CLI logins.
    Missing CLIs, usage/auth errors, timeouts and empty output trigger fallback.
    Returns "" only when a provider successfully reports NO_WORK."""
    commit_lines = "\n".join(_commit_line(c) for c in commits if not _is_merge(c)) or "(no commits)"
    msg_lines = "\n".join(
        f"- {_clock(m.get('time'))}{m['text'][:MAX_MESSAGE_CHARS]}" for m in _spread(messages, MAX_MESSAGES)
    ) or "(no recorded messages)"
    branch_line = f"Branch: {branch}\n\n" if branch else ""

    prompt = (
        f"{_load_system_prompt()}\n\n"
        f"Project: {repo_name}\n\n"
        f"{branch_line}"
        f"Commits:\n{commit_lines}\n\n"
        f"Session notes (developer chat messages, background evidence only):\n{msg_lines}"
    )

    failures = []
    attempted = False
    for name in list(_provider_order):
        binary = globals()[f"_resolve_{name}_bin"]()
        if not binary:
            failures.append(f"{name}: CLI not installed")
            continue
        attempted = True
        try:
            text = globals()[f"_run_{name}"](binary, prompt).strip()
            if not text:
                raise RuntimeError(f"{name} CLI produced no output")
            return "" if text == NO_WORK_MARKER else text
        except subprocess.TimeoutExpired as exc:
            # TimeoutExpired.__str__ includes the command and private evidence.
            error = f"timed out after {exc.timeout} seconds"
        except (RuntimeError, OSError) as exc:
            error = str(exc)
        failures.append(f"{name}: {error}")
        logger.warning("%s summarizer unavailable: %s", name, error)
        # One run summarizes many (project, day) pairs: try a provider that just
        # failed (billing, quota, timeout) last next time instead of first.
        _provider_order.remove(name)
        _provider_order.append(name)

    if not attempted:
        raise RuntimeError(
            "No summarizer found: install and log in to the `claude`, `codex` "
            "or `copilot` CLI (or set DEVBRIEF_CLAUDE_BIN / DEVBRIEF_CODEX_BIN / "
            "DEVBRIEF_COPILOT_BIN)."
        )
    raise RuntimeError("All summarizers failed: " + "; ".join(failures))


def _run_claude(claude_bin: str, prompt: str) -> str:
    result = subprocess.run(
        [claude_bin, "-p", "--model", MODEL, "--output-format", "json"],
        capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
        input=prompt,  # via stdin: keeps private evidence out of argv/ps
        cwd=_workdir(),  # neutral cwd: avoids picking up any particular project's CLAUDE.md/MCP config
        env=_build_env(),
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"claude CLI exited {result.returncode}: {detail}")
    # Quota/API failures can be reported in the result even with exit code 0.
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise RuntimeError("claude CLI produced invalid JSON output") from None
    if not isinstance(payload, dict):
        raise RuntimeError("claude CLI produced an invalid result")
    if payload.get("is_error") or payload.get("subtype", "success") != "success":
        detail = payload.get("result") or payload.get("errors") or payload.get("subtype")
        raise RuntimeError(f"claude CLI reported an error: {detail}")
    text = payload.get("result")
    if not isinstance(text, str):
        raise RuntimeError("claude CLI produced no output")
    return text.strip()


def _run_codex(codex_bin: str, prompt: str) -> str:
    """`codex exec` prints a transcript to stdout; `-o` writes only the final
    message to a file, which is what we want."""
    with tempfile.TemporaryDirectory() as tmp:
        out_path = Path(tmp) / "last_message.txt"
        result = subprocess.run(
            [codex_bin, "exec", "--skip-git-repo-check", "--ephemeral",
             "-s", "read-only", "-o", str(out_path), "-"],  # "-" = read prompt from stdin
            capture_output=True, text=True, timeout=TIMEOUT_SECONDS * 2,
            input=prompt,
            cwd=_workdir(), env=_build_env(),
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"codex CLI exited {result.returncode}: {detail}")
        try:
            return out_path.read_text().strip()
        except FileNotFoundError:
            raise RuntimeError("codex CLI produced no output") from None


def _run_copilot(copilot_bin: str, prompt: str) -> str:
    """Generate text without exposing filesystem or command tools to Copilot.

    The prompt stays in argv: `copilot --help` documents piped stdin only as
    extra *context* alongside -p, not as the prompt itself."""
    result = subprocess.run(
        [copilot_bin, "-p", prompt, "--silent", "--stream", "off",
         "--available-tools=", "--no-custom-instructions", "--disable-builtin-mcps",
         "--no-ask-user", "--no-color"],
        capture_output=True, text=True, timeout=TIMEOUT_SECONDS * 2,
        stdin=subprocess.DEVNULL,
        cwd=_workdir(), env=_build_env(),
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"copilot CLI exited {result.returncode}: {detail}")
    return result.stdout.strip()
