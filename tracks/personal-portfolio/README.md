# Personal Portfolio Dashboard

Offline, single-file HTML view of current holdings across Binance wallets and public EVM
addresses, plus recent exchange income/costs and flows, with run snapshots that accumulate into
NAV history and TWR over time. Unknowns are labeled (`UNPRICED`, `UNDECODED`, ...), never guessed.

The normative design, contract (types, signatures, formulas) and run instructions are in
[SPEC-002](../../architecture/specs/SPEC-002-Portfolio-Dashboard.md):

- Running it on your machine: SPEC-002 section 9
- Configuration reference: SPEC-002 section 5.7 (copy `config.example.toml` to
  `$PORTFOLIO_DATA_ROOT/config.toml`; default data root `~/portfolio-data`, must be outside any git
  working tree)
- Security checklist: SPEC-002 section 8

Quick start (unit tests need no network and no keys):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
python -m portfolio demo --out /tmp/portfolio-demo.html   # SAMPLE DATA preview
```

Never put API keys in `config.toml`; use environment variables or `$PORTFOLIO_DATA_ROOT/.env`
(mode 600), with a read-only, IP-restricted Binance key.
