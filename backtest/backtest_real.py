#!/usr/bin/env python3
"""
BTST Calculator — REAL-PRICE backtest (1 year, NIFTY + BANKNIFTY + SENSEX).

Data (no model prices — actual exchange closing prices):
  * NSE UDiFF F&O bhavcopy (daily zip)  -> NIFTY, BANKNIFTY real option closes
  * BSE UDiFF F&O bhavcopy (daily csv)  -> SENSEX real option closes
  * Upstox daily candles                -> trading-day calendar
  * Upstox India VIX                    -> for vega note

Rule (same spirit as the calculator):
  At close of day t  : buy ATM CE of the nearest expiry that is > 1 calendar day away
                       (expiry-day contracts skipped — theta too brutal + they die at close)
  At close of day t+1: sell the same contract ("BTST")

Outputs: summary + buckets + trades CSV. Downloads cached in /tmp/bcdata.
"""

import concurrent.futures as cf
import csv
import io
import json
import os
import subprocess
import sys
import time
import zipfile

TOKEN = open('/tmp/upstox_token.txt').read().strip()
CACHE = '/tmp/bcdata'
NSE_URL = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d}_F_0000.csv.zip"
BSE_URL = "https://www.bseindia.com/download/Bhavcopy/Derivative/BhavCopy_BSE_FO_0_0_0_{d}_F_0000.CSV"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
INDEXES = {"NIFTY": {"lot": 65, "step": 50}, "BANKNIFTY": {"lot": 30, "step": 100},
           "SENSEX": {"lot": 20, "step": 100}}


# ------------------------------------------------------------------ dates
def curl(url, binary=False, timeout=40):
    cmd = ["curl", "-s", "-S", "-L", "-m", str(timeout), "--compressed",
           "-H", "User-Agent: " + UA]
    if binary:
        cmd += ["-o", "-"]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True,
                       timeout=timeout + 10)
    return r.stdout if binary else (r.stdout or b"").decode('utf-8', 'ignore')


def trading_dates():
    fp = os.path.join(CACHE, 'dates.json')
    if os.path.isfile(fp):
        return json.load(open(fp))
    url = ("https://api.upstox.com/v2/historical-candle/NSE_INDEX%7CNifty%2050"
           "/day/2026-12-14/2025-11-25")
    d = json.loads(curl(url, timeout=30, )
                   if False else
                   subprocess.run(["curl", "-s", "-m", "30", "-H",
                                   "Accept: application/json", "-H",
                                   "Authorization: Bearer " + TOKEN, url],
                                  capture_output=True, text=True).stdout)
    cs = sorted(c[0][:10] for c in d['data']['candles'])
    os.makedirs(CACHE, exist_ok=True)
    json.dump(cs, open(fp, 'w'))
    return cs


# ------------------------------------------------------------------ download+parse
def fetch_nse(day):
    """Download NSE F&O bhavcopy for `day`, keep only NIFTY/BANKNIFTY option rows."""
    fp = os.path.join(CACHE, f'nse_{day}.json')
    if os.path.isfile(fp):
        return day, 'cache'
    url = NSE_URL.format(d=day.replace('-', ''))
    raw = curl(url, binary=True, timeout=45)
    if not raw or raw[:2] != b'PK':
        json.dump({'ok': False}, open(fp, 'w'))
        return day, 'missing'
    z = zipfile.ZipFile(io.BytesIO(raw))
    text = z.read(z.namelist()[0]).decode('utf-8', 'ignore')
    rd = csv.reader(io.StringIO(text))
    hdr = next(rd)
    ix = {h: i for i, h in enumerate(hdr)}
    out = {}
    for row in rd:
        sym = row[ix['TckrSymb']]
        if sym not in ('NIFTY', 'BANKNIFTY'):
            continue
        ot = row[ix['OptnTp']]
        if not ot:
            continue
        exp, st = row[ix['XpryDt']], row[ix['StrkPric']]
        try:
            cls = float(row[ix['ClsPric']] or 0)
            last = float(row[ix['LastPric']] or 0)
            vol = float(row[ix['TtlTradgVol']] or 0)
            spot = float(row[ix['UndrlygPric']] or 0)
        except ValueError:
            continue
        out.setdefault(sym, {'spot': spot, 'rows': []})['rows'].append(
            [exp, float(st), ot, cls, last, vol])
    json.dump(out, open(fp, 'w'))
    return day, f"{sum(len(v['rows']) for v in out.values())} rows"


