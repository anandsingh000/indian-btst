#!/usr/bin/env python3
"""
BTST Calculator — backtest + sanity runner (2 passes to verify no hang).

Uses Upstox v2 historical daily candles (spot + India VIX) and the SAME
Black-Scholes math as the calculator UI to test the BTST promise:
  "buy ATM option at today's close, sell tomorrow" over the last ~1 year.

Model notes (be honest about limitations):
  * Option prices are Black-Scholes model prices (r=6.5%, IV = India VIX close
    as the ATM IV proxy), NOT real option fills. Real IV skew/liquidity/spread
    are excluded — so treat this as a *model behaviour* test, not a P&L claim.
  * Enter at day-t close (DTE=4 calendar days), exit at day-(t+1) close (DTE=3)
    with the new spot and the new VIX as IV.
"""

import json
import math
import subprocess
import sys
import time

TOKEN = open('/tmp/upstox_token.txt').read().strip()
R = 0.065


# ----------------------------- Black-Scholes -----------------------------
def npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, r, sig, typ):
    if T <= 1e-9 or sig <= 1e-9:
        return max(S - K, 0) if typ == 'CE' else max(K - S, 0)
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
    d2 = d1 - sig * math.sqrt(T)
    if typ == 'CE':
        return S * ncdf(d1) - K * math.exp(-r * T) * ncdf(d2)
    return K * math.exp(-r * T) * ncdf(-d2) - S * ncdf(-d1)


def bs_greeks(S, K, T, r, sig, typ):
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
    d2 = d1 - sig * math.sqrt(T)
    delta = ncdf(d1) if typ == 'CE' else ncdf(d1) - 1
    gamma = npdf(d1) / (S * sig * math.sqrt(T))
    vega = S * npdf(d1) * math.sqrt(T)
    theta = (-(S * npdf(d1) * sig) / (2 * math.sqrt(T))
             - (r * K * math.exp(-r * T) * ncdf(d2) if typ == 'CE'
                else -r * K * math.exp(-r * T) * ncdf(-d2)))
    return delta, gamma, theta, vega


# ----------------------------- data fetch ------------------------------
def curl_json(url):
    t0 = time.time()
    r = subprocess.run(
        ["curl", "-s", "-S", "-m", "25", "--compressed",
         "-H", "Accept: application/json",
         "-H", "Authorization: Bearer " + TOKEN, url],
        capture_output=True, text=True, timeout=35)
    out = (r.stdout or "").strip()
    if not out:
        raise RuntimeError("curl empty: " + (r.stderr or "")[:120])
    d = json.loads(out)
    if d.get("status") != "success":
        raise RuntimeError("api error: " + str(d)[:160])
    return d.get("data"), time.time() - t0


def get_candles(key, frm="2025-12-01", to="2026-12-14"):
    url = ("https://api.upstox.com/v2/historical-candle/"
           + key.replace(" ", "%20").replace("|", "%7C")
           + "/day/%s/%s" % (to, frm))
    data, dt = curl_json(url)
    cs = (data or {}).get("candles") or []
    # [ts, open, high, low, close, volume, oi]  (newest first)
    out = []
    for c in cs:
        out.append({
            "d": c[0][:10],
            "o": float(c[1]), "h": float(c[2]), "l": float(c[3]), "c": float(c[4]),
        })
    out.sort(key=lambda x: x["d"])
    return out, dt


# ----------------------------- backtest core -----------------------------
def run_backtest(name, spot, vix, step, lot, dte=4, otm_pts=0):
    by_date = {c["d"]: c for c in spot}
    vixd = {c["d"]: c["c"] for c in vix}
    dates = [c["d"] for c in spot if c["d"] in vixd]
    res = []
    for i in range(len(dates) - 1):
        d0, d1 = dates[i], dates[i + 1]
        s0, s1 = by_date[d0]["c"], by_date[d1]["c"]
        v0, v1 = vixd[d0], vixd[d1]
        # strike: nearest listed strike (ATM + optional OTM pts)
        K = round((s0 + otm_pts) / step) * step
        T0, T1 = dte / 365.0, (dte - 1) / 365.0
        # avoid worthless IV
        sig0, sig1 = max(v0, 5) / 100.0, max(v1, 5) / 100.0
        p0 = bs(s0, K, T0, R, sig0, 'CE')
        p1 = bs(s1, K, T1, R, sig1, 'CE')
        if p0 < 1:
            continue
        delta, gamma, theta, vega = bs_greeks(s0, K, T0, R, sig0, 'CE')
        mkt_ret = s1 / s0 - 1
        opt_ret = p1 / p0 - 1
        gross = (p1 - p0) * lot
        # approx charges same as calculator (~broker + STT + txn + GST)
        chg = 40 + 0.001 * p1 * lot + 0.00035 * (p0 + p1) * lot + 0.18 * (40 + 0.00035 * (p0 + p1) * lot)
        res.append({
            "d0": d0, "d1": d1, "s0": s0, "s1": s1, "K": K,
            "v0": v0, "v1": v1, "p0": p0, "p1": p1,
            "mkt": mkt_ret, "opt": opt_ret, "gross": gross, "net": gross - chg,
            "gap": by_date[d1]["o"] / s0 - 1,   # overnight gap at open
            "delta": delta, "theta": theta, "vega": vega,
        })
    return res


