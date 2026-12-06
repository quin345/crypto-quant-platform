"""Inline stylesheet (SPEC-002 section 5.15.1). Light by default, dark via prefers-color-scheme.

All colors are CSS custom properties on :root, redefined in the dark media query. The page
has no external references of any kind (no imports, no remote fonts, no images).
"""
from __future__ import annotations

CSS = """
:root{
  color-scheme:light dark;
  --bg:#eceff3;--surface:#ffffff;--ink:#10151b;--ink2:#3f4955;--muted:#586371;
  --line:#cfd5dc;--line2:#e3e7ec;--head:#f3f5f8;
  --accent:#0a6a6a;--accent-bg:#dff0ef;
  --good:#16733f;--good-bg:#e0f2e7;
  --warn:#8a5600;--warn-bg:#fcefcc;
  --crit:#b3261e;--crit-bg:#fbe6e4;
  --info:#3f4955;--info-bg:#e6eaf0;
  --c0:#0a6a6a;--c1:#3d5a98;--c2:#b7791f;--c3:#8e4b8a;--c4:#5b8a3c;
  --c5:#c05a3a;--c6:#4a7f9e;--c7:#7a6a3a;--c8:#9a3b5a;--c9:#6b7280;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#0d1116;--surface:#151b22;--ink:#e8ecf1;--ink2:#b9c2cd;--muted:#99a4b1;
    --line:#2b343e;--line2:#212931;--head:#1a212a;
    --accent:#4cc2bb;--accent-bg:#12302f;
    --good:#52c98a;--good-bg:#12301f;
    --warn:#e8bb4f;--warn-bg:#352a0e;
    --crit:#ff8179;--crit-bg:#3d1a18;
    --info:#b9c2cd;--info-bg:#232b35;
    --c0:#4cc2bb;--c1:#7d9be0;--c2:#e0a840;--c3:#c68bc2;--c4:#8cc16a;
    --c5:#e8896a;--c6:#7fb7d6;--c7:#c4b06a;--c8:#e07a9a;--c9:#9aa3b0;
  }
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans);overflow-wrap:anywhere}
a{color:var(--accent)}
.wrap{max-width:1200px;margin:0 auto;padding:0 16px}
.sample-banner{background:var(--warn-bg);color:var(--warn);border-bottom:2px solid var(--warn);
  padding:10px 16px;text-align:center;font-weight:700;letter-spacing:.02em}
.top{background:var(--surface);border-bottom:1px solid var(--line);padding:16px 0 0}
.top h1{margin:0;font-size:22px;letter-spacing:-.01em}
.top .sub{margin:2px 0 12px;color:var(--muted);font-size:13px}
nav.sections{display:flex;flex-wrap:wrap;gap:4px 14px;padding:8px 0 10px;border-top:1px solid var(--line2);font-size:13px}
nav.sections a{text-decoration:none;color:var(--ink2);white-space:nowrap;padding:2px 0;border-bottom:2px solid transparent}
nav.sections a:hover,nav.sections a:focus{color:var(--accent);border-bottom-color:var(--accent)}
nav.sections .no{color:var(--muted);font-family:var(--mono);margin-right:4px}
main{padding:8px 0 40px}
section{margin-top:28px;padding-top:14px;border-top:2px solid var(--ink)}
section h2{margin:0 0 12px;font-size:18px;display:flex;align-items:baseline;gap:10px}
section h2 .sn{font:600 13px var(--mono);color:var(--accent)}
h3{margin:20px 0 8px;font-size:14px;color:var(--ink2);text-transform:uppercase;letter-spacing:.05em}
p{margin:6px 0}
.muted{color:var(--muted)}
.small{font-size:13px}
.empty{color:var(--muted);font-style:italic;margin:6px 0}
.note{border-left:3px solid var(--accent);padding:4px 0 4px 10px;margin:10px 0;color:var(--ink2);font-size:13px}
.note.warn{border-left-color:var(--warn)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:12px;margin:8px 0 16px}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:12px 14px;min-width:0}
.tile .k{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.tile .v{font:600 20px/1.3 var(--mono);font-variant-numeric:tabular-nums;margin:2px 0}
.tile .s{font-size:12px;color:var(--muted)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:8px 28px}
.grid2>div{min-width:0}
.tw{overflow-x:auto;max-width:100%;margin:6px 0 12px;border:1px solid var(--line);border-radius:4px;background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:5px 10px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line2);overflow-wrap:normal}
thead th{background:var(--head);color:var(--ink2);font-size:12px;font-weight:600;white-space:nowrap;
  border-bottom:1px solid var(--line);position:static}
tbody tr:last-child td{border-bottom:0}
th.n,td.n{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums;white-space:nowrap}
td.nw{white-space:nowrap}
td.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
td.sw-c{width:1%;padding-right:0}
caption{caption-side:top;text-align:left;padding:6px 10px;font-size:12px;color:var(--muted)}
tr.total td{font-weight:700;border-top:1px solid var(--line)}
.pos{color:var(--good)}
.negv{color:var(--crit)}
details{margin:6px 0 12px}
details>summary{cursor:pointer;color:var(--accent);font-size:13px;padding:4px 0}
.chip,.lbl{display:inline-block;font:600 11px/1.5 var(--sans);letter-spacing:.03em;padding:0 6px;border-radius:3px;
  margin:1px 4px 1px 0;white-space:nowrap;background:var(--info-bg);color:var(--info);border:1px solid transparent}
.chip-good{background:var(--good-bg);color:var(--good)}
.chip-warn,.lbl-UNPRICED,.lbl-UNKNOWN_TOKEN,.lbl-PARTIAL_SNAPSHOT,.lbl-OUT_OF_RANGE{background:var(--warn-bg);color:var(--warn)}
.chip-crit{background:var(--crit-bg);color:var(--crit)}
.chip-accent{background:var(--accent-bg);color:var(--accent)}
.sw{display:inline-block;width:12px;height:12px;border-radius:2px;vertical-align:-1px}
.chartbox{max-width:100%;overflow-x:auto}
svg.chart{display:block;max-width:100%;height:auto}
.chart text{fill:var(--ink2);font:12px var(--sans)}
.chart text.tv{fill:var(--ink);font:12px var(--mono)}
.chart .grid{stroke:var(--line2);stroke-width:1}
.chart .axis{stroke:var(--line);stroke-width:1}
.chart .zero{stroke:var(--ink2);stroke-width:1}
.chart .sep{stroke:var(--surface);stroke-width:1.5}
.chart .ln{fill:none;stroke-width:2}
.chart .hollow{fill:var(--surface);stroke-width:2}
.chart .neg{fill:var(--crit)}
.c0{fill:var(--c0);background:var(--c0)}.c1{fill:var(--c1);background:var(--c1)}
.c2{fill:var(--c2);background:var(--c2)}.c3{fill:var(--c3);background:var(--c3)}
.c4{fill:var(--c4);background:var(--c4)}.c5{fill:var(--c5);background:var(--c5)}
.c6{fill:var(--c6);background:var(--c6)}.c7{fill:var(--c7);background:var(--c7)}
.c8{fill:var(--c8);background:var(--c8)}.c9{fill:var(--c9);background:var(--c9)}
.l0{stroke:var(--c0)}.l1{stroke:var(--c1)}.l2{stroke:var(--c2)}.l3{stroke:var(--c3)}.l4{stroke:var(--c4)}
.l5{stroke:var(--c5)}.l6{stroke:var(--c6)}.l7{stroke:var(--c7)}.l8{stroke:var(--c8)}.l9{stroke:var(--c9)}
ul.warns{list-style:none;margin:6px 0 12px;padding:0}
ul.warns li{background:var(--surface);border:1px solid var(--line);border-left-width:4px;border-radius:4px;
  padding:8px 12px;margin:6px 0}
ul.warns li.w-critical{border-left-color:var(--crit)}
ul.warns li.w-warn{border-left-color:var(--warn)}
ul.warns li.w-info{border-left-color:var(--muted)}
ul.warns .t{font-weight:600}
ul.warns .d{color:var(--ink2);font-size:13px}
ul.plain{margin:6px 0 12px;padding-left:20px;color:var(--ink2);font-size:13px}
footer{border-top:1px solid var(--line);padding:16px 0 32px;color:var(--muted);font-size:12px}
@media (max-width:520px){
  .top h1{font-size:19px}
  .tile .v{font-size:18px}
  th,td{padding:5px 8px}
}
"""
