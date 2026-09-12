#!/usr/bin/env python3
"""Read-only web dashboard for frozen v3.8 forward-paper trading.

No exchange credentials and no order placement. The dashboard reconstructs a
1000-USDT shadow account from forward_trades.csv while ignoring the actual VST /
exchange account equity. It also renders append-only decision traces.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
TRADES = ROOT / "forward_paper/v1/forward_trades.csv"
DECISIONS = ROOT / "forward_paper/v1/decisions.jsonl"
GATE = ROOT / "forward_paper/v1/gate_status.json"
CONFIG = ROOT / "forward_paper/v1/shadow_config.json"
PLAN = ROOT / "research_specs/v38_validation_plan.json"


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def truthy(x):
    return str(x).strip().lower() in {"1", "true", "yes", "y"}


def parse_dt(x):
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def read_csv(path):
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    except Exception:
        return []


def read_jsonl(path):
    out = []
    if not path.exists():
        return out
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except Exception:
        pass
    return out


def pf(vals):
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x < 0)
    return gp / gl if gl > 0 else (None if gp <= 0 else 999.0)


def max_dd(vals):
    eq = peak = dd = 0.0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def snapshot():
    cfg = read_json(CONFIG, {
        "starting_equity_usdt": 1000.0,
        "full_risk_pct": 0.01,
        "fixed_full_risk_usdt": 10.0,
        "accounting_mode": "fixed_reference_risk",
    })
    plan = read_json(PLAN, {})
    gate = read_json(GATE, {})
    trades = read_csv(TRADES)
    decisions = read_jsonl(DECISIONS)

    freeze = parse_dt(plan.get("forward_paper_freeze_date_utc"))
    eligible = []
    for r in trades:
        st = parse_dt(r.get("signal_time_utc"))
        if freeze and st and st < freeze:
            continue
        eligible.append(r)
    eligible.sort(key=lambda r: r.get("signal_time_utc", ""))
    decisions.sort(key=lambda r: r.get("signal_time_utc", ""), reverse=True)

    start_eq = f(cfg.get("starting_equity_usdt"), 1000.0) or 1000.0
    fixed_risk = f(cfg.get("fixed_full_risk_usdt"), start_eq * 0.01) or (start_eq * 0.01)
    risk_pct = f(cfg.get("full_risk_pct"), 0.01) or 0.01

    fixed_eq = start_eq
    comp_eq = start_eq
    curve = [{"t": plan.get("forward_paper_freeze_date_utc"), "fixed": fixed_eq, "compounded": comp_eq}]
    closed = []
    open_rows = []
    for r in eligible:
        status = str(r.get("status", "")).upper()
        nr = f(r.get("net_r"))
        if status == "CLOSED" and nr is not None:
            pnl_fixed = nr * fixed_risk
            pnl_comp = nr * (comp_eq * risk_pct)
            fixed_eq += pnl_fixed
            comp_eq += pnl_comp
            rr = dict(r)
            rr["allocated_net_r"] = nr
            rw = f(r.get("risk_weight_r"), 0.0) or 0.0
            rr["raw_net_r_est"] = (nr / rw) if rw > 0 else None
            rr["shadow_pnl_usdt"] = pnl_fixed
            rr["shadow_equity_after_usdt"] = fixed_eq
            closed.append(rr)
            curve.append({"t": r.get("exit_time_utc") or r.get("signal_time_utc"), "fixed": fixed_eq, "compounded": comp_eq})
        elif status in {"OPEN", "PENDING", "FILLED"}:
            open_rows.append(r)

    vals = [f(r.get("net_r"), 0.0) or 0.0 for r in closed]
    tier_counts = {}
    for r in eligible:
        k = r.get("regime_tier") or "UNKNOWN"
        tier_counts[k] = tier_counts.get(k, 0) + 1

    summary = {
        "starting_equity_usdt": start_eq,
        "fixed_full_risk_usdt": fixed_risk,
        "fixed_equity_usdt": fixed_eq,
        "compounded_reference_equity_usdt": comp_eq,
        "fixed_return_pct": (fixed_eq / start_eq - 1.0) * 100.0,
        "closed_trades": len(closed),
        "open_trades": len(open_rows),
        "total_forward_rows": len(eligible),
        "decision_events": len(decisions),
        "win_rate": (sum(x > 0 for x in vals) / len(vals)) if vals else None,
        "pf": pf(vals),
        "avg_allocated_r": (sum(vals) / len(vals)) if vals else None,
        "sum_allocated_r": sum(vals),
        "max_dd_allocated_r": max_dd(vals),
        "max_dd_usdt": max_dd(vals) * fixed_risk,
        "tier_counts": tier_counts,
        "exchange_equity_used_for_sizing": False,
        "research_only": True,
    }
    return {
        "summary": summary,
        "curve": curve,
        "trades": list(reversed(eligible)),
        "closed": list(reversed(closed)),
        "open": list(reversed(open_rows)),
        "decisions": decisions[:500],
        "gate": gate,
        "config": cfg,
        "plan": plan,
    }


HTML = r'''<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>v3.8 Forward Paper</title>
<style>
:root{--bg:#0b0e13;--card:#121722;--line:#242b38;--fg:#edf1f7;--muted:#8f9bad;--good:#55d68b;--bad:#ff7272;--warn:#f1c96b;--blue:#7ab8ff}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}.wrap{max-width:1500px;margin:auto;padding:20px}.top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:18px}.title{font-size:24px;font-weight:750}.sub{color:var(--muted);margin-top:5px}.pill{border:1px solid var(--line);border-radius:999px;padding:7px 11px;color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}.k{color:var(--muted);font-size:12px}.v{font-size:22px;font-weight:720;margin-top:5px}.section{margin-top:14px}.two{display:grid;grid-template-columns:1.15fr .85fr;gap:12px}canvas{width:100%;height:260px}.tabs{display:flex;gap:8px;margin:14px 0 8px}.tab{cursor:pointer;border:1px solid var(--line);border-radius:9px;padding:8px 11px;color:var(--muted)}.tab.on{color:var(--fg);background:var(--card)}table{width:100%;border-collapse:collapse;font-size:12px}th,td{padding:9px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}th{color:var(--muted);font-weight:600;position:sticky;top:0;background:var(--card)}tr.click{cursor:pointer}tr.click:hover{background:#171d29}.scroll{overflow:auto;max-height:560px}.good{color:var(--good)}.bad{color:var(--bad)}.warn{color:var(--warn)}.muted{color:var(--muted)}pre{white-space:pre-wrap;word-break:break-word;margin:0;font-size:12px;color:#ccd5e2}.drawer{position:fixed;right:0;top:0;width:min(560px,92vw);height:100vh;background:#0f141d;border-left:1px solid var(--line);padding:18px;overflow:auto;transform:translateX(105%);transition:.18s;z-index:10}.drawer.on{transform:none}.x{float:right;cursor:pointer;font-size:22px}.reason{display:inline-block;margin:3px;padding:4px 7px;border-radius:7px;background:#1c2431;color:#cbd5e1}.progress{height:8px;background:#202734;border-radius:20px;overflow:hidden}.progress>i{display:block;height:100%;background:var(--blue)}@media(max-width:1000px){.grid{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}.wrap{padding:12px}}
</style></head><body><div class="wrap">
<div class="top"><div><div class="title">Structure v3.8 · Forward Paper</div><div class="sub">Frozen strategy · 1000U isolated shadow book · exchange/VST equity ignored</div></div><div class="pill" id="refresh">更新中…</div></div>
<div class="grid" id="cards"></div>
<div class="two section"><div class="card"><div class="k">1000U SHADOW EQUITY</div><canvas id="chart"></canvas></div><div class="card"><div class="k">FORWARD GATE</div><div id="gateMini" style="margin-top:12px"></div></div></div>
<div class="tabs"><div class="tab on" data-t="trades">交易</div><div class="tab" data-t="decisions">決策紀錄</div><div class="tab" data-t="gate">Gate 詳情</div></div>
<div class="card"><div id="trades" class="pane scroll"></div><div id="decisions" class="pane scroll" style="display:none"></div><div id="gate" class="pane" style="display:none"></div></div>
</div><div id="drawer" class="drawer"><span class="x" onclick="drawer(false)">×</span><h3 id="dtitle"></h3><div id="dbody"></div></div>
<script>
let DATA=null; const n=(x,d=2)=>x==null?'—':Number(x).toFixed(d); const pct=x=>x==null?'—':(100*x).toFixed(1)+'%';
function esc(s){return String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[m]))}
function cls(x){return x>0?'good':x<0?'bad':'muted'}
function cards(s){const items=[['Shadow Equity','$'+n(s.fixed_equity_usdt,2)],['P/L',n(s.fixed_return_pct,2)+'%'],['Closed',s.closed_trades],['PF',n(s.pf,3)],['Avg allocated R',n(s.avg_allocated_r,4)+'R'],['Max DD','$'+n(s.max_dd_usdt,2)]];document.querySelector('#cards').innerHTML=items.map(x=>`<div class=card><div class=k>${x[0]}</div><div class=v>${x[1]}</div></div>`).join('')}
function chart(curve){const c=document.querySelector('#chart'),r=c.getBoundingClientRect(),d=devicePixelRatio||1;c.width=r.width*d;c.height=260*d;const ctx=c.getContext('2d');ctx.scale(d,d);const W=r.width,H=260;ctx.clearRect(0,0,W,H);if(!curve.length)return;let ys=curve.map(x=>+x.fixed),mn=Math.min(...ys),mx=Math.max(...ys);if(mx===mn){mx+=5;mn-=5}const pad=28;ctx.strokeStyle='#263041';ctx.beginPath();ctx.moveTo(pad,H-pad);ctx.lineTo(W-8,H-pad);ctx.stroke();ctx.strokeStyle='#7ab8ff';ctx.lineWidth=2;ctx.beginPath();ys.forEach((y,i)=>{const x=pad+(W-pad-10)*(i/Math.max(1,ys.length-1));const yy=10+(H-pad-20)*(1-(y-mn)/(mx-mn));i?ctx.lineTo(x,yy):ctx.moveTo(x,yy)});ctx.stroke();ctx.fillStyle='#8f9bad';ctx.font='11px sans-serif';ctx.fillText('$'+mx.toFixed(2),2,14);ctx.fillText('$'+mn.toFixed(2),2,H-pad)}
function gateMini(g,s){let min=g?.checks?.minimum_closed_trades||{},days=g?.checks?.minimum_calendar_days||{};let tn=min.threshold||75,dn=days.threshold||90;let t=s.closed_trades||0, d=g.calendar_days||0;document.querySelector('#gateMini').innerHTML=`<div>Closed trades <b>${t}/${tn}</b></div><div class=progress><i style="width:${Math.min(100,t/tn*100)}%"></i></div><div style="margin-top:15px">Calendar days <b>${d}/${dn}</b></div><div class=progress><i style="width:${Math.min(100,d/dn*100)}%"></i></div><div class=muted style="margin-top:16px">Promotion evaluable: <b>${g.promotion_evaluable?'YES':'NO'}</b><br>Promotion pass: <b>${g.promotion_pass?'YES':'NO'}</b></div>`}
function tradeTable(rows){let h='<table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Tier</th><th>Risk</th><th>Entry</th><th>SL</th><th>TP</th><th>Status</th><th>Net R</th><th>Outcome</th></tr></thead><tbody>';rows.forEach((r,i)=>{let nr=Number(r.net_r||0);h+=`<tr class=click onclick="show('trade',${i})"><td>${esc((r.signal_time_utc||'').replace('T',' ').slice(0,16))}</td><td><b>${esc(r.symbol)}</b></td><td>${esc(r.side)}</td><td>${esc(r.regime_tier)}</td><td>${esc(r.risk_weight_r)}R</td><td>${esc(r.paper_fill_price||r.entry_price_theoretical)}</td><td>${esc(r.stop_price)}</td><td>${esc(r.target_price)}</td><td>${esc(r.status)}</td><td class=${cls(nr)}>${r.net_r||'—'}</td><td>${esc(r.outcome)}</td></tr>`});return h+'</tbody></table>'}
function decisionTable(rows){let h='<table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Verdict</th><th>Tier</th><th>Score</th><th>Risk</th><th>Reasons</th></tr></thead><tbody>';rows.forEach((r,i)=>{let reasons=(r.reason_codes||[]).join(', ');h+=`<tr class=click onclick="show('decision',${i})"><td>${esc((r.signal_time_utc||'').replace('T',' ').slice(0,16))}</td><td><b>${esc(r.symbol)}</b></td><td>${esc(r.side)}</td><td class="${r.verdict==='OPEN'?'good':r.verdict==='REJECT'?'bad':'warn'}">${esc(r.verdict)}</td><td>${esc(r.regime_tier)}</td><td>${n(r.regime_score,3)}</td><td>${esc(r.risk_weight_r)}R</td><td title="${esc(reasons)}">${esc(reasons.slice(0,70))}</td></tr>`});return h+'</tbody></table>'}
function gatePane(g){return `<pre>${esc(JSON.stringify(g,null,2))}</pre>`}
function show(type,i){let r=type==='trade'?DATA.trades[i]:DATA.decisions[i];document.querySelector('#dtitle').textContent=(r.symbol||'')+' · '+(type==='trade'?'Trade':'Decision');let reasons=(r.reason_codes||[]).map(x=>`<span class=reason>${esc(x)}</span>`).join('');document.querySelector('#dbody').innerHTML=reasons+`<pre style="margin-top:14px">${esc(JSON.stringify(r,null,2))}</pre>`;drawer(true)}
function drawer(x){document.querySelector('#drawer').classList.toggle('on',x)}
async function load(){try{DATA=await (await fetch('/api/snapshot',{cache:'no-store'})).json();cards(DATA.summary);chart(DATA.curve);gateMini(DATA.gate,DATA.summary);document.querySelector('#trades').innerHTML=tradeTable(DATA.trades);document.querySelector('#decisions').innerHTML=decisionTable(DATA.decisions);document.querySelector('#gate').innerHTML=gatePane(DATA.gate);document.querySelector('#refresh').textContent='Live refresh · '+new Date().toLocaleTimeString()}catch(e){document.querySelector('#refresh').textContent='讀取失敗'}}
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));t.classList.add('on');document.querySelectorAll('.pane').forEach(x=>x.style.display='none');document.querySelector('#'+t.dataset.t).style.display='block'});load();setInterval(load,15000);window.addEventListener('resize',()=>DATA&&chart(DATA.curve));
</script></body></html>'''


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlparse(self.path).path
        if p in {"/", "/index.html"}:
            return self.send(200, HTML, "text/html; charset=utf-8")
        if p == "/api/snapshot":
            return self.send(200, json.dumps(snapshot(), ensure_ascii=False), "application/json; charset=utf-8")
        if p == "/api/health":
            return self.send(200, json.dumps({"ok": True, "research_only": True}), "application/json")
        return self.send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, fmt, *args):
        return


def main():
    ap = argparse.ArgumentParser(description="v3.8 forward-paper dashboard")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"v3.8 dashboard: http://{args.host}:{args.port}", flush=True)
    print("READ-ONLY / RESEARCH-ONLY / EXCHANGE EQUITY IGNORED", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
