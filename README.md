# devbrief

Generates short, pasteable daily timesheet briefs by correlating git commit
history with AI-assistant session transcripts (Claude Code, Codex, Copilot, OpenCode),
one brief per (project, day). Days with no real work are skipped.

<img src="docs/menubar.png" alt="devbrief menu-bar app" width="320">


## How it works

- **Project discovery**: every session transcript from an enabled source
  (Claude Code under `~/.claude/projects/*/*.jsonl`, Codex, and Copilot —
  both VS Code Copilot Chat and Copilot CLI under `~/.copilot/session-state`,
  and OpenCode from its SQLite database at `~/.local/share/opencode/opencode.db`,
  read-only; sub-agent sessions are ignored) carries a working directory. Any directory whose nearest ancestor contains a
  `.git` entry is treated as a tracked project — no manual config list. Linked
  git worktrees (e.g. agent worktrees) count toward their main repository.
  Sources can be switched on or off individually (see `devbrief sources` below).
- **No API key.** Summarization shells out to an AI CLI you're already
  signed in to: **Codex** first, then **GitHub Copilot CLI**, then **Claude
  Code** (`claude -p`, Haiku). If a provider is missing, unavailable, out of
  quota, has a subscription or billing error, times out, or returns nothing,
  the next one is tried. Set `DEVBRIEF_PROVIDERS` (e.g. `copilot,codex`) to
  change the order; providers left out are not used. For Claude, make sure
  `ANTHROPIC_API_KEY` isn't set in the process environment (it would take
  precedence over the stored login).
  Each provider receives the same prompt and work evidence. A successful
  `NO_WORK` response skips the day without trying another provider.
- **Per (project, day)**: pulls that day's git commits (`git log --all
  --no-merges --since/--until`, filtered to the repo's own `git config
  user.email`) and that day's user-authored transcript text (system-generated
  markers like `[Request interrupted by user for tool use]` are filtered out),
  then makes one summarization call (with the fallback above). Evidence is
  time-stamped; commit bodies are included because they often explain a
  revert or changed requirement, and on busy days messages are sampled evenly
  across the day (up to 80) so evening work isn't cut off.
- **Brief style**: roughly 8–12 timesheet lines in morning-to-evening order,
  each naming the specific feature and, when the evidence shows it, why the
  change happened (reverted, requirement updated, defect found in testing).
  Merges, commits, pushes, branches and PRs are left out. The prompt can be
  overridden at runtime (see below).
- **Output**: written to `~/.devbrief/devbrief.log`, newest brief first.
  State/idempotency tracked in `~/.devbrief/checkpoint.json`.
- **Automatic trigger**: a `launchd` job (see `launchd/`) runs `devbrief
  generate` daily. Without `--date`, it catches up on the last 7 days:
  days that failed (e.g. every provider was unavailable) or were missed
  while the Mac was asleep are retried, and a "no activity" result recorded
  on the same day is re-checked later so evening work isn't lost.

### A `claude` CLI gotcha discovered while building this

`claude --bare -p ...` loses the stored login entirely ("Not logged in ·
Please run /login") in this CLI version, despite docs suggesting `--bare`
only skips project config. `summarizer.py` therefore does **not** pass
`--bare`, and instead runs with `cwd` set to your home directory, which keeps
auth working while still avoiding picking up any particular project's
CLAUDE.md/MCP config.

## Setup

```bash
git clone https://github.com/maneesh888/devbrief.git
cd devbrief
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# put the CLI where the menu-bar app and launchd can find it
mkdir -p ~/.local/bin
ln -sf "$PWD/.venv/bin/devbrief" ~/.local/bin/devbrief
```

`claude` is located via `$DEVBRIEF_CLAUDE_BIN`, then `PATH`, then falling
back to `~/.local/bin/claude`. `launchd` jobs don't inherit your shell's
`PATH`, so if your `claude` binary lives somewhere else, set
`DEVBRIEF_CLAUDE_BIN` in the plist's `EnvironmentVariables`.

Install and sign in to `codex` and/or the standalone `copilot`
CLI. Set `DEVBRIEF_CODEX_BIN` or `DEVBRIEF_COPILOT_BIN` if needed. Both are
located through `PATH`, `~/.local/bin`, `/opt/homebrew/bin`, and `/usr/local/bin`;
Codex also checks the bundled CLI in the Codex and ChatGPT macOS apps.
Copilot runs with tools disabled because all evidence is supplied in the prompt.
The **Sources** switches control transcript collection independently of which
CLI generates the brief. If every available provider fails, the error records
each failure and the project/day remains retryable on the next run. Fallback
failures are also written to stderr (the scheduled job's `launchd.err.log`).
Within one run, a provider that fails is moved to the back of the queue, so
later projects go straight to a working CLI. Before a date-less `generate`
(the scheduled job), devbrief waits up to 3 minutes for the network, since
launchd often fires a missed job right after wake, before Wi-Fi is back.

### Install the scheduled job (manual, one-time)

```bash
sed "s|__HOME__|$HOME|g" launchd/com.maneesh.devbrief.daily.plist \
  > ~/Library/LaunchAgents/com.maneesh.devbrief.daily.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.maneesh.devbrief.daily.plist
