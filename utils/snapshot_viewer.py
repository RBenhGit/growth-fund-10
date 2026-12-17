"""
מציג פנימי (viewer) לקבצי ה-snapshot.

סורק את Fund_Docs/{INDEX}/{QUARTER}/snapshot/*.html ויוצר דף HTML יחיד,
Fund_Docs/snapshot_viewer.html, עם רשימה צדדית (חיפוש, סינון, מיון) ו-iframe
שמציג את ה-snapshot הנבחר. הדף עצמאי לחלוטין: המניפסט מוטמע בו כ-JSON
וה-snapshots נטענים בנתיב יחסי — אין שרת, אין רשת.

המטא-דאטה נקראת מה-HTML של ה-snapshot עצמו (שם, תגי זכאות, ציונים), כך שהיא
תמיד תואמת את מה שמוצג; הרכב הקרן נקרא מ-_Update.md של אותו רבעון.

Usage:
    python -m utils.snapshot_viewer            # rebuild Fund_Docs/snapshot_viewer.html
    python -m utils.snapshot_viewer --open     # rebuild and open in the browser
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

if sys.platform == "win32":
    import codecs
    sys.stdout = codecs.getwriter("utf-8")(sys.stdout.detach())

VIEWER_FILENAME = "snapshot_viewer.html"
INDEX_NAMES = ("SP500", "TASE125")

_RE_H1 = re.compile(r"<h1>(.*?)\s*\(([^()]+)\)\s*&mdash;\s*Fund Snapshot</h1>", re.S)
_RE_BADGE = re.compile(r'<span class="badge badge-(pass|fail)">(Base|Potential): (?:PASS|FAIL)</span>')
_RE_SCORE = re.compile(r"(Base|Potential) Score: <strong>([-\d.]+)</strong>")
_RE_QUARTER = re.compile(r"^Q([1-4])_(\d{4})$")


def _quarter_key(name: str) -> tuple:
    m = _RE_QUARTER.match(name)
    return (int(m.group(2)), int(m.group(1))) if m else (0, 0)


def parse_snapshot(path: Path) -> dict | None:
    """Extract the list-row metadata from one snapshot file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None

    m = _RE_H1.search(text)
    name = html.unescape(m.group(1)).strip() if m else path.stem
    ticker = m.group(2).strip() if m else path.stem

    elig = {axis.lower(): (status == "pass") for status, axis in _RE_BADGE.findall(text)}
    scores = {axis.lower(): float(val) for axis, val in _RE_SCORE.findall(text)}

    return {
        "ticker": ticker,
        "name": name,
        "base_ok": elig.get("base"),
        "pot_ok": elig.get("potential"),
        "base_score": scores.get("base"),
        "pot_score": scores.get("potential"),
    }


def _fund_composition(quarter_dir: Path) -> dict:
    """{bare ticker: {"type", "weight"}} from the quarter's _Update.md, or {}."""
    try:
        from utils.update_parser import parse_update_file
    except Exception:
        return {}
    out = {}
    for update_file in sorted(quarter_dir.glob("*_Update.md")):
        try:
            parsed = parse_update_file(update_file)
        except Exception:
            continue
        for entry in parsed.get("selected_stocks", []):
            sym = (entry.get("symbol") or "").split(".")[0].upper()
            if sym:
                out[sym] = {"type": entry.get("type", ""), "weight": entry.get("weight", 0.0)}
    return out