def fetch_bse(day):
    """Download BSE F&O bhavcopy for `day`, keep only SENSEX option rows."""
    fp = os.path.join(CACHE, f'bse_{day}.json')
    if os.path.isfile(fp):
        return day, 'cache'
    raw = curl(BSE_URL.format(d=day.replace('-', '')), binary=True, timeout=45)
    head = raw[:80]
    if not raw or b'TradDt' not in head:
        json.dump({'ok': False}, open(fp, 'w'))
        return day, 'missing'
    text = raw.decode('utf-8', 'ignore')
    rd = csv.reader(io.StringIO(text))
    hdr = next(rd)
    ix = {h: i for i, h in enumerate(hdr)}
    out = {}
    for row in rd:
        if row[ix['TckrSymb']] != 'SENSEX':
            continue
        ot = row[ix['OptnTp']]
        if not ot:
            continue
        try:
            cls = float(row[ix['ClsPric']] or 0)
            last = float(row[ix['LastPric']] or 0)
            vol = float(row[ix['TtlTradgVol']] or 0)
            spot = float(row[ix['UndrlygPric']] or 0)
        except ValueError:
            continue
        out.setdefault('SENSEX', {'spot': spot, 'rows': []})['rows'].append(
            [row[ix['XpryDt']], float(row[ix['StrkPric']]), ot, cls, last, vol])
    json.dump(out, open(fp, 'w'))
    return day, f"{sum(len(v['rows']) for v in out.values())} rows"


# ------------------------------------------------------------------ backtest
def charges(buy_p, sell_p, lot):
    brok = 40.0
    stt = 0.001 * sell_p * lot
    txn = 0.00035 * (buy_p + sell_p) * lot
    sebi = 0.000001 * (buy_p + sell_p) * lot
    stamp = 0.00003 * buy_p * lot
    gst = 0.18 * (brok + txn + sebi)
    return brok + stt + txn + sebi + stamp + gst


def mmdd_to_days(d0, d1):
    from datetime import date
    a = date(*map(int, d0.split('-')))
    b = date(*map(int, d1.split('-')))
    return (b - a).days


def load_day(day, idx):
    fp = os.path.join(CACHE, f"{'bse' if idx == 'SENSEX' else 'nse'}_{day}.json")
    if not os.path.isfile(fp):
        return None
    d = json.load(open(fp))
    if not d or (idx in d and not d[idx]):
        return None
    if idx not in d:
        return None
    return d[idx]


