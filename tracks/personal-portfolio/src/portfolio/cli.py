"""Command line interface (SPEC-002 section 5.16).

Modules owned by other work packages are imported lazily inside the command functions, so
`demo` and the CLI tests work with only WP-C files plus types.py. Only this module reads the
clock (via portfolio.timeutil.now_ms) and passes it down.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Sequence

from portfolio.types import (
    CollectAbort, ConfigError, NoDataError, PortfolioError, UnsafeDataRootError,
)

EXIT_OK, EXIT_ERRORS, EXIT_CONFIG, EXIT_UNSAFE, EXIT_NODATA, EXIT_ABORT = 0, 1, 2, 3, 4, 5


def _write_private(path: Path, text: str) -> None:
    """Write UTF-8 text with mode 0600 (temp file + atomic replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _json_default(o: Any) -> Any:
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(f"not serializable: {type(o).__name__}")


def _prepare(args: argparse.Namespace) -> tuple[Any, Any]:
    """resolve_paths -> assert_safe_data_root -> load_config (spec step order)."""
    from portfolio.config import load_config
    from portfolio.paths import assert_safe_data_root, resolve_paths

    data_root = Path(args.data_root) if args.data_root else None
    paths = resolve_paths(data_root=data_root)
    assert_safe_data_root(paths)
    return paths, load_config(paths)


def _scope(args: argparse.Namespace) -> tuple[bool, bool]:
    exchange = bool(getattr(args, "exchange", False))
    onchain = bool(getattr(args, "onchain", False))
    if not exchange and not onchain:
        return True, True
    return exchange, onchain


def _do_collect(args: argparse.Namespace, paths: Any, cfg: Any) -> int:
    from portfolio.collect import run_collect
    from portfolio.logutil import setup_logging
    from portfolio.raw_store import RawStore
    from portfolio.secrets import load_binance_credentials, load_etherscan_key
    from portfolio.timeutil import new_run_id, now_ms

    exchange, onchain = _scope(args)
    creds = load_binance_credentials(paths) if exchange else None
    store = RawStore(paths.raw)
    now = now_ms()
    run_id = new_run_id(now, store.run_ids())
    redact = [creds.api_key, creds.api_secret] if creds is not None else []
    evm_key = load_etherscan_key(paths, cfg.evm.key_env) if (onchain and cfg.evm.enabled) else None
    if evm_key:
        redact.append(evm_key)
    sol_key = (load_etherscan_key(paths, cfg.solana.api_key_env)
               if (onchain and cfg.solana.enabled and cfg.solana.api_key_env) else None)
    if sol_key:
        redact.append(sol_key)
    setup_logging(paths, run_id, redact, verbose=args.verbose)
    summary = run_collect(cfg, store, run_id, creds, exchange=exchange, onchain=onchain, now_ms=now,
                          evm_key=evm_key, solana_api_key=sol_key)
    _write_private(paths.logs / f"run-{run_id}.json",
                   json.dumps(dataclasses.asdict(summary), default=_json_default, indent=2, sort_keys=True) + "\n")
    print(f"collect: run {summary.run_id}: {summary.records_written} records")
    print("  status: " + ", ".join(f"{k}={v}" for k, v in sorted(summary.by_status.items())))
    print("  http: " + ", ".join(f"{k}={v}" for k, v in sorted(summary.http_stats.items())))
    if summary.aborted_sources:
        print("  aborted: " + ", ".join(summary.aborted_sources))
    for msg in summary.errors:
        print(f"  error: {msg}")
    return EXIT_ERRORS if summary.by_status.get("error", 0) > 0 else EXIT_OK


def _do_build(args: argparse.Namespace, paths: Any, cfg: Any) -> int:
    from portfolio.build import run_build
    from portfolio.timeutil import now_ms

    summary = run_build(cfg, paths, rebuild_snapshots=bool(getattr(args, "rebuild_snapshots", False)))
    log = paths.logs / f"build-{summary.latest_run_id or 'none'}.json"
    history: list[Any] = []
    if log.exists():
        try:
            loaded = json.loads(log.read_text(encoding="utf-8"))
            history = loaded if isinstance(loaded, list) else []
        except (OSError, ValueError):
            history = []
    history.append({"written_ms": now_ms(), **dataclasses.asdict(summary)})
    _write_private(log, json.dumps(history, default=_json_default, indent=2, sort_keys=True) + "\n")
    print(f"build: latest run {summary.latest_run_id}")
    print(f"  snapshots written: {', '.join(summary.snapshots_written) or 'none'}"
          f" (latest complete: {summary.latest_snapshot_complete})")
    print(f"  ledger rows: {summary.ledger_rows}, balance rows: {summary.balance_rows}, "
          f"normalize issues: {summary.normalize_issues}, coverage errors: {summary.coverage_errors}")
    return EXIT_ERRORS if summary.coverage_errors > 0 else EXIT_OK


def _do_dashboard(args: argparse.Namespace, paths: Any, cfg: Any) -> int:
    from portfolio.dashboard.render import render_dashboard
    from portfolio.model import build_dashboard_model
    from portfolio.timeutil import now_ms

    try:
        model = build_dashboard_model(cfg, paths, now_ms=now_ms())
    except NoDataError as exc:
        print(f"error: {exc} (run `build` first)", file=sys.stderr)
        if args.verbose:
            traceback.print_exc()
        return EXIT_NODATA
    out = Path(args.out) if getattr(args, "out", None) else paths.reports / cfg.general.dashboard_filename
    trades = _trades_view(paths, cfg)
    _write_private(out, render_dashboard(model, trades))
    print(f"dashboard: {out}")
    return EXIT_OK


def _trades_view(paths: Any, cfg: Any) -> Any:
    """Trades and Transactions view (SPEC-003 WP-G). None -> the section shows its empty state.

    Also writes the full derived tables (CSV and Parquet) under the reports directory. A failure
    here never blocks the rest of the dashboard.
    """
    if not (getattr(paths, "normalized", None) and hasattr(paths, "reports")):
        return None
    try:
        from portfolio import trades

        view, derived = trades.build_for_paths(cfg, paths)
        if derived is not None:
            trades.write_exports(derived, paths.reports)
        return view
    except Exception as exc:  # noqa: BLE001 - optional section; report and keep the dashboard
        print(f"warning: trades and transactions section skipped: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def _do_import(args: argparse.Namespace, paths: Any, cfg: Any) -> int:
    """Parse each CSV into a raw record (raw/<run>/csv_import/NNNNNN.json). Run `build` afterwards to normalize."""
    from portfolio.imports.bscscan import import_txlist
    from portfolio.raw_store import RawStore
    from portfolio.timeutil import new_run_id, now_ms

    files = [Path(f) for f in args.files] or sorted((paths.root / "imports").rglob("*.csv"))
    if not files:
        print(f"import: no CSV files given and none under {paths.root / 'imports'}", file=sys.stderr)
        return EXIT_NODATA
    store = RawStore(paths.raw)
    now = now_ms()
    # An import must not become the "latest run": snapshots and the dashboard are built from the latest collection run, and
    # an import-only run has no balances. So the files are attached to the newest existing run (a new run only if none).
    existing = store.run_ids()
    run_id = existing[-1] if existing else new_run_id(now, existing)
    seq0 = sum(1 for _ in store.iter_records(run_id=run_id, source="csv_import"))
    for i, f in enumerate(files):
        seq = seq0 + i
        res = import_txlist(cfg, f, run_id=run_id, seq=seq, now_ms=now, network=args.network)
        store.write(res.record)
        print(f"import: {f.name}: {res.rows} rows for wallet {res.wallet_label!r}: {res.sent} sent, "
              f"{res.received} received, {res.failed} failed")
    print(f"import: attached to run {run_id}; now run: python -m portfolio build")
    return EXIT_OK


def _do_demo(args: argparse.Namespace) -> int:
    from portfolio.dashboard.render import render_dashboard
    from portfolio.dashboard.sample import sample_model, sample_trades_view

    out = Path(args.out)
    _write_private(out, render_dashboard(sample_model("full"), sample_trades_view()))
    print(f"demo: {out}")
    return EXIT_OK


def _common(*, top: bool) -> argparse.ArgumentParser:
    """Global options. Accepted before and after the subcommand; a value given after the
    subcommand must not be overwritten by the top-level defaults, so subcommand copies use SUPPRESS."""
    c = argparse.ArgumentParser(add_help=False)
    c.add_argument("--data-root", metavar="PATH", default=None if top else argparse.SUPPRESS,
                   help="data root (overrides PORTFOLIO_DATA_ROOT)")
    c.add_argument("-v", "--verbose", action="store_true", default=False if top else argparse.SUPPRESS,
                   help="debug logging and tracebacks")
    return c


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="portfolio", description="Personal portfolio dashboard (SPEC-002).",
                                parents=[_common(top=True)])
    sub = p.add_subparsers(dest="command", required=True)

    def scope(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--exchange", action="store_true", help="Binance only (default: both)")
        sp.add_argument("--onchain", action="store_true", help="on-chain only (default: both)")

    scope(sub.add_parser("collect", parents=[_common(top=False)], help="fetch raw data"))
    b = sub.add_parser("build", parents=[_common(top=False)], help="normalize raw data and build snapshots")
    b.add_argument("--rebuild-snapshots", action="store_true")
    d = sub.add_parser("dashboard", parents=[_common(top=False)], help="render the HTML dashboard")
    d.add_argument("--out", metavar="PATH", default=None)
    r = sub.add_parser("run", parents=[_common(top=False)], help="collect, build, dashboard")
    scope(r)
    r.add_argument("--out", metavar="PATH", default=None)
    imp = sub.add_parser("import", parents=[_common(top=False)],
                         help="import BscScan Transactions CSV exports (BNB Chain history), then run build")
    imp.add_argument("files", nargs="*", metavar="FILE", help="default: every *.csv under <data root>/imports")
    imp.add_argument("--network", default="bsc", help="network name written to the ledger (default bsc)")
    demo = sub.add_parser("demo", parents=[_common(top=False)], help="render sample data; needs no data root or config")
    demo.add_argument("--out", metavar="PATH", required=True)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    if os.name == "posix":
        os.umask(0o077)
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse: --help (0) or usage error (2)
        return exc.code if isinstance(exc.code, int) else EXIT_CONFIG
    try:
        if args.command == "demo":
            return _do_demo(args)
        paths, cfg = _prepare(args)
        if args.command == "collect":
            return _do_collect(args, paths, cfg)
        if args.command == "build":
            return _do_build(args, paths, cfg)
        if args.command == "import":
            return _do_import(args, paths, cfg)
        if args.command == "dashboard":
            return _do_dashboard(args, paths, cfg)
        # run: dashboard is still rendered after collect errors, but not after CollectAbort
        # (an abort skips build and dashboard as well: the run produced no usable new data).
        codes = [_do_collect(args, paths, cfg)]
        codes.append(_do_build(args, paths, cfg))
        codes.append(_do_dashboard(args, paths, cfg))
        return max(codes)
    except ConfigError as exc:
        return _fail(exc, EXIT_CONFIG, args.verbose)
    except UnsafeDataRootError as exc:
        return _fail(exc, EXIT_UNSAFE, args.verbose)
    except NoDataError as exc:
        return _fail(exc, EXIT_NODATA, args.verbose)
    except CollectAbort as exc:
        return _fail(exc, EXIT_ABORT, args.verbose)
    except PortfolioError as exc:
        return _fail(exc, EXIT_ERRORS, args.verbose)


def _fail(exc: Exception, code: int, verbose: bool) -> int:
    print(f"error: {exc}", file=sys.stderr)
    if verbose:
        traceback.print_exc()
    return code
