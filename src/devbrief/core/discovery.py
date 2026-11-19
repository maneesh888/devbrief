import json
from pathlib import Path

PROJECTS_DIR = Path.home() / ".claude" / "projects"


def _find_cwd(jsonl_files: list[Path]) -> str | None:
    """Scans transcript files in order until a line carries a 'cwd' field."""
    for f in jsonl_files:
        try:
            with f.open() as fh:
                for raw in fh:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        d = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    cwd = d.get("cwd")
                    if cwd:
                        return cwd
        except OSError:
            continue
    return None


def nearest_git_root(path: Path) -> Path | None:
    """Walks up from `path` looking for a `.git` entry (file or directory).
    A linked worktree (`.git` file pointing at `<main>/.git/worktrees/<name>`)
    resolves to its main repository, so sessions run in agent worktrees count
    toward the real project instead of duplicating its commits."""
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return _main_worktree(candidate) or candidate
    return None


def _main_worktree(root: Path) -> Path | None:
    git_file = root / ".git"
    if not git_file.is_file():
        return None
    try:
        first = git_file.read_text().splitlines()[0]
    except (OSError, IndexError):
        return None
    if not first.startswith("gitdir:"):
        return None
    gitdir = Path(first.split(":", 1)[1].strip())
    if not gitdir.is_absolute():
        gitdir = (root / gitdir).resolve()
    if gitdir.parent.name != "worktrees" or gitdir.parent.parent.name != ".git":
        return None  # e.g. a submodule (`.git/modules/...`), which is its own repo
    main = gitdir.parent.parent.parent
    return main if (main / ".git").is_dir() else None


def discover_projects() -> dict[str, list[Path]]:
    """Returns {repo_root_path_str: [jsonl_file, ...]} for every git repo that
    has Claude Code session history, merging sanitized-cwd folders that
    resolve to the same repo root."""
    mapping: dict[str, list[Path]] = {}
    if not PROJECTS_DIR.is_dir():
        return mapping

    for folder in PROJECTS_DIR.iterdir():
        if not folder.is_dir():
            continue
        jsonl_files = sorted(folder.glob("*.jsonl"))
        if not jsonl_files:
            continue
        cwd = _find_cwd(jsonl_files)
        if cwd is None:
            continue
        repo_root = nearest_git_root(Path(cwd))
        if repo_root is None:
            continue
        mapping.setdefault(str(repo_root), []).extend(jsonl_files)

    return mapping