def run(idx, dates, verbose=False):
    cfg = INDEXES[idx]
    lot, step = cfg['lot'], cfg['step']
    trades, skipped = [], {'no_data': 0, 'no_contract_entry': 0, 'no_contract_exit': 0, 'cheap': 0}
    for i in range(len(dates) - 1):
        t, t1 = dates[i], dates[i + 1]
        d0, d1 = load_day(t, idx), load_day(t1, idx)
        if not d0 or not d1:
            skipped['no_data'] += 1
            continue
        s0, s1 = d0['spot'], d1['spot']
        if s0 <= 0 or s1 <= 0:
            skipped['no_data'] += 1
            continue

        def build(d):
            m = {}
            for exp, st, ot, cls, last, vol in d['rows']:
                m[(exp, st, ot)] = (cls, last, vol)
            return m
        m0, m1 = build(d0), build(d1)

        # nearest expiry > 1 calendar day away (skip expiry-day/next-day theta traps)
        exps = sorted({k[0] for k in m0 if k[2] == 'CE'})
        exp = None
        for e in exps:
            if mmdd_to_days(t, e) > 1:
                exp = e
                break
        if exp is None:
            skipped['no_contract_entry'] += 1
            continue
        K = round(s0 / step) * step
        # find nearest available strike to K in that expiry
        cand = sorted({k[1] for k in m0 if k[0] == exp and k[2] == 'CE'})
        if not cand:
            skipped['no_contract_entry'] += 1
            continue
        K = min(cand, key=lambda k: abs(k - s0))
        c0 = m0.get((exp, K, 'CE'))
        c1 = m1.get((exp, K, 'CE'))
        if not c0:
            skipped['no_contract_entry'] += 1
            continue
        if not c1:
            skipped['no_contract_exit'] += 1
            continue
        p0, p1 = c0[0], c1[0]
        if p0 <= 0 or p1 <= 0:
            skipped['no_contract_exit'] += 1
            continue
        if p0 < 5:                # skip penny premiums (noise)
            skipped['cheap'] += 1
            continue
        chg = charges(p0, p1, lot)
        gross = (p1 - p0) * lot
        mkt = s1 / s0 - 1
        trades.append({
            'date_in': t, 'date_out': t1, 'expiry': exp, 'dte': mmdd_to_days(t, exp),
            'strike': K, 'spot_in': s0, 'spot_out': s1, 'mkt_move_pct': round(mkt * 100, 2),
            'prem_in': p0, 'prem_out': p1, 'opt_ret_pct': round((p1 / p0 - 1) * 100, 1),
            'gross': round(gross), 'charges': round(chg), 'net': round(gross - chg),
            'vol_in': c0[2],
        })
    return trades, skipped