def collect_manifest(fund_docs: Path) -> list[dict]:
    entries = []
    for index_name in INDEX_NAMES:
        index_dir = fund_docs / index_name
        if not index_dir.is_dir():
            continue
        for quarter_dir in index_dir.iterdir():
            # "Q2_2026 - Copy" etc. are manual copies — same convention as deploy_latest.py
            if not quarter_dir.is_dir() or " " in quarter_dir.name:
                continue
            snap_dir = quarter_dir / "snapshot"
            if not snap_dir.is_dir():
                continue
            fund = _fund_composition(quarter_dir)
            for f in sorted(snap_dir.glob("*.html")):
                meta = parse_snapshot(f)
                if meta is None:
                    continue
                holding = fund.get(meta["ticker"].upper())
                meta.update({
                    "index": index_name,
                    "quarter": quarter_dir.name,
                    "path": f.relative_to(fund_docs).as_posix(),
                    "fund_type": holding["type"] if holding else None,
                    "fund_weight": holding["weight"] if holding else None,
                })
                entries.append(meta)
    entries.sort(key=lambda e: (e["index"], _quarter_key(e["quarter"]), e["ticker"]))
    return entries


def build_viewer(fund_docs: Path) -> Path | None:
    """Write Fund_Docs/snapshot_viewer.html. Returns its path, or None if no snapshots exist."""
    fund_docs = Path(fund_docs)
    manifest = collect_manifest(fund_docs)
    if not manifest:
        return None
    payload = json.dumps(
        {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "entries": manifest},
        ensure_ascii=False,
    ).replace("</", "<\\/")
    out = fund_docs / VIEWER_FILENAME
    out.write_text(_TEMPLATE.replace("__MANIFEST__", payload), encoding="utf-8")
    return out


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Snapshot Viewer</title>
<style>
  :root {
    color-scheme: light;
    --page: #f9f9f7; --surface: #fcfcfb; --surface-2: #f1f0ec; --hover: #eceae4;
    --text: #0b0b0b; --text-2: #52514e; --muted: #898781;
    --border: rgba(11,11,11,0.10); --accent: #2a78d6; --accent-soft: rgba(42,120,214,0.12);
    --ok: #0c8a0c; --ok-soft: rgba(12,163,12,0.12); --bad: #c23434; --bad-soft: rgba(208,59,59,0.10);
    --gold: #a86f00; --gold-soft: rgba(237,161,0,0.16);
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      color-scheme: dark;
      --page: #0d0d0d; --surface: #161615; --surface-2: #1f1f1d; --hover: #262624;
      --text: #ffffff; --text-2: #c3c2b7; --muted: #898781;
      --border: rgba(255,255,255,0.10); --accent: #3987e5; --accent-soft: rgba(57,135,229,0.18);
      --ok: #22c55e; --ok-soft: rgba(34,197,94,0.14); --bad: #e66767; --bad-soft: rgba(230,103,103,0.14);
      --gold: #e0a52a; --gold-soft: rgba(224,165,42,0.16);
    }
  }
  :root[data-theme="dark"] {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #161615; --surface-2: #1f1f1d; --hover: #262624;
    --text: #ffffff; --text-2: #c3c2b7; --muted: #898781;
    --border: rgba(255,255,255,0.10); --accent: #3987e5; --accent-soft: rgba(57,135,229,0.18);
    --ok: #22c55e; --ok-soft: rgba(34,197,94,0.14); --bad: #e66767; --bad-soft: rgba(230,103,103,0.14);
    --gold: #e0a52a; --gold-soft: rgba(224,165,42,0.16);
  }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  html, body { height: 100%; margin: 0; }
  body {
    background: var(--page); color: var(--text);
    font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
    display: grid; grid-template-columns: 340px 1fr; overflow: hidden;
  }
  aside {
    display: flex; flex-direction: column; min-height: 0;
    background: var(--surface); border-right: 1px solid var(--border);
  }
  .head { padding: 16px 16px 12px; border-bottom: 1px solid var(--border); display: grid; gap: 10px; }
  .title-row { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
  h1 { font-size: 15px; font-weight: 650; margin: 0; }
  .meta { color: var(--muted); font-size: 11.5px; }
  .seg { display: flex; background: var(--surface-2); border-radius: 8px; padding: 3px; gap: 3px; }
  .seg button {
    flex: 1; border: 0; background: transparent; color: var(--text-2); font: inherit; font-weight: 550;
    padding: 5px 8px; border-radius: 6px; cursor: pointer;
  }
  .seg button[aria-pressed="true"] { background: var(--surface); color: var(--text); box-shadow: 0 1px 2px rgba(0,0,0,.12); }
  .row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  select, input[type=search] {
    width: 100%; font: inherit; color: var(--text); background: var(--page);
    border: 1px solid var(--border); border-radius: 7px; padding: 6px 8px;
  }
  input[type=search]:focus, select:focus { outline: 2px solid var(--accent); outline-offset: -1px; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip {
    border: 1px solid var(--border); background: transparent; color: var(--text-2);
    font: inherit; font-size: 12px; padding: 3px 10px; border-radius: 999px; cursor: pointer;
  }
  .chip[aria-pressed="true"] { background: var(--accent-soft); border-color: transparent; color: var(--accent); font-weight: 600; }
  .count { color: var(--muted); font-size: 11.5px; padding: 8px 16px 4px; }
  ul { list-style: none; margin: 0; padding: 0 8px 12px; overflow-y: auto; flex: 1; }
  li {
    display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; align-items: center;
    padding: 7px 10px; border-radius: 8px; cursor: pointer;
  }
  li:hover { background: var(--hover); }
  li[aria-selected="true"] { background: var(--accent-soft); }
  .tk { font-weight: 650; display: flex; align-items: center; gap: 6px; min-width: 0; }
  .nm { grid-column: 1; color: var(--text-2); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .right { grid-row: 1 / span 2; grid-column: 2; display: grid; justify-items: end; gap: 3px; }
  .sc { font-variant-numeric: tabular-nums; font-weight: 600; }
  .sc.none { color: var(--muted); font-weight: 400; }
  .pills { display: flex; gap: 3px; }
  .pill { font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 999px; letter-spacing: .02em; }
  .pill.ok { background: var(--ok-soft); color: var(--ok); }
  .pill.bad { background: var(--bad-soft); color: var(--bad); }
  .fund { font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 4px; background: var(--gold-soft); color: var(--gold); }
  .empty { padding: 24px 16px; color: var(--muted); text-align: center; }
  main { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .bar {
    display: flex; align-items: center; gap: 10px; padding: 10px 16px;
    background: var(--surface); border-bottom: 1px solid var(--border); min-height: 49px;
  }
  .bar .cur { font-weight: 650; font-size: 14px; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .bar .cur span { color: var(--muted); font-weight: 400; font-size: 12.5px; margin-left: 6px; }
  .btn {
    border: 1px solid var(--border); background: var(--page); color: var(--text); font: inherit;
    padding: 5px 10px; border-radius: 7px; cursor: pointer; text-decoration: none; white-space: nowrap;
  }
  .btn:hover { background: var(--hover); }
  .btn:disabled { opacity: .4; cursor: default; }
  .kbd { color: var(--muted); font-size: 11.5px; }
  iframe { flex: 1; width: 100%; border: 0; background: var(--page); }
  .placeholder { flex: 1; display: grid; place-items: center; color: var(--muted); }
  #menuBtn { display: none; }
  @media (max-width: 760px) {
    body { grid-template-columns: 1fr; }
    aside { position: fixed; inset: 0 auto 0 0; width: min(340px, 88vw); z-index: 5; transform: translateX(-100%); transition: transform .18s; box-shadow: 0 0 24px rgba(0,0,0,.25); }
    body.menu-open aside { transform: none; }
    #menuBtn { display: inline-block; }
    .kbd { display: none; }
  }
</style>
</head>
<body>
<aside>
  <div class="head">
    <div class="title-row"><h1>Snapshot Viewer</h1><span class="meta" id="gen"></span></div>
    <div class="seg" id="indexSeg" role="group" aria-label="Index"></div>
    <div class="row2">
      <select id="quarterSel" aria-label="Quarter"></select>
      <select id="sortSel" aria-label="Sort">
        <option value="fund">Sort: fund weight</option>
        <option value="pot">Sort: potential score</option>
        <option value="base">Sort: base score</option>
        <option value="ticker">Sort: ticker A–Z</option>
      </select>
    </div>
    <input type="search" id="search" placeholder="Search ticker or company  ( / )" autocomplete="off">
    <div class="chips" id="chips">
      <button class="chip" data-f="all" aria-pressed="true">All</button>
      <button class="chip" data-f="fund" aria-pressed="false">In fund</button>
      <button class="chip" data-f="base" aria-pressed="false">Base eligible</button>
      <button class="chip" data-f="pot" aria-pressed="false">Potential eligible</button>
    </div>
  </div>
  <div class="count" id="count"></div>
  <ul id="list" role="listbox" aria-label="Snapshots"></ul>
</aside>
<main>
  <div class="bar">
    <button class="btn" id="menuBtn" aria-label="Show list">☰</button>
    <div class="cur" id="cur">No snapshot selected</div>
    <span class="kbd">↑ ↓ to browse</span>
    <button class="btn" id="prevBtn" aria-label="Previous">‹</button>
    <button class="btn" id="nextBtn" aria-label="Next">›</button>
    <a class="btn" id="openTab" target="_blank" rel="noopener">Open ↗</a>
  </div>
  <div class="placeholder" id="placeholder">Select a ticker on the left.</div>
  <iframe id="frame" title="Snapshot" hidden></iframe>
</main>

<script id="manifest" type="application/json">__MANIFEST__</script>
<script>
(function () {
  var DATA = JSON.parse(document.getElementById('manifest').textContent);
  var ALL = DATA.entries;
  document.getElementById('gen').textContent = 'built ' + DATA.generated;

  var $ = function (id) { return document.getElementById(id); };
  var listEl = $('list'), frame = $('frame');
  var state = { index: null, quarter: null, filter: 'all', sort: 'fund', q: '', sel: null };
  var view = [];

  function qKey(q) { var m = /^Q(\d)_(\d{4})$/.exec(q); return m ? (+m[2]) * 10 + (+m[1]) : 0; }
  function uniq(a) { return a.filter(function (v, i) { return a.indexOf(v) === i; }); }
  function quartersFor(idx) {
    return uniq(ALL.filter(function (e) { return e.index === idx; }).map(function (e) { return e.quarter; }))
      .sort(function (a, b) { return qKey(b) - qKey(a); });
  }
  function fmt(v) { return v == null ? '—' : v.toFixed(1); }
  function topScore(e) { return Math.max(e.base_score == null ? -1 : e.base_score, e.pot_score == null ? -1 : e.pot_score); }

  // ---- index / quarter controls
  var indexes = uniq(ALL.map(function (e) { return e.index; }));
  indexes.forEach(function (idx) {
    var b = document.createElement('button');
    b.textContent = idx; b.dataset.idx = idx;
    b.onclick = function () { setIndex(idx); };
    $('indexSeg').appendChild(b);
  });
  function setIndex(idx, quarter) {
    state.index = idx;
    Array.prototype.forEach.call($('indexSeg').children, function (b) { b.setAttribute('aria-pressed', b.dataset.idx === idx); });
    var qs = quartersFor(idx), sel = $('quarterSel');
    sel.textContent = '';
    qs.forEach(function (q) { var o = document.createElement('option'); o.value = q; o.textContent = q.replace('_', ' '); sel.appendChild(o); });
    state.quarter = (quarter && qs.indexOf(quarter) >= 0) ? quarter : qs[0];
    sel.value = state.quarter;
    render();
  }
  $('quarterSel').onchange = function () { state.quarter = this.value; render(); };
  $('sortSel').onchange = function () { state.sort = this.value; render(); };
  $('search').oninput = function () { state.q = this.value.trim().toLowerCase(); render(); };
  Array.prototype.forEach.call($('chips').children, function (c) {
    c.onclick = function () {
      state.filter = c.dataset.f;
      Array.prototype.forEach.call($('chips').children, function (x) { x.setAttribute('aria-pressed', x === c); });
      render();
    };
  });

  // ---- list
  function compute() {
    var q = state.q;
    view = ALL.filter(function (e) {
      if (e.index !== state.index || e.quarter !== state.quarter) return false;
      if (state.filter === 'fund' && !e.fund_type) return false;
      if (state.filter === 'base' && !e.base_ok) return false;
      if (state.filter === 'pot' && !e.pot_ok) return false;
      return !q || e.ticker.toLowerCase().indexOf(q) >= 0 || e.name.toLowerCase().indexOf(q) >= 0;
    });
    var s = state.sort, num = function (v) { return v == null ? -Infinity : v; };
    view.sort(function (a, b) {
      if (s === 'ticker') return a.ticker.localeCompare(b.ticker);
      if (s === 'base') return num(b.base_score) - num(a.base_score) || a.ticker.localeCompare(b.ticker);
      if (s === 'pot') return num(b.pot_score) - num(a.pot_score) || a.ticker.localeCompare(b.ticker);
      return num(b.fund_weight) - num(a.fund_weight) || topScore(b) - topScore(a) || a.ticker.localeCompare(b.ticker);
    });
  }
  function pill(label, ok) {
    if (ok == null) return '';
    return '<span class="pill ' + (ok ? 'ok' : 'bad') + '" title="' + label + (ok ? ' eligible' : ' not eligible') + '">' + label[0] + '</span>';
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function scoreFor(e) {
    if (state.sort === 'base') return e.base_score;
    if (state.sort === 'pot') return e.pot_score;
    if (e.fund_type === 'בסיס' || /base/i.test(e.fund_type || '')) return e.base_score != null ? e.base_score : e.pot_score;
    return topScore(e) < 0 ? null : topScore(e);
  }
  function render() {
    compute();
    var total = ALL.filter(function (e) { return e.index === state.index && e.quarter === state.quarter; }).length;
    $('count').textContent = view.length === total ? total + ' snapshots' : view.length + ' of ' + total + ' snapshots';
    if (!view.length) { listEl.innerHTML = '<div class="empty">No snapshots match.</div>'; return; }
    listEl.innerHTML = view.map(function (e, i) {
      var sc = scoreFor(e);
      var fund = e.fund_type ? '<span class="fund" title="In fund: ' + esc(e.fund_type) + '">' + (e.fund_weight * 100).toFixed(0) + '%</span>' : '';
      return '<li role="option" data-i="' + i + '" aria-selected="' + (e.path === state.sel) + '">' +
        '<div class="tk">' + esc(e.ticker) + fund + '</div>' +
        '<div class="right"><span class="sc' + (sc == null ? ' none' : '') + '">' + fmt(sc) + '</span>' +
        '<span class="pills">' + pill('Base', e.base_ok) + pill('Potential', e.pot_ok) + '</span></div>' +
        '<div class="nm" title="' + esc(e.name) + '">' + esc(e.name) + '</div></li>';
    }).join('');
  }
  listEl.onclick = function (ev) {
    var li = ev.target.closest('li'); if (!li) return;
    show(view[+li.dataset.i]);
    document.body.classList.remove('menu-open');
  };

  // ---- detail pane
  function show(e) {
    if (!e) return;
    state.sel = e.path;
    frame.hidden = false; $('placeholder').hidden = true;
    if (frame.getAttribute('src') !== e.path) frame.setAttribute('src', e.path);
    $('openTab').href = e.path;
    $('cur').innerHTML = esc(e.ticker) + '<span>' + esc(e.name) + ' · ' + e.index + ' ' + e.quarter.replace('_', ' ') + '</span>';
    Array.prototype.forEach.call(listEl.children, function (li) {
      var on = view[+li.dataset.i] && view[+li.dataset.i].path === e.path;
      li.setAttribute('aria-selected', on);
      if (on) li.scrollIntoView({ block: 'nearest' });
    });
    var pos = view.indexOf(e);
    $('prevBtn').disabled = pos <= 0; $('nextBtn').disabled = pos < 0 || pos >= view.length - 1;
    var h = '#' + e.index + '/' + e.quarter + '/' + e.ticker;
    if (location.hash !== h) history.replaceState(null, '', h);
  }
  function step(d) {
    var pos = -1;
    for (var i = 0; i < view.length; i++) if (view[i].path === state.sel) pos = i;
    var n = view[Math.min(view.length - 1, Math.max(0, pos + d))];
    if (n) show(n);
  }
  $('prevBtn').onclick = function () { step(-1); };
  $('nextBtn').onclick = function () { step(1); };
  $('menuBtn').onclick = function () { document.body.classList.toggle('menu-open'); };
  document.addEventListener('keydown', function (ev) {
    if (ev.key === '/' && document.activeElement !== $('search')) { ev.preventDefault(); $('search').focus(); return; }
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      if (document.activeElement && document.activeElement.tagName === 'SELECT') return;
      ev.preventDefault(); step(ev.key === 'ArrowDown' ? 1 : -1);
    }
    if (ev.key === 'Enter' && document.activeElement === $('search') && view.length) show(view[0]);
  });

  // ---- initial state: #INDEX/QUARTER/TICKER deep link, else first index + latest quarter
  var m = /^#([^/]+)\/([^/]+)\/(.+)$/.exec(decodeURIComponent(location.hash));
  if (m && indexes.indexOf(m[1]) >= 0) {
    setIndex(m[1], m[2]);
    show(view.filter(function (e) { return e.ticker === m[3]; })[0] || view[0]);
  } else {
    setIndex(indexes[0]);
    show(view[0]);
  }
})();
</script>
</body>
</html>
"""


def serve(fund_docs: Path, port: int) -> int:
    """
    Serve Fund_Docs read-only over HTTP, bound to 127.0.0.1 only.

    The viewer lives on the server but is looked at from another machine, where file:// paths
    don't exist. Binding to loopback means nothing is exposed on the network: the client reaches
    it through an SSH tunnel or VS Code's automatic port forwarding.
    """
    import functools
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    class _Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *a):  # keep the terminal readable
            pass

    handler = functools.partial(_Quiet, directory=str(Path(fund_docs).resolve()))
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as e:
        print(f"Cannot listen on 127.0.0.1:{port} ({e}). Try another port: --port {port + 1}")
        return 1

    print(f"\nServing {Path(fund_docs).resolve()} on the server at 127.0.0.1:{port} (loopback only)")
    print(f"On your own computer, open:  http://localhost:{port}/{VIEWER_FILENAME}")
    print(f"  - VS Code Remote-SSH forwards port {port} automatically (see the PORTS tab).")
    print(f"  - Otherwise, first run on your computer:  ssh -L {port}:localhost:{port} <user>@<server>")
    print("Press Ctrl+C to stop.\n", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the internal snapshot viewer page.")
    parser.add_argument("--fund-docs", default=None, help="Fund_Docs directory (default: settings.OUTPUT_DIRECTORY)")
    parser.add_argument("--open", action="store_true", help="Open the viewer in the default browser")
    parser.add_argument("--serve", action="store_true",
                        help="Serve Fund_Docs over HTTP on 127.0.0.1 (for remote/SSH viewing)")
    parser.add_argument("--port", type=int, default=8765, help="Port for --serve (default 8765)")
    args = parser.parse_args()

    if args.fund_docs:
        fund_docs = Path(args.fund_docs)
    else:
        try:
            from config.settings import settings
            fund_docs = Path(settings.OUTPUT_DIRECTORY)
        except Exception:
            fund_docs = Path(__file__).resolve().parent.parent / "Fund_Docs"

    out = build_viewer(fund_docs)
    if out is None:
        print(f"No snapshot files found under {fund_docs}/*/*/snapshot/")
        return 1
    print(f"Snapshot viewer written: {out.resolve()}")
    if args.serve:
        return serve(fund_docs, args.port)
    if args.open:
        import webbrowser
        webbrowser.open(out.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
