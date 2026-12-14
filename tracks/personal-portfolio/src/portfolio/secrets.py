"""Binance credential loading from env or data-root `.env` (SPEC-002 section 5.3.1).

Values are never logged or included in exception messages.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

from portfolio.types import BinanceCredentials, Paths

log = logging.getLogger("portfolio.secrets")

KEY_VAR = "BINANCE_API_KEY"
SECRET_VAR = "BINANCE_API_SECRET"


def parse_env_file(text: str) -> dict[str, str]:
    """`.env` syntax: KEY=VALUE, optional `export `, optional matching quotes, `#` comments."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") or line.startswith("export\t"):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:  # inline comment on an unquoted value
            value = value.split(" #", 1)[0].rstrip()
        if name:
            out[name] = value
    return out


def load_binance_credentials(paths: Paths, env: Mapping[str, str] | None = None
                             ) -> BinanceCredentials | None:
    """env (both vars) > env_file (both vars) > None. Warns, never fails."""
    if env is None:
        env = os.environ
    k, s = env.get(KEY_VAR, ""), env.get(SECRET_VAR, "")
    if k and s:
        return BinanceCredentials(api_key=k, api_secret=s)
    if bool(k) != bool(s):
        log.warning("only one of %s / %s is set in the environment; ignoring it", KEY_VAR, SECRET_VAR)

    env_file: Path = paths.env_file
    try:
        text = env_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        log.warning("cannot read %s: %s", env_file.name, e.strerror or type(e).__name__)
        return None
    try:
        if env_file.stat().st_mode & 0o077:
            log.warning("%s is accessible by group/others; run: chmod 600 %s", env_file.name, env_file)
    except OSError:
        pass
    values = parse_env_file(text)
    fk, fs = values.get(KEY_VAR, ""), values.get(SECRET_VAR, "")
    if fk and fs:
        return BinanceCredentials(api_key=fk, api_secret=fs)
    if bool(fk) != bool(fs):
        log.warning("only one of %s / %s is present in %s; ignoring it", KEY_VAR, SECRET_VAR,
                    env_file.name)
    return None


def load_etherscan_key(paths: Paths, var_name: str = "ETHERSCAN_API_KEY",
                       env: Mapping[str, str] | None = None) -> str | None:
    """SPEC-003 WP-E: env var `var_name` > data-root .env > None. The value is never logged.

    Also used for any other named provider key (for example the optional Solana RPC key)."""
    if env is None:
        env = os.environ
    v = env.get(var_name, "").strip()
    if v:
        return v
    try:
        text = paths.env_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        log.warning("cannot read %s: %s", paths.env_file.name, e.strerror or type(e).__name__)
        return None
    return parse_env_file(text).get(var_name, "").strip() or None
