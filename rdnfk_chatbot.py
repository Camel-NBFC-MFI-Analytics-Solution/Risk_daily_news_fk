# -*- coding: utf-8 -*-
"""RDNFK Chatbot - on-page assistant for the Risk Daily News Streamlit dashboard.

* Opens from the "💬 RDNFK Chatbot" button in the page header (beside Print / PDF).
* Floating chat window (classic chatbot style) that answers ON THE PAGE.
* Answers ONLY from the data already loaded on the page: risk news, companies, states,
  climate, village/local news, live headlines, market prices, RBI Regulations Library,
  MFIN industry data and the Svatantra company profile.
  No external AI service, no API key, no data leaves the page.
* Works for every user who opens the dashboard URL. Chat history is kept per browser tab
  (sessionStorage), so it survives the 5-minute auto-refresh.

Usage (inside risk_daily_news_app.py, after df / local_df / live_df / market are ready):
    from rdnfk_chatbot import install_chatbot
    install_chatbot(df=df, local_df=local_df, live_df=live_df, market=market, now=now, ...)
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit.components.v1 as components

STREAM_CLIMATE = "Climate Risk"


# -----------------------------------------------------------------------------
# Svatantra company profile (PUBLIC information only - anyone on the portal sees it)
# Verify / complete from https://www.svatantramicrofin.com before go-live.
# Empty lists are simply not shown in answers.
# -----------------------------------------------------------------------------
SVATANTRA_PROFILE: dict = {
    "name": "Svatantra Microfin Private Limited",
    "website": "https://www.svatantramicrofin.com",
    "about": (
        "Svatantra is an RBI-registered NBFC-MFI that gives collateral-free microfinance loans, "
        "mainly to rural women through the Joint Liability Group (JLG) model. "
        "It is part of the Aditya Birla Group."
    ),
    "facts": [
        # (label, value) - verify each against the website before go-live
        ("Founded", "2012"),
        ("Founder & Chairperson", "Ananya Birla"),
        ("Group", "Aditya Birla Group"),
        ("Regulator / category", "RBI - NBFC-MFI"),
        ("Headquarters", "Mumbai, Maharashtra"),
        ("Core business", "JLG microfinance loans to women; also retail / other loans"),
        ("Acquisition", "Chaitanya India Fin Credit Pvt Ltd (CIFCPL), acquired from Navi in 2024"),
    ],
    # Leadership - add exactly as shown on the website, e.g. ("Name Surname", "Managing Director & CEO")
    "management": [
        ("Ananya Birla", "Founder & Chairperson"),
    ],
    "board": [],
    # Public scale numbers with "as of" date, e.g. ("AUM", "₹X,XXX Cr", "Mar-2026")
    "scale": [],
    "products": [],
    "ratings": [],  # e.g. ("CRISIL", "A+ / Stable", "Mon-YYYY")
    "links": [
        ("Official website", "https://www.svatantramicrofin.com"),
        ("Aditya Birla Group", "https://www.adityabirla.com"),
    ],
    "updated": "Dec-2026",
}


# -----------------------------------------------------------------------------
# Knowledge base: everything the chatbot can answer from (built from page data)
# -----------------------------------------------------------------------------
def _stamp(value: Any) -> str:
    try:
        return pd.Timestamp(value).strftime("%d-%b %I:%M %p")
    except Exception:
        return ""


def _as_list(value: Any) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def build_chat_kb(
    df: pd.DataFrame,
    local_df: pd.DataFrame,
    live_df: pd.DataFrame,
    market: list[dict[str, Any]],
    now: Any,
    lookback_hours: int,
    company_patterns: dict[str, str],
    market_symbols: dict[str, str],
    states: list[str],
    state_aliases: dict[str, str],
    regulations: list[dict[str, Any]],
    key_rules: list[tuple[str, str, str]],
    mfin: dict[str, Any],
) -> dict[str, Any]:
    news_rows = []
    if not df.empty:
        ordered = df.sort_values(["risk_score", "published"], ascending=[False, False]).head(250)
        for r in ordered.itertuples(index=False):
            news_rows.append({
                "t": r.title, "u": r.link, "s": r.source, "sev": r.severity, "sc": int(r.risk_score),
                "cat": r.category, "st": r.stream, "co": _as_list(r.companies), "stt": _as_list(r.states),
                "p": _stamp(r.published), "reg": bool(r.regulatory),
            })

    local_rows = []
    if local_df is not None and not local_df.empty:
        for r in local_df.sort_values(["alert", "published"], ascending=[False, False]).head(120).itertuples(index=False):
            local_rows.append({
                "t": r.title, "u": r.link, "s": r.source, "lang": r.language, "th": r.theme,
                "al": bool(r.alert), "stt": _as_list(r.states), "p": _stamp(r.published),
            })

    live_rows = []
    if live_df is not None and not live_df.empty:
        for r in live_df.sort_values("published", ascending=False).head(80).itertuples(index=False):
            live_rows.append({"t": r.title, "u": r.link, "s": r.source, "p": _stamp(r.published)})

    companies = []
    for name in company_patterns:
        first = name.split()[0].lower()
        aliases = [name.lower()]
        if first != "muthoot":  # "muthoot" alone is ambiguous (Microfin vs Finance)
            aliases.append(first)
        if name == "Cholamandalam Finance":
            aliases.append("chola")
        if name == "Mahindra Finance":
            aliases += ["m&m financial", "m&m finance"]
        market_name = name if name in market_symbols else ("M&M Financial" if name == "Mahindra Finance" else None)
        companies.append({"n": name, "al": list(dict.fromkeys(aliases)), "mk": market_name})

    state_rows = [{"n": s, "al": [s.lower()]} for s in states]
    for alias, canonical in state_aliases.items():
        for row in state_rows:
            if row["n"] == canonical:
                row["al"].append(alias.lower())

    market_rows = []
    for r in market or []:
        try:
            market_rows.append({
                "n": r["Company / Index"], "ltp": round(float(r["LTP"]), 2), "chg": round(float(r["Change %"]), 2),
                "d5": round(float(r["5D %"]), 2), "al": r["Alert"],
            })
        except Exception:
            continue

    regs = [{
        "d": r["date"], "t": r["title"], "st": r["status"], "cat": r["category"], "iss": r["issuer"],
        "ref": r["ref"], "ap": r["applies"], "pv": list(r["provisions"]), "im": r["impact"], "u": r["url"],
    } for r in regulations]

    def count_sev(level: str) -> int:
        return int((df["severity"] == level).sum()) if not df.empty else 0

    summary = {
        "events": len(df),
        "critical": count_sev("Critical"),
        "high": count_sev("High"),
        "regulatory": int(df["regulatory"].sum()) if not df.empty else 0,
        "climate": int((df["stream"] == STREAM_CLIMATE).sum()) if not df.empty else 0,
        "local": 0 if local_df is None else len(local_df),
        "live": 0 if live_df is None else len(live_df),
        "companies": len({c for v in df["companies"] for c in v}) if not df.empty else 0,
        "states": len({s for v in df["states"] for s in v}) if not df.empty else 0,
        "loaded": now.strftime("%d-%b-%Y %I:%M %p IST"),
        "window": lookback_hours,
    }

    return {
        "summary": summary, "news": news_rows, "local": local_rows, "live": live_rows,
        "companies": companies, "states": state_rows, "market": market_rows,
        "regs": regs, "rules": [list(x) for x in key_rules], "mfin": mfin,
        "svat": SVATANTRA_PROFILE,
    }


# -----------------------------------------------------------------------------
# Chat engine (runs in the browser, inside the main page)
# -----------------------------------------------------------------------------
CHAT_ENGINE_JS = r"""
(function () {
  if (window.RDNFK_installed) { return; }
  window.RDNFK_installed = true;
  var STORE = 'rdnfk_chat_v1', OPEN = 'rdnfk_open_v1';

  var CSS = `
#rdnfk-panel{position:fixed;right:22px;bottom:22px;width:410px;max-width:calc(100vw - 24px);height:620px;max-height:calc(100vh - 80px);
 display:none;flex-direction:column;background:#fff;border-radius:18px;box-shadow:0 24px 60px rgba(11,31,51,.35);overflow:hidden;
 z-index:999999;font-family:"Segoe UI Variable Text","Segoe UI",Inter,Arial,sans-serif;border:1px solid #E2E8F0;color:#0F172A}
#rdnfk-panel.open{display:flex;animation:rdIn .25s ease-out}
@keyframes rdIn{from{opacity:0;transform:translateY(16px) scale(.98)}to{opacity:1;transform:none}}
#rdnfk-panel .rd-head{background:linear-gradient(120deg,#0B1F33,#0F766E);color:#fff;padding:12px 14px;display:flex;align-items:center;gap:10px;border-bottom:3px solid #F5B942}
#rdnfk-panel .rd-av{flex:0 0 40px;width:40px;height:40px;border-radius:50%;background:#F5B942;color:#0B1F33;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:13px}
#rdnfk-panel .rd-title{font-weight:800;font-size:15px;line-height:1.2}
#rdnfk-panel .rd-sub{font-size:11.5px;color:#A7F3D0}
#rdnfk-panel .rd-sub i{display:inline-block;width:7px;height:7px;border-radius:50%;background:#34D399;margin-right:5px;vertical-align:middle}
#rdnfk-panel .rd-x{background:rgba(255,255,255,.15);border:1px solid rgba(255,255,255,.35);color:#fff;border-radius:8px;width:32px;height:32px;cursor:pointer;font-size:14px}
#rdnfk-panel .rd-x:hover{background:#fff;color:#0B1F33}
#rdnfk-panel .rd-x:focus-visible,#rdnfk-panel .rd-send:focus-visible,#rdnfk-panel .rd-chip:focus-visible{outline:3px solid #F5B942;outline-offset:2px}
#rdnfk-panel .rd-body{flex:1;overflow-y:auto;padding:14px;background:#F3F6F8}
#rdnfk-panel .rd-msg{display:flex;margin:0 0 10px}
#rdnfk-panel .rd-msg.u{justify-content:flex-end}
#rdnfk-panel .rd-b{max-width:88%;padding:10px 12px;border-radius:14px;font-size:13px;line-height:1.5;background:#fff;border:1px solid #E2E8F0;
 box-shadow:0 1px 2px rgba(15,23,42,.05);overflow-wrap:anywhere}
#rdnfk-panel .rd-msg.u .rd-b{background:#0F766E;color:#fff;border-color:#0F766E;border-bottom-right-radius:4px}
#rdnfk-panel .rd-msg.b .rd-b{border-bottom-left-radius:4px}
#rdnfk-panel .rd-b a{color:#0F766E;font-weight:700;text-decoration:none}
#rdnfk-panel .rd-b a:hover{text-decoration:underline}
#rdnfk-panel .rd-b ul{margin:6px 0 6px 16px;padding:0}
#rdnfk-panel .rd-b li{margin:0 0 6px}
#rdnfk-panel .rd-b table{border-collapse:collapse;width:100%;margin:6px 0;font-size:12px}
#rdnfk-panel .rd-b td,#rdnfk-panel .rd-b th{border:1px solid #E2E8F0;padding:4px 6px;text-align:left;vertical-align:top}
#rdnfk-panel .rd-b th{background:#E6F6F3;color:#0B3B36}
#rdnfk-panel .rd-tag{display:inline-block;padding:1px 7px;border-radius:999px;font-size:10.5px;font-weight:800;margin-right:5px}
#rdnfk-panel .rd-Critical{background:#FEE2E2;color:#991B1B}#rdnfk-panel .rd-High{background:#FFEDD5;color:#9A3412}
#rdnfk-panel .rd-Watch{background:#FEF3C7;color:#92400E}#rdnfk-panel .rd-Information{background:#D1FAE5;color:#065F46}
#rdnfk-panel .rd-meta{font-size:11px;color:#5B6B80}
#rdnfk-panel .rd-msg.u .rd-meta,#rdnfk-panel .rd-msg.u .rd-time{color:#CCFBF1}
#rdnfk-panel .rd-time{font-size:10px;color:#94A3B8;margin-top:4px;text-align:right}
#rdnfk-panel .rd-chips{display:flex;gap:6px;padding:8px 12px;background:#fff;border-top:1px solid #E2E8F0;overflow-x:auto;flex-wrap:nowrap}
#rdnfk-panel .rd-chip{flex:0 0 auto;border:1px solid #BCE7DF;background:#E6F6F3;color:#0B3B36;border-radius:999px;padding:5px 11px;font:700 11.5px "Segoe UI",Arial,sans-serif;cursor:pointer;white-space:nowrap}
#rdnfk-panel .rd-chip:hover{background:#0F766E;color:#fff}
#rdnfk-panel .rd-in{display:flex;gap:8px;padding:10px 12px;background:#fff;border-top:1px solid #E2E8F0}
#rdnfk-panel textarea{flex:1;resize:none;height:42px;border:1.5px solid #CBD5E1;border-radius:12px;padding:10px 12px;font:13px "Segoe UI",Arial,sans-serif;outline:none;color:#0F172A;background:#fff}
#rdnfk-panel textarea:focus{border-color:#0F766E;box-shadow:0 0 0 3px rgba(15,118,110,.15)}
#rdnfk-panel .rd-send{flex:0 0 46px;border:none;border-radius:12px;background:linear-gradient(120deg,#0B1F33,#0F766E);color:#fff;font-size:17px;cursor:pointer}
#rdnfk-panel .rd-foot{font-size:10.5px;color:#64748B;text-align:center;padding:0 10px 8px;background:#fff}
#rdnfk-panel .rd-typing span{display:inline-block;width:7px;height:7px;border-radius:50%;background:#94A3B8;margin:0 2px;animation:rdB 1s infinite}
#rdnfk-panel .rd-typing span:nth-child(2){animation-delay:.15s}#rdnfk-panel .rd-typing span:nth-child(3){animation-delay:.3s}
@keyframes rdB{0%,80%,100%{transform:translateY(0);opacity:.5}40%{transform:translateY(-5px);opacity:1}}
@media(max-width:520px){#rdnfk-panel{right:6px;left:6px;bottom:6px;width:auto;height:calc(100vh - 70px)}}
@media(prefers-color-scheme:dark){#rdnfk-panel .rd-body{background:#EEF2F5}}
@media print{#rdnfk-panel{display:none!important}}
`;

  var HTML =
    '<div class="rd-head"><div class="rd-av">RD</div>' +
    '<div><div class="rd-title">RDNFK Chatbot</div><div class="rd-sub"><i></i>Online · answers from this page</div></div>' +
    '<span style="flex:1"></span>' +
    '<button class="rd-x" id="rd-clear" type="button" title="Clear chat" aria-label="Clear chat">🗑</button>' +
    '<button class="rd-x" id="rd-close" type="button" title="Close" aria-label="Close chat">✕</button></div>' +
    '<div class="rd-body" id="rd-body" aria-live="polite"></div>' +
    '<div class="rd-chips" id="rd-chips"></div>' +
    '<div class="rd-in"><label for="rd-q" style="position:absolute;left:-9999px">Ask a question</label>' +
    '<textarea id="rd-q" placeholder="Ask about news, companies, states, RBI rules, MFIN data..."></textarea>' +
    '<button class="rd-send" id="rd-send" type="button" title="Send" aria-label="Send">➤</button></div>' +
    '<div class="rd-foot">RDNFK · Risk Daily News assistant · answers use only the data on this page · Developed by Faiz Khan</div>';

  var SUGGEST = ["Today's summary", "Top critical risks", "About Svatantra", "Svatantra news", "MFIN latest PAR",
                 "Lender-wise share", "Qualifying assets rule", "Model risk management", "Latest RBI rules",
                 "Bihar news", "Climate alerts", "Village news alerts", "Help"];

  var style = document.createElement('style'); style.id = 'rdnfk-style'; style.textContent = CSS; document.head.appendChild(style);
  var panel = document.createElement('div'); panel.id = 'rdnfk-panel';
  panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'RDNFK Chatbot');
  panel.innerHTML = HTML; document.body.appendChild(panel);
  var body = panel.querySelector('#rd-body'), input = panel.querySelector('#rd-q'),
      sendBtn = panel.querySelector('#rd-send'), chipsBox = panel.querySelector('#rd-chips');

  // ---------------- helpers ----------------
  function K() { return window.RDNFK_KB || null; }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function a(u, label) { if (!/^https?:\/\//i.test(u || '')) { return esc(label); }
    return '<a href="' + esc(u) + '" target="_blank" rel="noopener noreferrer">' + esc(label) + '</a>'; }
  function low(s) { return String(s || '').toLowerCase(); }
  var STOP = new Set(('the and for with about what which who are was were show give tell list all latest news today please can you ' +
    'how many much from this that there their does did our its any some get find into have has had will would should could me my').split(' '));
  function toks(q) { return low(q).replace(/[^\p{L}\p{N}%&\-]+/gu, ' ').split(/\s+/)
    .filter(function (w) { return w.length > 2 && !STOP.has(w); }); }
  function sc(text, ts) { var t = low(text), s = 0;
    ts.forEach(function (w) { if (t.indexOf(w) >= 0) { s += w.length > 4 ? 2 : 1; } }); return s; }
  function hasWord(text, w) { var i = text.indexOf(w);
    while (i >= 0) { var b = i === 0 || !/[a-z0-9]/.test(text.charAt(i - 1));
      var e = i + w.length >= text.length || !/[a-z0-9]/.test(text.charAt(i + w.length));
      if (b && e) { return true; } i = text.indexOf(w, i + 1); } return false; }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
  function sign(v) { v = Number(v) || 0; return (v > 0 ? '+' : '') + v.toFixed(2); }
  function fmtCr(v) { if (v == null || isNaN(v)) { return '-'; }
    return v >= 100000 ? '₹' + (v / 100000).toFixed(2) + ' L Cr' : '₹' + Math.round(v).toLocaleString('en-IN') + ' Cr'; }
  function fmtDate(d) { var x = new Date(String(d) + 'T00:00:00'); if (isNaN(x)) { return String(d || ''); }
    return x.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }); }
  function fmtQ(d) { var x = new Date(String(d) + 'T00:00:00'); if (isNaN(x)) { return String(d || ''); }
    return x.toLocaleDateString('en-IN', { month: 'short', year: 'numeric' }); }
  function nv(v, suffix) { return v == null ? '–' : (v + (suffix || '')); }
  function src(ids) { var k = K(), out = [];
    String(ids || '').replace(/S\d+/g, function (id) { var s = k.mfin.sources[id]; if (s) { out.push(a(s[1], id)); } return id; });
    return out.length ? '<div class="rd-meta">Source: ' + out.join(' · ') + '</div>' : ''; }
  function newsLi(n) { return '<li><span class="rd-tag rd-' + esc(n.sev) + '">' + esc(n.sev) + ' ' + n.sc + '</span>' + a(n.u, n.t) +
    '<div class="rd-meta">' + esc(n.s) + ' · ' + esc(n.p) + ' IST · ' + esc(n.cat) + '</div></li>'; }
  function newsList(arr, max) { return arr.length ? '<ul>' + arr.slice(0, max || 5).map(newsLi).join('') + '</ul>' : ''; }
  function localList(arr, max) { return '<ul>' + arr.slice(0, max || 5).map(function (n) {
    return '<li>' + (n.al ? '⚠️ ' : '') + a(n.u, n.t) + '<div class="rd-meta">' + esc(n.lang) + ' · ' + esc(n.th) + ' · ' + esc(n.s) +
      ' · ' + esc(n.p) + ' · ' + a('https://translate.google.com/?sl=auto&tl=en&op=translate&text=' + encodeURIComponent(n.t), 'Translate') +
      '</div></li>'; }).join('') + '</ul>'; }
  function liveList(arr, max) { return '<ul>' + arr.slice(0, max || 6).map(function (n) {
    return '<li>' + a(n.u, n.t) + '<div class="rd-meta">' + esc(n.s) + ' · ' + esc(n.p) + ' IST</div></li>'; }).join('') + '</ul>'; }
  function regLi(r) { var cls = /In force/.test(r.st) ? 'Information' : (r.st === 'Enforcement action' ? 'Critical' : 'Watch');
    return '<li><b>' + a(r.u, r.t) + '</b><br><span class="rd-tag rd-' + cls + '">' + esc(r.st) + '</span>' +
      '<span class="rd-meta">' + esc(fmtDate(r.d)) + ' · ' + esc(r.cat) + ' · ' + esc(r.iss) + '</span>' +
      '<div>' + r.pv.slice(0, 3).map(esc).join('; ') + '</div><div class="rd-meta"><b>Takeaway:</b> ' + esc(r.im) + '</div></li>'; }
  function rulesTable(rows) { return '<table><tr><th>Rule</th><th>Limit</th><th>Basis</th></tr>' + rows.map(function (r) {
    return '<tr><td>' + esc(r[0]) + '</td><td><b>' + esc(r[1]) + '</b></td><td class="rd-meta">' + esc(r[2]) + '</td></tr>'; }).join('') + '</table>'; }

  // ---------------- answers ----------------
  function welcome() { var k = K(), s = k && k.summary;
    var line = s ? '<br>Right now the page has <b>' + s.events + '</b> risk events (<b>' + s.critical + '</b> critical, <b>' + s.high +
      '</b> high) from the last ' + s.window + 'h, ' + k.regs.length + ' RBI regulations and MFIN industry data.' : '';
    return 'Hi 👋 I am <b>RDNFK Chatbot</b>, your Risk Daily News assistant.' + line +
      '<br><br>Ask me about news, companies, states, climate, village news, RBI regulations, MFIN industry numbers or Svatantra. Tap a suggestion below to start.'; }

  function helpText() { return '<b>You can ask things like:</b><ul>' +
    '<li>Today\'s summary · how many critical events</li><li>Top critical / high risks</li>' +
    '<li>Svatantra: <i>About Svatantra</i>, <i>Svatantra management</i>, <i>Svatantra board</i>, <i>Svatantra website</i>, <i>Svatantra news</i></li>' +
    '<li>Company news: <i>CreditAccess</i>, <i>Spandana</i>, <i>Satin</i>...</li>' +
    '<li>State news: <i>Bihar</i>, <i>Rajasthan</i>, <i>Odisha</i>...</li>' +
    '<li>RBI rules: <i>qualifying assets</i>, <i>KFS</i>, <i>model risk management</i>, <i>credit risk</i>, <i>latest RBI rules</i>, <i>old RBI rules</i></li>' +
    '<li>MFIN data: <i>industry GLP</i>, <i>PAR</i>, <i>lender-wise share</i>, <i>borrowers</i>, <i>trend</i>, <i>SIDBI pulse</i></li>' +
    '<li>Climate alerts · village news in Hindi / Tamil... · live headlines · stock prices</li></ul>' +
    '<div class="rd-meta">Answers use only the data loaded on this page. Always open the source link before acting.</div>'; }

  function summaryAns() { var k = K(), s = k.summary;
    return '<b>Page snapshot</b> <span class="rd-meta">(loaded ' + esc(s.loaded) + ', last ' + s.window + 'h)</span>' +
      '<table><tr><th>Item</th><th>Count</th></tr>' +
      [['Distinct risk events', s.events], ['Critical', s.critical], ['High', s.high], ['Regulatory', s.regulatory],
       ['Climate', s.climate], ['Village / local stories', s.local], ['Live headlines', s.live],
       ['Companies mentioned', s.companies], ['States mentioned', s.states]]
        .map(function (r) { return '<tr><td>' + r[0] + '</td><td><b>' + r[1] + '</b></td></tr>'; }).join('') + '</table>' +
      (k.news.length ? '<b>Top 3 by risk score</b>' + newsList(k.news, 3) : ''); }

  function sevAns(ql) { var k = K(); var only = /critical/.test(ql) && !/high/.test(ql);
    var items = k.news.filter(function (n) { return only ? n.sev === 'Critical' : (n.sev === 'Critical' || n.sev === 'High'); });
    return '<b>' + (only ? 'Critical' : 'Critical & high') + ' risk events</b> — ' + items.length + ' found.' +
      (items.length ? newsList(items, 6) : '<br>None in the current data ✅'); }

  function findCompany(ql) { var k = K();
    for (var i = 0; i < k.companies.length; i++) { var c = k.companies[i];
      for (var j = 0; j < c.al.length; j++) { if (hasWord(ql, c.al[j])) { return c; } } } return null; }

  function companyAns(c) { var k = K();
    var items = k.news.filter(function (n) { return n.co.indexOf(c.n) >= 0; });
    var hi = items.filter(function (n) { return n.sev === 'Critical' || n.sev === 'High'; }).length;
    var out = '<b>' + esc(c.n) + '</b> — ' + plural(items.length, 'story', 'stories') + ' in the last ' + k.summary.window + 'h' +
      (items.length ? ' (' + hi + ' critical/high).' : '.');
    if (c.mk) { var m = k.market.filter(function (r) { return r.n === c.mk; })[0];
      if (m) { out += '<div class="rd-meta" style="margin-top:4px">📈 Market: LTP ₹' + m.ltp.toLocaleString('en-IN') + ' · day ' + sign(m.chg) +
        '% · 5D ' + sign(m.d5) + '% · ' + esc(m.al) + ' (Yahoo Finance, delayed)</div>'; } }
    out += items.length ? newsList(items, 5) : '<br>No story mentions this company in the current data. Check Company Watch after the next refresh.';
    return out; }

  function findState(ql) { var k = K();
    for (var i = 0; i < k.states.length; i++) { var s = k.states[i];
      for (var j = 0; j < s.al.length; j++) { if (hasWord(ql, s.al[j])) { return s.n; } } } return null; }

  function stateAns(s) { var k = K();
    var items = k.news.filter(function (n) { return n.stt.indexOf(s) >= 0; });
    var loc = k.local.filter(function (n) { return n.stt.indexOf(s) >= 0; });
    var stress = (k.mfin.states || []).filter(function (r) { return r.State === s; })[0];
    var out = '<b>' + esc(s) + '</b> — ' + plural(items.length, 'risk story', 'risk stories') + ' and ' +
      plural(loc.length, 'local-language story', 'local-language stories') + ' on this page.';
    if (stress) { out += '<div class="rd-meta" style="margin-top:4px">📊 MFIN: PAR 31-180 at <b>' + esc(stress['PAR 31-180 % (Sep-2026)']) +
      '%</b> (Sep-2026) — ' + esc(stress.Comment) + '</div>' + src(stress.Source); }
    if (items.length) { out += newsList(items, 5); }
    if (loc.length) { out += '<b>Local news</b>' + localList(loc, 3); }
    if (!items.length && !loc.length) { out += '<br>No story mentions this state right now.'; }
    return out; }

  function mfinAns(ql) { var k = K(), M = k.mfin, m = M.latest;
    var head = '<div class="rd-meta">' + esc(m.edition) + ' · data as on ' + esc(m.as_of) + ' · released ' + esc(m.released) + '</div>';
    if (/sidbi|pulse|equifax/.test(ql)) { var p = M.sidbi;
      return '<b>SIDBI ' + esc(p.edition) + '</b> <span class="rd-meta">(' + esc(p.as_of) + ')</span><table><tr><th>Metric</th><th>Value</th></tr>' +
        '<tr><td>Portfolio outstanding</td><td><b>' + esc(p.pos) + '</b> ' + esc(p.pos_note) + '</td></tr>' +
        '<tr><td>Active borrowers</td><td><b>' + esc(p.borrowers) + '</b></td></tr>' +
        '<tr><td>Disbursement (qtr)</td><td><b>' + esc(p.disb) + '</b> ' + esc(p.disb_note) + '</td></tr>' +
        '<tr><td>30+ DPD</td><td><b>' + esc(p.dpd30) + '</b> ' + esc(p.dpd30_note) + '</td></tr></table>' +
        '<div class="rd-meta">SIDBI uses Equifax data; MFIN uses CRIF — compare direction, not exact levels.</div>' + src('S6'); }
    if (/lender|share|nbfc-?mfi|\bsfb|small finance|\bbanks?\b|\bnbfcs?\b/.test(ql)) {
      return '<b>Lender-wise microfinance portfolio</b>' + head + '<table><tr><th>Lender</th><th>Portfolio</th><th>Share</th><th>YoY</th><th>PAR 31-180</th></tr>' +
        M.lenders.map(function (r) { return '<tr><td>' + esc(r['Lender type']) + '</td><td>' + fmtCr(r['Portfolio (₹ Cr)']) + '</td><td>' + nv(r['Share %'], '%') +
          '</td><td>' + (r['YoY %'] == null ? '–' : (r['YoY %'] > 0 ? '+' : '') + r['YoY %'] + '%') + '</td><td>' + nv(r['PAR 31-180 %'], '%') + '</td></tr>'; }).join('') +
        '</table><div class="rd-meta">Some values are derived from published shares (see MFIN tab notes).</div>' + src('S3 S4'); }
    if (/\bpar\b|par ?31|par ?180|delinquen|overdue|asset quality|\bnpa|stress|\bdpd/.test(ql)) {
      var top = (M.states || []).map(function (r) { return esc(r.State) + ' ' + r['PAR 31-180 % (Sep-2026)'] + '%'; }).join(', ');
      return '<b>Industry asset quality</b>' + head + '<ul>' +
        '<li>PAR 31-180: <b>' + m.par_31_180 + '%</b> vs ' + m.par_31_180_prev + '% a year ago (peak ~6.5% in Dec-2024)</li>' +
        '<li>PAR 180+: <b>' + fmtCr(m.par_180_cr) + '</b> (~' + m.par_180_share + '% of GLP) — legacy stress stock</li>' +
        '<li>Highest-stress top states: ' + top + '</li></ul>' + src('S3 S4'); }
    if (/borrower|customer|account|active loan|unique/.test(ql)) {
      return '<b>Borrowers & loans</b>' + head + '<ul><li>Unique borrowers: <b>' + m.borrowers_cr + ' Cr</b> vs ' + m.borrowers_prev_cr + ' Cr a year ago</li>' +
        '<li>Active loans: <b>' + m.accounts_cr + ' Cr</b> vs ' + m.accounts_prev_cr + ' Cr a year ago</li></ul>' +
        '<div class="rd-meta">Guardrails (max 3 lenders, ₹2 lakh cap) are concentrating lending on existing borrowers.</div>' + src('S3 S4'); }
    if (/disburs/.test(ql)) {
      return '<b>Disbursement</b>' + head + '<ul><li>Quarter disbursement: <b>' + fmtCr(m.disb_cr) + '</b> (YoY ' + sign(m.disb_yoy) + '%)</li></ul>' + src('S3 S4'); }
    if (/funding|borrowing|debt|bank loan/.test(ql)) {
      return '<b>NBFC-MFI funding</b>' + head + '<ul><li>Funding received in the quarter: <b>' + fmtCr(m.nbfcmfi_funding_cr) + '</b> (YoY ' + sign(m.funding_yoy) + '%)</li>' +
        '<li>Share from banks: <b>' + m.bank_share_of_funding + '%</b></li></ul>' + src('S3 S4'); }
    if (/trend|peak|history|quarter|cycle|over time/.test(ql)) {
      return '<b>Industry trend</b> <span class="rd-meta">(published points only; – = not published)</span><table><tr><th>Quarter</th><th>GLP</th><th>PAR 31-180</th><th>Borrowers</th></tr>' +
        M.trend.map(function (r) { return '<tr><td>' + fmtQ(r['Quarter end']) + '</td><td>' + (r['GLP (₹ Cr)'] == null ? '–' : fmtCr(r['GLP (₹ Cr)'])) + '</td><td>' +
          nv(r['PAR 31-180 %'], '%') + '</td><td>' + nv(r['Unique borrowers (Cr)'], ' Cr') + '</td></tr>'; }).join('') + '</table>' + src('S2 S3 S5 S7 S8'); }
    if (/state|geograph|region|district|concentration/.test(ql)) {
      return '<b>Geography</b><ul>' + (M.geo || []).map(function (g) { return '<li><b>' + esc(g[0]) + ':</b> ' + esc(g[1]) + ' ' + src(g[2]).replace('<div class="rd-meta">', '<span class="rd-meta">').replace('</div>', '</span>') + '</li>'; }).join('') + '</ul>'; }
    var fall = ((m.peak_glp_cr - m.glp_cr) / m.peak_glp_cr * 100).toFixed(1);
    return '<b>Microfinance industry — latest (MFIN MicroMeter)</b>' + head + '<table><tr><th>Metric</th><th>Value</th></tr>' +
      '<tr><td>Gross loan portfolio</td><td><b>' + fmtCr(m.glp_cr) + '</b> (YoY ' + sign(m.glp_yoy) + '%, QoQ ' + sign(m.glp_qoq) + '%)</td></tr>' +
      '<tr><td>Below peak (' + esc(m.peak_label) + ')</td><td>' + fall + '% (derived)</td></tr>' +
      '<tr><td>Disbursement (qtr)</td><td>' + fmtCr(m.disb_cr) + ' (YoY ' + sign(m.disb_yoy) + '%)</td></tr>' +
      '<tr><td>PAR 31-180</td><td><b>' + m.par_31_180 + '%</b> (yr ago ' + m.par_31_180_prev + '%)</td></tr>' +
      '<tr><td>PAR 180+</td><td>' + fmtCr(m.par_180_cr) + '</td></tr>' +
      '<tr><td>Unique borrowers</td><td>' + m.borrowers_cr + ' Cr (yr ago ' + m.borrowers_prev_cr + ' Cr)</td></tr></table>' +
      '<div class="rd-meta">Ask for <i>lender-wise share</i>, <i>PAR</i>, <i>trend</i>, <i>geography</i> or <i>SIDBI pulse</i>.</div>' + src('S3 S4 S5'); }

  var REG_GENERIC = new Set(['rbi', 'regulation', 'regulations', 'regulatory', 'circular', 'circulars', 'direction', 'directions',
    'guideline', 'guidelines', 'rule', 'rules', 'master', 'latest', 'new', 'recent', 'current', 'old', 'legacy', 'law', 'laws',
    'applicable', 'force', 'update', 'updates', 'list', 'limit', 'limits', 'microfinance', 'nbfc', 'nbfcs']);

  function regAns(ql, ts) { var k = K();
    var regs = k.regs.slice().sort(function (x, y) { return x.d < y.d ? 1 : -1; });
    var spec = ts.filter(function (w) { return !REG_GENERIC.has(w); });
    var rules = spec.length ? k.rules.filter(function (r) { return sc(r[0] + ' ' + r[2], spec) >= 2; }) : [];
    var scored = regs.map(function (r) { return { r: r, s: sc(r.t + ' ' + r.pv.join(' ') + ' ' + r.im + ' ' + r.cat + ' ' + r.ref + ' ' + r.ap, spec) }; })
      .filter(function (x) { return x.s > 0; }).sort(function (x, y) { return y.s - x.s; });
    var out = '';
    if (rules.length) { out += '<b>Key rule' + (rules.length > 1 ? 's' : '') + '</b>' + rulesTable(rules); }
    if (scored.length) { out += '<b>Relevant regulations</b><ul>' + scored.slice(0, 3).map(function (x) { return regLi(x.r); }).join('') + '</ul>'; }
    else if (/\bold\b|legacy|histor|earlier|previous|before 2022/.test(ql)) {
      var old = regs.filter(function (r) { return r.d < '2022-01-01'; });
      out += '<b>Legacy regulations (before 2022)</b> — ' + old.length + ' in the library<ul>' + old.slice(0, 6).map(regLi).join('') + '</ul>'; }
    else if (/latest|new|recent|update/.test(ql)) {
      out += '<b>Latest regulations in the library</b><ul>' + regs.slice(0, 4).map(regLi).join('') + '</ul>'; }
    else if (/in force|current|applicable|today/.test(ql)) {
      var live = regs.filter(function (r) { return /In force/.test(r.st); });
      out += '<b>' + live.length + ' regulations in force</b><ul>' + live.map(function (r) { return '<li>' + a(r.u, r.t) + ' <span class="rd-meta">' + esc(fmtDate(r.d)) + '</span></li>'; }).join('') + '</ul>'; }
    else if (!rules.length) { out += '<b>Current microfinance rulebook — key limits</b>' + rulesTable(k.rules) +
      '<div class="rd-meta">Ask about a topic (e.g. KFS, fraud, qualifying assets, digital lending) for detail.</div>'; }
    if (/news|today|announce|press/.test(ql)) { var rn = k.news.filter(function (n) { return n.reg; });
      if (rn.length) { out += '<b>Regulatory news on the page</b>' + newsList(rn, 4); } }
    return out + '<div class="rd-meta" style="margin-top:6px">Full list: 📜 RBI Regulations Library tab. Verify on rbi.org.in before acting.</div>'; }

  var LANGS = ['hindi', 'marathi', 'tamil', 'telugu', 'kannada', 'bengali', 'odia', 'gujarati', 'malayalam', 'punjabi'];
  function localAns(ql) { var k = K(), items = k.local;
    var lang = LANGS.filter(function (l) { return ql.indexOf(l) >= 0; })[0];
    if (lang) { items = items.filter(function (n) { return low(n.lang) === lang; }); }
    if (/alert|harass|suicide|threat|death/.test(ql)) { items = items.filter(function (n) { return n.al; }); }
    if (/flood|rain/.test(ql)) { items = items.filter(function (n) { return /flood|rain/i.test(n.th); }); }
    if (/farmer|crop/.test(ql)) { items = items.filter(function (n) { return /farmer|crop/i.test(n.th); }); }
    if (/recovery|harass|loan/.test(ql) && !/alert/.test(ql)) { items = items.filter(function (n) { return /recovery|microfinance/i.test(n.th); }); }
    return '<b>Village & local-language news</b> — ' + plural(items.length, 'matching story', 'matching stories') + (lang ? ' (' + lang + ')' : '') + '.' +
      (items.length ? localList(items, 6) : '<br>Nothing matches right now.'); }

  function climateAns(ts) { var k = K();
    var items = k.news.filter(function (n) { return n.st === 'Climate Risk'; });
    var spec = ts.filter(function (w) { return ['climate', 'alert', 'alerts', 'risk', 'weather'].indexOf(w) < 0; });
    if (spec.length) { var hit = items.filter(function (n) { return sc(n.t + ' ' + n.cat + ' ' + n.stt.join(' '), spec) > 0; }); if (hit.length) { items = hit; } }
    return '<b>Climate risk</b> — ' + plural(items.length, 'event', 'events') + '.' + (items.length ? newsList(items, 6) : '<br>No climate events in the current data.'); }

  function liveAns(ts) { var k = K(), items = k.live;
    var spec = ts.filter(function (w) { return ['live', 'headline', 'headlines', 'channel', 'channels', 'breaking'].indexOf(w) < 0; });
    if (spec.length) { items = items.filter(function (n) { return sc(n.t, spec) > 0; }); }
    return '<b>Latest India headlines</b> — ' + items.length + ' found.' + (items.length ? liveList(items, 6) : ''); }

  function marketAns() { var k = K();
    if (!k.market.length) { return 'The market feed is unavailable right now.'; }
    return '<b>Market watch</b> <span class="rd-meta">(Yahoo Finance, delayed)</span><table><tr><th>Name</th><th>LTP</th><th>Day %</th><th>5D %</th></tr>' +
      k.market.map(function (r) { return '<tr><td>' + esc(r.n) + '</td><td>' + r.ltp.toLocaleString('en-IN') + '</td><td>' + sign(r.chg) + '</td><td>' + sign(r.d5) + '</td></tr>'; }).join('') + '</table>'; }

  function sourcesAns() { var k = K();
    return '<b>Data sources behind this page</b><ul><li>Risk news: Google News India, Economic Times, Business Standard, Moneycontrol, Financial Express, RBI RSS</li>' +
      '<li>Village news: Google News in 10 Indian languages</li><li>Live headlines: NDTV, India Today, Aaj Tak, TOI, HT, The Hindu and more</li>' +
      '<li>Market: Yahoo Finance (delayed)</li><li>RBI library: rbi.org.in and public sources (link on every item)</li>' +
      '<li>MFIN tab:<br>' + Object.keys(k.mfin.sources).map(function (id) { var s = k.mfin.sources[id]; return a(s[1], id + ' — ' + s[0]); }).join('<br>') + '</li></ul>'; }

  function searchAll(ts, q) { var k = K();
    if (!ts.length) { return 'I did not catch a topic. ' + helpText(); }
    function rank(arr, textOf) { return arr.map(function (x) { return { x: x, s: sc(textOf(x), ts) }; })
      .filter(function (y) { return y.s > 0; }).sort(function (p, r) { return r.s - p.s; }).map(function (y) { return y.x; }); }
    var n = rank(k.news, function (x) { return x.t + ' ' + x.cat + ' ' + x.co.join(' ') + ' ' + x.stt.join(' ') + ' ' + x.s; });
    var r = rank(k.regs, function (x) { return x.t + ' ' + x.pv.join(' ') + ' ' + x.im + ' ' + x.cat; });
    var l = rank(k.local, function (x) { return x.t + ' ' + x.th + ' ' + x.lang; });
    var v = rank(k.live, function (x) { return x.t; });
    if (!n.length && !r.length && !l.length && !v.length) {
      return 'I could not find anything on "<b>' + esc(q) + '</b>" in this page\'s data. Try a company, state, RBI topic or MFIN metric — or type <b>help</b>.'; }
    var out = '<b>Results for "' + esc(q) + '"</b>';
    if (n.length) { out += '<br><b>Risk news</b>' + newsList(n, 4); }
    if (r.length) { out += '<b>Regulations</b><ul>' + r.slice(0, 2).map(regLi).join('') + '</ul>'; }
    if (l.length) { out += '<b>Local news</b>' + localList(l, 2); }
    if (v.length) { out += '<b>Headlines</b>' + liveList(v, 2); }
    return out; }

  // ---------------- RDNFK full form + Svatantra profile ----------------
  function fullFormAns() {
    return '<b>RDNFK</b> stands for <b>Risk Daily News Faiz Khan</b>.';
  }

  function svatList(rows, cols) {
    return '<table><tr>' + cols.map(function (c) { return '<th>' + esc(c) + '</th>'; }).join('') + '</tr>' +
      rows.map(function (r) { return '<tr>' + r.map(function (v, i) {
        return '<td>' + (i === 0 ? '<b>' + esc(v) + '</b>' : esc(v)) + '</td>'; }).join('') + '</tr>'; }).join('') + '</table>';
  }

  function svatAns(ql) {
    var k = K(), p = k.svat;
    if (!p) { return 'Svatantra profile is not loaded. Please add SVATANTRA_PROFILE to the chatbot file.'; }
    var site = a(p.website, 'Official website ↗');
    if (/management|leader|ceo|\bmd\b|cfo|cro|team|head|who runs|founder|chair/.test(ql)) {
      return '<b>' + esc(p.name) + ' — Management</b>' +
        (p.management.length ? svatList(p.management, ['Name', 'Role']) : '<br>Management list not added yet.') +
        (p.board.length ? '<b>Board of Directors</b>' + svatList(p.board, ['Name', 'Role']) : '') +
        '<div class="rd-meta">Source: ' + site + ' (profile updated ' + esc(p.updated) + ')</div>';
    }
    if (/board|director/.test(ql)) {
      return '<b>' + esc(p.name) + ' — Board of Directors</b>' +
        (p.board.length ? svatList(p.board, ['Name', 'Role']) : '<br>Board list not added yet.') +
        '<div class="rd-meta">Source: ' + site + '</div>';
    }
    if (/aum|portfolio|branch|customer|client|employee|state|scale|size|presence/.test(ql) && p.scale.length) {
      return '<b>' + esc(p.name) + ' — Scale</b>' + svatList(p.scale, ['Metric', 'Value', 'As of']) +
        '<div class="rd-meta">Source: ' + site + '</div>';
    }
    if (/rating|crisil|icra|care|india ratings/.test(ql) && p.ratings.length) {
      return '<b>' + esc(p.name) + ' — Credit ratings</b>' + svatList(p.ratings, ['Agency', 'Rating', 'As of']) +
        '<div class="rd-meta">Source: ' + site + '</div>';
    }
    if (/website|link|contact|url/.test(ql)) {
      return '<b>' + esc(p.name) + ' — Links</b><ul>' + p.links.map(function (l) { return '<li>' + a(l[1], l[0]) + '</li>'; }).join('') + '</ul>';
    }
    var news = k.news.filter(function (n) { return n.co.indexOf('Svatantra Microfin') >= 0; });
    var out = '<b>' + esc(p.name) + '</b><br>' + esc(p.about) + svatList(p.facts, ['Item', 'Details']);
    if (p.management.length) { out += '<b>Management</b>' + svatList(p.management.slice(0, 6), ['Name', 'Role']); }
    if (p.scale.length) { out += '<b>Scale</b>' + svatList(p.scale, ['Metric', 'Value', 'As of']); }
    if (p.products.length) { out += '<b>Products:</b> ' + p.products.map(esc).join(', ') + '<br>'; }
    out += '<b>In the news (last ' + k.summary.window + 'h):</b> ' + plural(news.length, 'story', 'stories') +
      (news.length ? newsList(news, 3) : '<br>');
    out += '<div class="rd-meta">Source: ' + site + ' · ask “Svatantra management”, “Svatantra board”, “Svatantra website” or “Svatantra news”.</div>';
    return out;
  }

  // ---------------- router ----------------
  function answer(q) { var k = K(); var ql = low(q).trim(); var ts = toks(q);
    if (!k) { return 'The page data is still loading. Please try again in a few seconds.'; }
    if (!ql || /^(hi+|hello|hey|namaste|good (morning|afternoon|evening))\b/.test(ql)) { return welcome(); }
    if (/\b(help|what can you|how to use|commands?)\b/.test(ql)) { return helpText(); }
    if (/rdnfk|full ?form|stands? for|your name|who are you|who made you|who built you|who developed/.test(ql)) { return fullFormAns(); }
    if (/svatantra|svatantr|swatantra/.test(ql) && !/\b(news|latest|today|headline|stock|price)\b/.test(ql)) { return svatAns(ql); }
    if (/\b(our company|my company|about company)\b/.test(ql)) { return svatAns(ql); }
    var c = findCompany(ql); if (c) { return companyAns(c); }
    var s = findState(ql); if (s) { return stateAns(s); }
    if (/\b(mfin|micrometer|industry|glp|gross loan|sidbi|pulse|lender[- ]?(type|wise|mix)|market share|nbfc-?mfi share|sfb share|unique borrowers?|active loans?|par ?31|par ?180|par|delinquen|disburs)/.test(ql)
        && !/\b(rbi|circular|direction)/.test(ql)) { return mfinAns(ql); }
    if (/\b(rbi|regulat|circular|direction|guideline|guidance|master|qualifying|kfs|key fact|penal|kyc|fraud risk|digital lending|sbr|scale based|guardrail|ombudsman|household income|indebted|pricing|interest cap|prepayment|repayment|lenders per|compliance|law|ordinance|risk management|model risk|mrm|credit risk|outsourcing|it governance|climate risk disclosure|free-ai|ai model)/.test(ql)) { return regAns(ql, ts); }
    if (/\b(critical|high risk|high-risk|top risk|priority|escalat|severe|urgent)/.test(ql)) { return sevAns(ql); }
    if (/\b(village|local|regional|hindi|marathi|tamil|telugu|kannada|bengali|odia|gujarati|malayalam|punjabi|language|harass|suicide)/.test(ql)) { return localAns(ql); }
    if (/\b(climate|flood|rain|cyclone|heat|drought|weather|monsoon|imd|landslide|crop)/.test(ql)) { return climateAns(ts); }
    if (/\b(live|tv|channel|headline|breaking)/.test(ql)) { return liveAns(ts); }
    if (/\b(stock|share price|market|nifty|ltp|price)\b/.test(ql)) { return marketAns(); }
    if (/\b(summary|overview|brief|status|dashboard|how many|count|total|snapshot)\b/.test(ql)) { return summaryAns(); }
    if (/\b(source|sources|data from)\b/.test(ql)) { return sourcesAns(); }
    return searchAll(ts, q); }

  // ---------------- chat UI ----------------
  var log = [];
  try { log = JSON.parse(sessionStorage.getItem(STORE) || '[]') || []; } catch (e) { log = []; }
  function save() { try { sessionStorage.setItem(STORE, JSON.stringify(log.slice(-60))); } catch (e) {} }
  function nowTime() { return new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' }); }
  function bubble(role, h, t) { var row = document.createElement('div'); row.className = 'rd-msg ' + role;
    row.innerHTML = '<div class="rd-b">' + h + '<div class="rd-time">' + esc(t) + '</div></div>';
    body.appendChild(row); body.scrollTop = body.scrollHeight; }
  function add(role, h) { var t = nowTime(); log.push({ r: role, h: h, t: t }); save(); bubble(role, h, t); }
  function renderHistory() { body.innerHTML = ''; if (!log.length) { add('b', welcome()); return; }
    log.forEach(function (m) { bubble(m.r, m.h, m.t); }); }

  var busy = false;
  function ask(q) { q = String(q || '').trim(); if (!q || busy) { return; } busy = true;
    add('u', esc(q)); input.value = '';
    var typing = document.createElement('div'); typing.className = 'rd-msg b';
    typing.innerHTML = '<div class="rd-b rd-typing"><span></span><span></span><span></span></div>';
    body.appendChild(typing); body.scrollTop = body.scrollHeight;
    setTimeout(function () { if (typing.parentNode) { typing.parentNode.removeChild(typing); }
      var out; try { out = answer(q); } catch (e) { out = 'Sorry, I could not process that. Please rephrase or type <b>help</b>.'; }
      add('b', out); busy = false; input.focus(); }, 450); }

  SUGGEST.forEach(function (label) { var b = document.createElement('button'); b.type = 'button'; b.className = 'rd-chip';
    b.textContent = label; b.addEventListener('click', function () { ask(label); }); chipsBox.appendChild(b); });

  function openChat() { panel.classList.add('open'); try { sessionStorage.setItem(OPEN, '1'); } catch (e) {}
    body.scrollTop = body.scrollHeight; setTimeout(function () { input.focus(); }, 60); }
  function closeChat() { panel.classList.remove('open'); try { sessionStorage.setItem(OPEN, '0'); } catch (e) {} }
  window.RDNFK_open = function () { if (panel.classList.contains('open')) { closeChat(); } else { openChat(); } };
  window.RDNFK_answer = answer;

  panel.querySelector('#rd-close').addEventListener('click', closeChat);
  panel.querySelector('#rd-clear').addEventListener('click', function () { log = []; save(); renderHistory(); });
  sendBtn.addEventListener('click', function () { ask(input.value); });
  input.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(input.value); } });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && panel.classList.contains('open')) { closeChat(); } });

  renderHistory();
  try { if (sessionStorage.getItem(OPEN) === '1') { openChat(); } } catch (e) {}
})();
"""


def install_chatbot(**kb_args: Any) -> None:
    """Push the page data + chat engine into the main Streamlit page (zero-height component)."""
    kb_json = json.dumps(build_chat_kb(**kb_args), ensure_ascii=False, default=str).replace("</", "<\\/")
    engine_js = json.dumps(CHAT_ENGINE_JS, ensure_ascii=False).replace("</", "<\\/")
    components.html(
        "<script>(function(){var P;try{P=window.parent.document;}catch(e){return;}"
        "var KB=" + kb_json + ";"
        "var old=P.getElementById('rdnfk-kb');if(old){old.parentNode.removeChild(old);}"
        "var k=P.createElement('script');k.id='rdnfk-kb';"
        "k.textContent='window.RDNFK_KB='+JSON.stringify(KB)+';';P.head.appendChild(k);"
        "if(!P.defaultView.RDNFK_installed){var e=P.createElement('script');e.id='rdnfk-engine';"
        "e.textContent=" + engine_js + ";P.head.appendChild(e);}"
        "})();</script>",
        height=0,
    )