def stats(idx, trades, skipped):
    n = len(trades)
    if not n:
        return None
    wins = sum(1 for x in trades if x['net'] > 0)
    avg_ret = sum(x['opt_ret_pct'] for x in trades) / n
    avg_net = sum(x['net'] for x in trades) / n
    med_net = sorted(x['net'] for x in trades)[n // 2]
    tot_net = sum(x['net'] for x in trades)
    up = sum(1 for x in trades if x['mkt_move_pct'] > 0)
    # buckets by next-day move
    buckets = [("≤ −2%", -99, -2), ("−2% .. −1%", -2, -1), ("−1% .. −0.5%", -1, -0.5),
               ("−0.5% .. 0%", -0.5, 0), ("0% .. +0.5%", 0, 0.5), ("+0.5% .. +1%", 0.5, 1),
               ("+1% .. +2%", 1, 2), ("≥ +2%", 2, 99)]
    bl = []
    for lab, lo, hi in buckets:
        xs = [x for x in trades if lo <= x['mkt_move_pct'] < hi]
        if xs:
            bl.append({'bucket': lab, 'n': len(xs),
                       'avg_opt_ret': sum(x['opt_ret_pct'] for x in xs) / len(xs),
                       'win': sum(1 for x in xs if x['net'] > 0) / len(xs) * 100,
                       'avg_net': sum(x['net'] for x in xs) / len(xs)})
    # by DTE bucket
    dteb = []
    for lab, lo, hi in [("DTE 2-3", 2, 4), ("DTE 4-5", 4, 6), ("DTE 6-8", 6, 9), ("DTE 9+", 9, 99)]:
        xs = [x for x in trades if lo <= x['dte'] < hi]
        if xs:
            dteb.append({'bucket': lab, 'n': len(xs),
                         'avg_opt_ret': sum(x['opt_ret_pct'] for x in xs) / len(xs),
                         'win': sum(1 for x in xs if x['net'] > 0) / len(xs) * 100})
    return {'n': n, 'up_pct': up / n * 100, 'win': wins / n * 100, 'avg_ret': avg_ret,
            'avg_net': avg_net, 'med_net': med_net, 'total_net': tot_net,
            'best': max(x['net'] for x in trades), 'worst': min(x['net'] for x in trades),
            'avg_prem': sum(x['prem_in'] for x in trades) / n,
            'avg_dte': sum(x['dte'] for x in trades) / n,
            'buckets': bl, 'dteb': dteb, 'skipped': skipped,
            'avg_spot_abs_move': sum(abs(x['mkt_move_pct']) for x in trades) / n}


def print_report(idx, s, lot):
    print("\n" + "=" * 78)
    print(f"📊 {idx} — REAL-PRICE BTST BACKTEST (1 saal, {s['n']} trades, lot {lot})")
    print("=" * 78)
    print(f"  Up days (spot)                    : {s['up_pct']:.1f}%")
    print(f"  BTST win rate (net of charges)    : {s['win']:.1f}%")
    print(f"  Avg 1-day option return           : {s['avg_ret']:+.2f}%")
    print(f"  Avg net P&L per lot               : {s['avg_net']:+,.0f} ₹  (median {s['med_net']:+,.0f})")
    print(f"  Total net P&L (1 lot har trade)   : {s['total_net']:+,.0f} ₹")
    print(f"  Best / worst single trade         : {s['best']:+,.0f} ₹ / {s['worst']:+,.0f} ₹")
    print(f"  Avg premium paid (per unit)       : {s['avg_prem']:.0f} ₹ | avg DTE at entry: {s['avg_dte']:.1f} din")
    print(f"  Avg |spot move| overnight         : {s['avg_spot_abs_move']:.2f}%")
    print(f"  Skipped: {s['skipped']}")
    print("\n  Bucket (next-day spot move) |   n | avg option ret | win%  | avg net ₹/lot")
    print("  ----------------------------+-----+----------------+-------+---------------")
    for b in s['buckets']:
        print(f"  {b['bucket']:<26} | {b['n']:3d} | {b['avg_opt_ret']:+13.1f}% | {b['win']:4.0f}% | {b['avg_net']:+10.0f}")
    print("\n  By DTE at entry             |   n | avg option ret | win%")
    print("  ----------------------------+-----+----------------+------")
    for b in s['dteb']:
        print(f"  {b['bucket']:<26} | {b['n']:3d} | {b['avg_opt_ret']:+13.1f}% | {b['win']:4.0f}%")


def main():
    t0 = time.time()
    os.makedirs(CACHE, exist_ok=True)
    dates = trading_dates()
    print(f"📅 Trading dates: {len(dates)} ({dates[0]} → {dates[-1]})")

    # ---- download & parse (parallel, cached per day) ----
    jobs = []
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for d in dates:
            jobs.append(ex.submit(fetch_nse, d))
            jobs.append(ex.submit(fetch_bse, d))
        done = miss = 0
        for f in cf.as_completed(jobs):
            day, st = f.result()
            if st == 'missing':
                miss += 1
            else:
                done += 1
    print(f"⬇️  bhavcopy ready: {done} files ok, {miss} missing  ({time.time()-t0:.0f}s)")

    all_trades = {}
    for idx in ('NIFTY', 'BANKNIFTY', 'SENSEX'):
        trades, skipped = run(idx, dates)
        s = stats(idx, trades, skipped)
        all_trades[idx] = trades
        if s:
            print_report(idx, s, INDEXES[idx]['lot'])

    # ---- save trades csv ----
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'btst_real_trades.csv')
    with open(out, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['index', 'date_in', 'date_out', 'expiry', 'dte', 'strike', 'spot_in', 'spot_out',
                    'mkt_move_pct', 'prem_in', 'prem_out', 'opt_ret_pct', 'gross', 'charges', 'net'])
        for idx, trades in all_trades.items():
            for t in trades:
                w.writerow([idx, t['date_in'], t['date_out'], t['expiry'], t['dte'], t['strike'],
                            t['spot_in'], t['spot_out'], t['mkt_move_pct'], t['prem_in'],
                            t['prem_out'], t['opt_ret_pct'], t['gross'], t['charges'], t['net']])

    print(f"\n✅ done in {time.time()-t0:.1f}s | trades CSV: {out} ({sum(len(v) for v in all_trades.values())} rows)")


if __name__ == '__main__':
    main()
