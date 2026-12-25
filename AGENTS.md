# devbrief – instructions for AI assistants

Generates daily timesheet briefs per (project, day) by correlating git commits
with AI-assistant session transcripts (Claude Code, Codex, Copilot, OpenCode). See
`README.md` for full behavior.

## Layout

- `src/devbrief/cli.py`: CLI entry point (`generate`, `log`, `projects`, `sources`, `prompt`, `clear`).
- `src/devbrief/core/`: pipeline, discovery, git log, transcripts, `sources/`, summarizer (provider fallback), checkpoint, log writer.
- `tests/`: pytest suite; provider CLIs are mocked.
- `DevBriefMenuBar/`: native SwiftUI macOS menu-bar app that shells out to the CLI.
- `launchd/`: plist for the daily scheduled run.

## Commands

```bash
.venv/bin/pytest -m "not integration"   # run before every commit
.venv/bin/pytest -m integration         # reads real ~/.claude state; opt-in only
```

Build the app: `xcodebuild -project DevBriefMenuBar/DevBriefMenuBar.xcodeproj -scheme DevBriefMenuBar -configuration Release build`

## Rules

- Python core has **no third-party runtime dependencies** (stdlib only, Python >= 3.12). Keep it that way.
- No API keys: summarization shells out to signed-in CLIs (Codex, then Copilot, then Claude). Do not add SDK/API-key usage.
- The Python core stays UI-agnostic so other platforms can wrap their own UI. Keep logic in the CLI, not in the Swift app.
- Do not pass `--bare` to `claude` (it loses the stored login; see README).
- Never touch real user data (`~/.devbrief`, `~/.claude`) in tests. Use fixtures/tmp paths.
- Add or update tests for behavior changes.
- Match the surrounding code style; comment only non-obvious behavior.
- Keep README in sync when behavior changes.

## Versioning and releases

- Patch (`0.1.x`) for fixes and small tweaks; minor (`0.x.0`) only for a real new feature; major only for `1.0` or breaking changes. Do not inflate version numbers.
- Keep `pyproject.toml` `version` and the Xcode `MARKETING_VERSION` (all configs) identical.
- Do not tag, push or publish a release unless the user asks. A release is: bump version, commit, tag `vX.Y.Z`, build Release app, ad-hoc sign (`codesign --force --deep -s -`), `ditto -c -k --keepParent` into `DevBriefMenuBar.zip`, `gh release create` with notes.
- Commit small, focused changes. Do not push without being asked.
- Any file-owner/author name written in Xcode files must be "Maneesh", never an AI name.
