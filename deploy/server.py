#!/usr/bin/env python3
"""
BTST Calculator — live data proxy (standard library only, no pip installs).

Serves the static calculator and a small JSON API that pulls LIVE option-chain
data so the browser never hits CORS.

Providers (in priority order):
  1. UPSTOX  — official API, needs UPSTOX_ANALYTICS_TOKEN env var (long-lived
               analytics token). Official, reliable, has IV + greeks + OI.
  2. GROWW   — public option-chain pages, no key needed (best-effort fallback).

Run locally:   UPSTOX_ANALYTICS_TOKEN=xxxx python3 server.py
On Render:     python3 server.py   (set the env var in the dashboard)

API:
  GET /api/health
  GET /api/oc?index=NIFTY|BANKNIFTY|SENSEX[&expiry=YYYY-MM-DD]
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8000"))
HERE = os.path.dirname(os.path.abspath(__file__))

# Upstox analytics token (long-lived) — never expose to the browser.
UPSTOX_TOKEN = (os.environ.get("UPSTOX_ANALYTICS_TOKEN")
                or os.environ.get("UPSTOX_ACCESS_TOKEN") or "").strip()

UPSTOX_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "SENSEX": "BSE_INDEX|SENSEX",
}
GROWW_SLUGS = {
    "NIFTY": "nifty",
    "BANKNIFTY": "nifty-bank",
    "SENSEX": "sp-bse-sensex",
}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

_cache = {}          # key -> (expires_at, payload)
CACHE_TTL_OK = 20    # fresh market data: 20s
CACHE_TTL_ERR = 8


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def http_get(url, headers=None, timeout=12):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def http_get_curl(url, headers=None, timeout=15):
    """GET via system curl. Upstox sits behind Cloudflare, which blocks
    python-urllib's TLS fingerprint (error 1010) but lets curl through."""
    cmd = ["curl", "-s", "-S", "-m", str(timeout), "--compressed"]
    for k, v in (headers or {}).items():
        cmd += ["-H", "%s: %s" % (k, v)]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        out = (r.stdout or "").strip()
        if out:
            return out
        raise ValueError("curl_empty:" + (r.stderr or "")[:80])
    except FileNotFoundError:
        # curl not installed -> fall back to urllib
        return http_get(url, headers=headers, timeout=timeout)


# --------------------------------------------------------------------------
# provider 1: Upstox (official API)
# --------------------------------------------------------------------------
def upstox_call(path, params):
    url = "https://api.upstox.com" + path + "?" + urllib.parse.urlencode(params)
    body = http_get_curl(url, headers={
        "Accept": "application/json",
        "Authorization": "Bearer " + UPSTOX_TOKEN,
    }, timeout=15)
    d = json.loads(body)
    if d.get("status") != "success":
        raise ValueError("upstox: " + str(d.get("errors") or d.get("message") or "failure")[:100])
    return d.get("data")


def fetch_upstox(index, expiry=None):
    key = UPSTOX_KEYS[index]

    # expiries + lot size via option/contract (no expiry_date -> all active)
    contracts = upstox_call("/v2/option/contract", {"instrument_key": key}) or []
    expiries = sorted({c.get("expiry") for c in contracts if c.get("expiry")})
    lot = None
    for c in contracts:
        if c.get("lot_size"):
            lot = c["lot_size"]
            break
    if not expiries:
        raise ValueError("upstox:no_expiries")

    target = expiry if (expiry and expiry in expiries) else expiries[0]

    chain = upstox_call("/v2/option/chain", {"instrument_key": key, "expiry_date": target}) or []
    if not chain:
        raise ValueError("upstox:empty_chain")

    spot = None
    out = []

    def side(obj):
        md = (obj or {}).get("market_data") or {}
        gk = (obj or {}).get("option_greeks") or {}
        return {
            "ltp": md.get("ltp"),
            "close": md.get("close_price"),
            "oi": md.get("oi"),
            "chgPct": None,
            "iv": gk.get("iv"),
            "delta": gk.get("delta"),
            "gamma": gk.get("gamma"),
            "theta": gk.get("theta"),
            "vega": gk.get("vega"),
            "pop": gk.get("pop"),
            "bid": md.get("bid_price"),
            "ask": md.get("ask_price"),
            "volume": md.get("volume"),
        }

    for row in chain:
        if row.get("underlying_spot_price"):
            spot = row["underlying_spot_price"]
        out.append({
            "strike": round(float(row.get("strike_price") or 0), 2),
            "ce": side(row.get("call_options")),
            "pe": side(row.get("put_options")),
        })
    out.sort(key=lambda x: x["strike"])
    if not spot:
        raise ValueError("upstox:no_spot")

    return {
        "ok": True,
        "index": index,
        "spot": spot,
        "prevClose": None,
        "spotChgPct": None,
        "name": index,
        "expiry": target,
        "expiries": expiries,
        "lot": lot,
        "contracts": out,
        "fetchedAt": int(time.time() * 1000),
        "source": "upstox",
    }


