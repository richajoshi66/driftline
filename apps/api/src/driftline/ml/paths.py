"""Where the data and the reports live in a checkout of this repository.

These are defaults for the command-line tools that train and audit. Every tool
takes its paths as arguments too. The running service reads only the released
models and, once at start-up, the committed reports the Model page draws; a
container image points both settings at where it copied them.
"""

from pathlib import Path


def repo_root() -> Path:
    """The checkout's root: the first parent that holds ``apps/api/pyproject.toml``."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "apps" / "api" / "pyproject.toml").exists():
            return parent
    raise FileNotFoundError("not inside a Driftline checkout")


def raw_dir() -> Path:
    return repo_root() / "data" / "raw" / "olist"


def reports_dir() -> Path:
    return repo_root() / "ml" / "reports"


def models_dir() -> Path:
    """Released model artefacts and their manifest."""
    return repo_root() / "ml" / "models"