def summarize(name, res):
    n = len(res)
    up_days = sum(1 for x in res if x["mkt"] > 0)
    wins = sum(1 for x in res if x["net"] > 0)
    avg_opt = sum(x["opt"] for x in res) / n * 100
    avg_net = sum(x["net"] for x in res) / n
    avg_theta_pct = sum(abs(x["theta"]) / 365 / x["p0"] for x in res) / n * 100
    avg_vix_chg = sum(x["v1"] - x["v0"] for x in res) / n

    # buckets by next-day market move
    buckets = [("≤ -2%", -9, -0.02), ("-2% .. -1%", -0.02, -0.01),
               ("-1% .. -0.5%", -0.01, -0.005), ("-0.5% .. 0%", -0.005, 0),
               ("0% .. +0.5%", 0, 0.005), ("+0.5% .. +1%", 0.005, 0.01),
               ("+1% .. +2%", 0.01, 0.02), ("≥ +2%", 0.02, 9)]
    bl = []
    for lab, lo, hi in buckets:
        xs = [x for x in res if lo <= x["mkt"] < hi]
        if not xs:
            continue
        bl.append({
            "bucket": lab, "n": len(xs),
            "avg_opt_ret": sum(x["opt"] for x in xs) / len(xs) * 100,
            "win_rate": sum(1 for x in xs if x["net"] > 0) / len(xs) * 100,
            "avg_vix_chg": sum(x["v1"] - x["v0"] for x in xs) / len(xs),
            "avg_net_lot": sum(x["net"] for x in xs) / len(xs),
        })

    # BE move needed (delta-based): theta-day cost / delta
    be_moves = [abs(x["theta"]) / 365 / max(x["delta"], 0.05) for x in res]
    be_pct = [m / x["s0"] * 100 for m, x in zip(be_moves, res)]

    # greeks-approximation vs full reprice error
    errs = []
    for x in res:
        ds = x["s1"] - x["s0"]
        dv = (x["v1"] - x["v0"]) / 100.0
        approx = x["delta"] * ds + 0.5 * 0.0007 * ds * ds + x["theta"] / 365 + x["vega"] * dv
        errs.append(abs((x["p1"] - x["p0"]) - approx) / x["p0"] * 100)

    return {
        "name": name, "n": n, "up_days_pct": up_days / n * 100,
        "win_rate_net": wins / n * 100,
        "avg_opt_ret": avg_opt, "avg_net_lot": avg_net, "lot": None,
        "avg_theta_pct_day": avg_theta_pct, "avg_vix_chg": avg_vix_chg,
        "avg_be_move_pts": sum(be_moves) / n, "avg_be_move_pct": sum(be_pct) / n,
        "buckets": bl,
        "greeks_approx_err_pct": sum(errs) / n,
        "max_net": max(x["net"] for x in res), "min_net": min(x["net"] for x in res),
    }


def fmt_summary(s, lot):
    print("\n" + "=" * 74)
    print("📊 %s — BTST model backtest (1 saal, %d trading days)" % (s["name"], s["n"]))
    print("=" * 74)
    print("  Up days                         : %.1f%%" % s["up_days_pct"])
    print("  BTST win rate (net charges)     : %.1f%%" % s["win_rate_net"])
    print("  Avg 1-day option return         : %+.2f%%" % s["avg_opt_ret"])
    print("  Avg net P&L per lot             : %+.0f ₹  (lot %d)" % (s["avg_net_lot"], lot))
    print("  Avg theta drag per day          : -%.2f%% of premium" % s["avg_theta_pct_day"])
    print("  Avg break-even move needed      : %.1f pts (%.2f%%)" % (s["avg_be_move_pts"], s["avg_be_move_pct"]))
    print("  Avg VIX change overnight        : %+.2f pts" % s["avg_vix_chg"])
    print("  Greeks-approx error vs full BS  : %.2f%% of premium (avg)" % s["greeks_approx_err_pct"])
    print("  Best / worst day (net, per lot) : %+.0f ₹ / %+.0f ₹" % (s["max_net"], s["min_net"]))
    print("\n  Bucket (next-day move) |   n | avg opt ret | win%  | avg VIX Δ | avg net ₹/lot")
    print("  -----------------------+-----+-------------+-------+-----------+---------------")
    for b in s["buckets"]:
        print("  %-22s | %3d | %+10.1f%% | %4.0f%% | %+8.2f  | %+10.0f" % (
            b["bucket"], b["n"], b["avg_opt_ret"], b["win_rate"], b["avg_vix_chg"], b["avg_net_lot"]))


def main():
    t_start = time.time()
    print("⏳ Fetching 1-year daily candles from Upstox…")
    nifty, t1 = get_candles("NSE_INDEX|Nifty 50")
    bankn, t2 = get_candles("NSE_INDEX|Nifty Bank")
    sensex, t3 = get_candles("BSE_INDEX|SENSEX")
    vix, t4 = get_candles("NSE_INDEX|India VIX")
    print("   NIFTY %d | BANKNIFTY %d | SENSEX %d | VIX %d candles  (%.1fs, %.1fs, %.1fs, %.1fs)"
          % (len(nifty), len(bankn), len(sensex), len(vix), t1, t2, t3, t4))

    for name, spot, step, lot in [
        ("NIFTY 50", nifty, 50, 65),
        ("BANK NIFTY", bankn, 100, 30),
        ("SENSEX", sensex, 100, 20),
    ]:
        res = run_backtest(name, spot, vix, step, lot)
        s = summarize(name, res)
        fmt_summary(s, lot)

    print("\n✅ Backtest done in %.1fs" % (time.time() - t_start))


if __name__ == "__main__":
    main()
