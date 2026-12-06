"""Data-root resolution and safety checks (SPEC-002 section 5.3.1, AC12)."""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from portfolio.types import Paths, UnsafeDataRootError

ENV_VAR = "PORTFOLIO_DATA_ROOT"
DEFAULT_ROOT = "~/portfolio-data"


def resolve_paths(env: Mapping[str, str] | None = None, *, data_root: Path | None = None,
                  create: bool = True) -> Paths:
    """data_root arg > env[PORTFOLIO_DATA_ROOT] > ~/portfolio-data.

    create=True makes the root and its subdirectories with mode 0o700.
    """
    if env is None:
        env = os.environ
    if data_root is not None:
        raw = Path(data_root)
    elif env.get(ENV_VAR):
        raw = Path(env[ENV_VAR])
    else:
        raw = Path(DEFAULT_ROOT)
    root = raw.expanduser().resolve()
    paths = Paths(
        root=root,
        config_file=root / "config.toml",
        env_file=root / ".env",
        raw=root / "raw",
        normalized=root / "normalized",
        snapshots=root / "snapshots",
        reports=root / "reports",
        logs=root / "logs",
    )
    if create:
        for d in (root, paths.raw, paths.normalized, paths.snapshots, paths.reports, paths.logs):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return paths


def assert_safe_data_root(paths: Paths) -> None:
    """Raise UnsafeDataRootError if the root or any ancestor contains `.git` (dir or file),
    or the root is not a directory."""
    root = paths.root
    if not root.is_dir():
        raise UnsafeDataRootError(f"data root is not a directory: {root.name!r}")
    for candidate in (root, *root.parents):
        if os.path.lexists(candidate / ".git"):
            raise UnsafeDataRootError(
                "data root is inside a git working tree "
                f"({candidate}); choose a directory outside any repository"
            )
