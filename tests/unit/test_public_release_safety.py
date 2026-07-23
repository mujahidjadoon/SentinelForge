"""Public release safety regression checks."""

from __future__ import annotations

from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
TEXT_SUFFIXES = {".json", ".lock", ".md", ".py", ".toml", ".txt", ".yaml", ".yml"}
TEXT_FILENAMES = {".gitignore"}
PUBLIC_SCAN_ROOTS = ("src", "tests", "configs", "datasets")
SKIPPED_DIRS = {
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "data",
    "dist",
    "htmlcov",
    "logs",
    "reports",
    "sandbox",
}


def test_public_source_does_not_include_personal_absolute_path() -> None:
    personal_path_prefix = "/Users/" + "mujahid"
    matches: list[str] = []
    for path in _public_text_files():
        text = path.read_text(encoding="utf-8")
        if personal_path_prefix in text:
            matches.append(str(path.relative_to(REPOSITORY_ROOT)))

    assert matches == []


def test_readme_uses_repository_cased_install_path() -> None:
    readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")

    assert "git clone <repository-url>" in readme
    assert "cd SentinelForge" in readme
    assert "cd sentinelforge" not in readme


def test_gitignore_covers_private_and_runtime_artifacts() -> None:
    ignored = {
        line.strip()
        for line in (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    required = {
        ".env",
        ".venv/",
        ".idea/",
        ".DS_Store",
        "__pycache__/",
        ".pytest_cache/",
        ".mypy_cache/",
        ".ruff_cache/",
        "*.pyc",
        "*.db",
        "*.sqlite",
        "*.sqlite3",
        "*.db-wal",
        "*.db-shm",
        "*.db-journal",
        "data/*",
        "logs/*",
        "reports/*",
        "sandbox/*",
        "src/*.egg-info/",
        "src/**/*.egg-info/",
        "dist/",
        "build/",
        "coverage.xml",
        ".coverage",
        "htmlcov/",
    }

    assert required <= ignored


def _public_text_files() -> list[Path]:
    files = [
        REPOSITORY_ROOT / "README.md",
        REPOSITORY_ROOT / ".gitignore",
        REPOSITORY_ROOT / "pyproject.toml",
        REPOSITORY_ROOT / "requirements-dev.lock",
    ]
    for root_name in PUBLIC_SCAN_ROOTS:
        root = REPOSITORY_ROOT / root_name
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or any(part in SKIPPED_DIRS for part in path.parts):
                continue
            if any(part.endswith(".egg-info") for part in path.parts):
                continue
            if path.suffix in TEXT_SUFFIXES or path.name in TEXT_FILENAMES:
                files.append(path)
    return files
