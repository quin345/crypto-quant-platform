"""Inline vanilla JavaScript and CSS for the Trades and Transactions section (SPEC-003 section 6).

No network, no external script, no framework, no eval, no inline event attributes. The tables are
fully present in the HTML; the script only hides rows (filters) and pages them, and reveals the
filter controls, which are `hidden` until the script runs.
"""
from __future__ import annotations

import base64
import hashlib

JS = r"""(function(){
'use strict';
function el(n,c,t){var x=document.createElement(n);if(c)x.className=c;if(t!=null)x.textContent=t;return x}
function fmt(n){return String(n).replace(/\B(?=(\d{3})+(?!\d))/g,',')}
function init(box){
  var tb=box.querySelector('table');
  if(!tb||!tb.tHead||!tb.tBodies.length)return;
  var heads=[].slice.call(tb.tHead.rows[0].cells),rows=[].slice.call(tb.tBodies[0].rows);
  var size=parseInt(box.getAttribute('data-page'),10)||50,masked=box.getAttribute('data-masked')==='1';
  var flt=box.querySelector('.flt'),pg=box.querySelector('.pg');
  var text=rows.map(function(r){return [].map.call(r.cells,function(c){return c.textContent})});
  var sels=[],txt=[],dateCol=-1,st={page:0,q:'',from:'',to:'',sel:{}},view=[],shown=[];
  heads.forEach(function(h,i){var f=h.getAttribute('data-f');
    if(f==='sel')sels.push(i);else if(f==='txt')txt.push(i);else if(f==='date')dateCol=i});
  function toks(s){return s.split(/,\s*/)}
  function mk(q){return masked&&/^0x[0-9a-f]{40,64}$/.test(q)?q.slice(0,6)+'…'+q.slice(-4):q}
  function apply(){
    var q=mk(st.q.trim().toLowerCase());view=[];
    for(var i=0;i<rows.length;i++){
      var t=text[i],ok=true,k,v;
      for(k=0;k<sels.length&&ok;k++){v=st.sel[sels[k]];if(v&&toks(t[sels[k]]).indexOf(v)<0)ok=false}
      if(ok&&dateCol>=0){var d=t[dateCol].slice(0,10);if(st.from&&d<st.from)ok=false;if(st.to&&d>st.to)ok=false}
      if(ok&&q){var hit=false;for(k=0;k<txt.length;k++){if(t[txt[k]].toLowerCase().indexOf(q)>=0){hit=true;break}}ok=hit}
      if(ok)view.push(i)}
    st.page=0;show()}
  function show(){
    var pages=Math.max(1,Math.ceil(view.length/size));if(st.page>=pages)st.page=pages-1;
    var a=st.page*size,part=view.slice(a,a+size),i;
    for(i=0;i<shown.length;i++)rows[shown[i]].hidden=true;
    for(i=0;i<rows.length;i++)if(!rows[i].hidden&&part.indexOf(i)<0)rows[i].hidden=true;
    for(i=0;i<part.length;i++)rows[part[i]].hidden=false;
    shown=part;
    if(pg){pg.textContent='';
      var prev=el('button',null,'Previous'),next=el('button',null,'Next');
      prev.type='button';next.type='button';prev.disabled=st.page===0;next.disabled=st.page>=pages-1;
      prev.addEventListener('click',function(){st.page--;show()});
      next.addEventListener('click',function(){st.page++;show()});
      pg.appendChild(prev);
      pg.appendChild(el('span',null,view.length?('Rows '+fmt(a+1)+'–'+fmt(a+part.length)+' of '+fmt(view.length)
        +(view.length!==rows.length?' (filtered from '+fmt(rows.length)+')':'')):'No rows match'));
      pg.appendChild(next)}}
  function field(label,node){var l=el('label',null,label+' ');l.appendChild(node);flt.appendChild(l)}
  sels.forEach(function(c){
    var seen={},opts=[];text.forEach(function(t){toks(t[c]).forEach(function(v){if(v&&!seen[v]){seen[v]=1;opts.push(v)}})});
    opts.sort();var s=el('select');s.appendChild(el('option',null,'all')).value='';
    opts.forEach(function(v){s.appendChild(el('option',null,v)).value=v});
    s.addEventListener('change',function(){st.sel[c]=s.value;apply()});
    field(heads[c].textContent,s)});
  if(dateCol>=0){
    var f=el('input'),t=el('input');f.type=t.type='date';
    f.addEventListener('change',function(){st.from=f.value;apply()});
    t.addEventListener('change',function(){st.to=t.value;apply()});
    field('From',f);field('To',t)}
  if(txt.length){var q=el('input');q.type='search';q.placeholder='tx hash or order id';
    q.addEventListener('input',function(){st.q=q.value;apply()});field('Search',q)}
  if(flt)flt.hidden=false;if(pg)pg.hidden=false;
  apply()}
[].forEach.call(document.querySelectorAll('.tt'),init);
})();
"""

JS_HASH = "sha256-" + base64.b64encode(hashlib.sha256(JS.encode("utf-8")).digest()).decode("ascii")

TRADES_CSS = """
.tt .flt{display:flex;flex-wrap:wrap;gap:6px 14px;margin:6px 0;font-size:12px;color:var(--ink2)}
.tt .flt[hidden],.tt .pg[hidden],.tt tr[hidden]{display:none}
.tt .flt select,.tt .flt input{font:12px var(--sans);background:var(--surface);color:var(--ink);
  border:1px solid var(--line);border-radius:3px;padding:2px 4px;max-width:180px}
.tt .pg{display:flex;align-items:center;gap:12px;font-size:12px;color:var(--ink2);margin:4px 0 12px}
.tt .pg button{font:12px var(--sans);background:var(--surface);color:var(--accent);border:1px solid var(--line);
  border-radius:3px;padding:2px 10px;cursor:pointer}
.tt .pg button:disabled{color:var(--muted);cursor:default}
.lbl-INFERRED,.lbl-UNMATCHED_INTERNAL,.lbl-PARTIAL_HISTORY,.lbl-ANALYTICS_BASIS{background:var(--warn-bg);color:var(--warn)}
.tt td.q{white-space:normal;min-width:12em}
"""