# to test immediately instead of waiting for 19:00:
launchctl kickstart gui/$(id -u)/com.maneesh.devbrief.daily
```

Edit the `Hour`/`Minute` in the plist before installing it if 19:00 local isn't
the right time.

## Menu-bar app (macOS)

`DevBriefMenuBar/` is a native SwiftUI menu-bar app that drives the CLI:

- **From / To** date range and a **Generate** button.
- **Preview only**: runs the range as a dry run and opens the result in a
  temporary `.log` file that deletes itself afterwards; nothing is saved to
  the log or checkpoint.
- **Daily automatic run** toggle for the `launchd` job.
- **Launch at login** toggle.
- **Sources** menu to turn Claude Code, Codex, Copilot and OpenCode tracking on or off.
- **Recent entries**: a fixed-height, scrollable list grouped by day.
- **Open Log File**, **Edit Prompt…** (in-app editor for the summary prompt),
  **Clear All Data**, and **Quit**.

Download `DevBriefMenuBar.zip` from the latest GitHub release, unzip, and move
it to `/Applications`. The release is ad-hoc signed, so on first launch
right-click the app and choose **Open** (or run `xattr -dr com.apple.quarantine
/Applications/DevBriefMenuBar.app`). The app expects the CLI at
`~/.local/bin/devbrief` (see Setup) or at `$DEVBRIEF_BIN`.

Only one instance runs at a time: a second copy (e.g. one opened from the
unzipped download while another is in `/Applications`) quits immediately.

The AI provider CLIs are run from an empty folder, `~/.devbrief/workdir`,
rather than your home folder, so they don't wander into protected folders
(Music, OneDrive...) and trigger permission prompts.

Because the build is ad-hoc signed, macOS may ask for folder access (Documents,
Desktop, Downloads) again after an update or when the app is run from a
different location. Always run it from `/Applications`, or grant the app
**Full Disk Access** once in System Settings → Privacy & Security.

To build it yourself: open `DevBriefMenuBar/DevBriefMenuBar.xcodeproj` in
Xcode and run the `DevBriefMenuBar` scheme.

## Manual use

```bash
.venv/bin/devbrief generate                       # last 7 days not yet done, all tracked projects
.venv/bin/devbrief generate --date 2026-10-15 --project my-app
.venv/bin/devbrief generate --preview              # dry run: print, don't save
.venv/bin/devbrief log                             # view recent entries
.venv/bin/devbrief log --project my-app --since 2026-10-01
.venv/bin/devbrief projects                        # list tracked projects
.venv/bin/devbrief sources list                    # which AI tools are read
.venv/bin/devbrief sources set codex off           # claude_code | codex | copilot | opencode
.venv/bin/devbrief prompt                          # print the built-in summary prompt
.venv/bin/devbrief clear                           # wipe log + checkpoint (asks to confirm)
```

## Tests

```bash
.venv/bin/pytest -m "not integration"  # isolated unit + pipeline tests (provider CLIs are mocked)
.venv/bin/pytest -m integration   # also reads REAL ~/.claude/projects state
```

## Versioning

- Patch (`0.1.x`): fixes and small tweaks.
- Minor (`0.x.0`): a real new feature.
- Major: reserved for a stable `1.0` or breaking changes.

Keep `pyproject.toml` and the Xcode `MARKETING_VERSION` in sync.

### Custom summary prompt

`devbrief prompt` prints the built-in prompt. To override it, save your own
text to `~/.devbrief/prompt_override.txt` (or use **Edit Prompt…** in the
menu-bar app); it is picked up on the next run.

Retention: every `generate` run also auto-prunes log entries older than 180
days as a safety net.