# --------------------------------------------------------------------------
# provider 2: Groww (public page scrape — fallback)
# --------------------------------------------------------------------------
def fetch_groww(index, expiry=None):
    slug = GROWW_SLUGS[index]
    url = "https://groww.in/options/" + slug
    if expiry:
        url += "?expiry=" + urllib.parse.quote(expiry)
    html = http_get(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    }, timeout=12)
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>',
        html, re.S)
    if not m:
        raise ValueError("groww:next_data_missing")
    d = json.loads(m.group(1))
    pp = (d.get("props") or {}).get("pageProps") or {}
    data = pp.get("data") or {}
    oc = data.get("optionChain") or {}
    co = data.get("company") or {}
    ad = oc.get("aggregatedDetails") or {}
    contracts = oc.get("optionContracts") or []
    if not contracts:
        raise ValueError("groww:no_contracts")
    live = co.get("liveData") or {}

    def g(live_d, greeks_d):
        return {
            "ltp": live_d.get("ltp"),
            "close": live_d.get("close"),
            "oi": live_d.get("oi"),
            "chgPct": live_d.get("dayChangePerc"),
            "iv": greeks_d.get("iv"),
            "delta": greeks_d.get("delta"),
            "gamma": greeks_d.get("gamma"),
            "theta": greeks_d.get("theta"),
            "vega": greeks_d.get("vega"),
        }

    out = []
    for c in contracts:
        ce = c.get("ce") or {}
        pe = c.get("pe") or {}
        out.append({
            "strike": round(float(c.get("strikePrice", 0)) / 100.0, 2),
            "ce": g(ce.get("liveData") or {}, ce.get("greeks") or {}),
            "pe": g(pe.get("liveData") or {}, pe.get("greeks") or {}),
        })
    out.sort(key=lambda x: x["strike"])

    return {
        "ok": True,
        "index": index,
        "spot": live.get("ltp"),
        "prevClose": live.get("close"),
        "spotChgPct": live.get("dayChangePerc"),
        "name": co.get("name") or co.get("shortName") or "",
        "expiry": ad.get("currentExpiry"),
        "expiries": ad.get("expiryDates") or [],
        "lot": ad.get("lotSize"),
        "contracts": out,
        "fetchedAt": int(time.time() * 1000),
        "source": "groww",
    }


# --------------------------------------------------------------------------
# router with cache + provider fallback
# --------------------------------------------------------------------------
def get_oc(index, expiry=None):
    if index not in UPSTOX_KEYS:
        return {"ok": False, "index": index, "error": "bad_index",
                "fetchedAt": int(time.time() * 1000)}
    key = index + "|" + (expiry or "")
    now = time.time()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return hit[1]

    errors = []
    providers = []
    if UPSTOX_TOKEN:
        providers.append(("upstox", fetch_upstox))
    providers.append(("groww", fetch_groww))

    for name, fn in providers:
        try:
            payload = fn(index, expiry)
            # if provider silently served a different expiry, flag it
            if expiry and payload.get("expiry") != expiry:
                payload["fallback"] = True
            _cache[key] = (now + CACHE_TTL_OK, payload)
            return payload
        except Exception as e:  # noqa: BLE001
            errors.append(name + ":" + str(e)[:90])

    err = {"ok": False, "index": index, "error": " | ".join(errors)[:200],
           "fetchedAt": int(time.time() * 1000)}
    _cache[key] = (now + CACHE_TTL_ERR, err)
    return err


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "BTSTCalc/2.0"

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            return self._send(200, json.dumps({
                "ok": True,
                "upstox": bool(UPSTOX_TOKEN),
                "providers": ([ "upstox" ] if UPSTOX_TOKEN else []) + ["groww"],
                "ts": int(time.time() * 1000),
            }))

        if path == "/api/oc":
            index = (qs.get("index") or ["NIFTY"])[0].upper()
            expiry = (qs.get("expiry") or [""])[0] or None
            if expiry and not re.match(r"^\d{4}-\d{2}-\d{2}$", expiry):
                expiry = None
            res = get_oc(index, expiry)
            return self._send(200 if res.get("ok") else 502,
                              json.dumps(res, ensure_ascii=False))

        # static files
        if path == "/":
            path = "/index.html"
        fname = os.path.normpath(os.path.join(HERE, path.lstrip("/")))
        if not fname.startswith(HERE) or not os.path.isfile(fname):
            return self._send(404, json.dumps({"ok": False, "error": "not_found"}))
        ctype = "text/html; charset=utf-8"
        if fname.endswith(".js"):
            ctype = "application/javascript"
        elif fname.endswith(".css"):
            ctype = "text/css"
        elif fname.endswith(".json"):
            ctype = "application/json"
        elif fname.endswith(".png"):
            ctype = "image/png"
        elif fname.endswith(".svg"):
            ctype = "image/svg+xml"
        with open(fname, "rb") as f:
            body = f.read()
        return self._send(200, body, ctype)


def warm_cache():
    with ThreadPoolExecutor(max_workers=3) as ex:
        for idx in UPSTOX_KEYS:
            ex.submit(get_oc, idx)


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("BTST calculator server running on 0.0.0.0:%d | providers: %s" % (
        PORT, (["upstox"] if UPSTOX_TOKEN else []) + ["groww"]), flush=True)
    # warm the cache in the background AFTER binding, so the port is open
    # immediately (Render health checks + first page load stay fast)
    import threading
    threading.Thread(target=warm_cache, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
