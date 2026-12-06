import re

from portfolio.dashboard import svg

EVIL = "<b onmouseover=x>&"


def _ok(s):
    assert s.startswith("<svg") and s.endswith("</svg>")
    assert "xmlns" not in s and "http" not in s and 'role="img"' in s and "aria-label=" in s and "<title>" in s
    assert not re.search(r"\bnan\b|\binf\b", s)


def test_donut_ignores_non_positive():
    s = svg.donut([("A", 60.0), ("B", 0.0), ("C", -5.0), ("D", 40.0)], title="t")
    _ok(s)
    assert s.count("<path") == 2 and 'class="c0 sep"' in s and 'class="c3 sep"' in s
    assert "c1 sep" not in s and "c2 sep" not in s


def test_donut_single_and_empty():
    one = svg.donut([("Only", 10.0)], title="t")
    assert one.count("<path") == 1 and "evenodd" in one
    for bad in ([], [("x", 0.0), ("y", -1.0)]):
        s = svg.donut(bad, title="t")
        _ok(s)
        assert "No data" in s and "<path" not in s


def test_hbar_negatives():
    s = svg.hbar([("up", 100.0), ("down", -50.0), ("zero", 0.0)], title="t", width=400)
    _ok(s)
    assert 'class="neg"' in s and 'class="zero"' in s
    xs = {m.group(1): float(m.group(2)) for m in re.finditer(r'<rect class="(c0|neg)" x="([\d.]+)"', s)}
    assert xs["neg"] < xs["c0"]
    assert svg.hbar([], title="t").count("No data") == 1


def test_hbar_all_positive_no_zero_line_and_custom_fmt():
    s = svg.hbar([("a", 5.0)], title="t", fmt=lambda v: f"<{v:g}>")
    assert 'class="zero"' not in s and "&lt;5&gt;" in s


def test_line_single_point_no_data():
    s = svg.line([("nav", [(1_000, 5.0, True)])], title="t")
    _ok(s)
    assert "No data" in s and "<path" not in s
    assert "No data" in svg.line([], title="t")


def test_line_hollow_partial_and_scale():
    pts = [(86_400_000 * d, 100.0 + d * 10, d != 2) for d in range(4)]
    s = svg.line([("binance", pts)], title="t")
    _ok(s)
    assert s.count("<circle") == 4 and s.count('class="hollow l0"') == 1 and "(partial snapshot)" in s
    assert s.count("<path") == 1
    xs = [float(x) for x in re.findall(r'<circle[^>]* cx="([\d.]+)"', s)]
    assert xs == sorted(xs) and xs[0] >= 62 and xs[-1] <= 720 - 14


def test_line_flat_series_ok():
    _ok(svg.line([("a", [(0, 5.0, True), (10, 5.0, True)])], title="t"))


def test_stacked_bars_up_and_down():
    s = svg.stacked_bars(["2026-09", "2026-10"], [("gain", [10.0, 20.0]), ("cost", [-4.0, -6.0])], title="t")
    _ok(s)
    assert s.count("<rect") >= 4 + 2  # 4 segments + 2 legend swatches
    assert 'class="zero"' in s and "2026-09" in s


def test_stacked_bars_empty_and_zero():
    assert "No data" in svg.stacked_bars([], [], title="t")
    assert "No data" in svg.stacked_bars(["2026-09"], [("a", [0.0])], title="t")


def test_labels_escaped_everywhere():
    outs = [
        svg.donut([(EVIL, 1.0)], title=EVIL),
        svg.hbar([(EVIL, 1.0)], title=EVIL),
        svg.line([(EVIL, [(0, 1.0, True), (9, 2.0, True)])], title=EVIL),
        svg.stacked_bars([EVIL], [(EVIL, [1.0])], title=EVIL),
    ]
    for s in outs:
        assert "<b " not in s and "&lt;b onmouseover=x&gt;&amp;" in s
