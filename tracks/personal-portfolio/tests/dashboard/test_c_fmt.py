import pytest

from portfolio.dashboard import fmt


@pytest.mark.parametrize("v,exp", [
    (12345.67, "$12,345.67"), (1, "$1.00"), (0.004321, "$0.004321"), (0.5, "$0.5000"), (-1234.0, "-$1,234.00"),
    (0, "$0.00"), (None, "—"), (float("nan"), "—"), (-0.004321, "-$0.004321"),
])
def test_usd(v, exp):
    assert fmt.usd(v) == exp


@pytest.mark.parametrize("v,exp", [
    (60000.5, "$60,000.50"), (0.00012345678, "$0.00012345678"), (0.5, "$0.50"), (0.12345678912, "$0.12345679"),
    (None, "—"),
])
def test_price(v, exp):
    assert fmt.price(v) == exp


@pytest.mark.parametrize("v,exp", [
    (1234.5, "1,234.5"), (0.12345678901, "0.12345679"), (3.0, "3"), (1.23e9, "1.23e+09"), (0.0, "0"),
    (-2.50, "-2.5"), (1250000.0, "1,250,000"), (None, "—"),
])
def test_qty(v, exp):
    assert fmt.qty(v) == exp


def test_pct_ts_age():
    assert fmt.pct(0.1234) == "12.34%" and fmt.pct(None) == "—" and fmt.pct(-0.005) == "-0.50%"
    assert fmt.ts(1796552100000) == "2026-12-06 10:15 UTC"
    assert fmt.ts(None) == "—" and fmt.date(1796552100000) == "2026-12-06"
    assert fmt.age(3.24) == "3.2 h" and fmt.age(None) == "—"


def test_compact():
    assert fmt.compact_usd(32285.5) == "$32.3k" and fmt.compact_usd(2_500_000) == "$2.5M"
    assert fmt.compact_usd(0) == "$0" and fmt.compact_usd(-1500) == "-$1.5k" and fmt.compact_usd(0.5) == "$0.50"


@pytest.mark.parametrize("v,exp", [(0.17378915, "0.17378915"), (0.289402160, "0.28940216"), (1.5, "1.5"),
                                   (1234.56789, "1,234.5679"), (0.0, "0"), (None, fmt.DASH),
                                   (0.00001234, "0.00001234")])
def test_ratio_has_no_currency_symbol(v, exp):
    assert fmt.ratio(v) == exp and "$" not in fmt.ratio(v)
