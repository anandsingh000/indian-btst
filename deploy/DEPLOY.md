# 🚀 Render par deploy — LIVE data wala BTST Calculator

App me **do modes** hain:

| Mode | Kaam |
|---|---|
| **⚡ Live Data** (online) | Option chain se **spot, premium (LTP), IV, Greeks, expiry list** sab AUTO |
| **Manual** (offline) | IV / LTP khud daalo — Black-Scholes se premium/Greeks calculate hote hain |

## 🔌 Live data providers (server.py me priority order)

| Priority | Provider | Key chahiye? | Notes |
|---|---|---|---|
| 1 | **Upstox** official API | Haan — `UPSTOX_ANALYTICS_TOKEN` env var | Official, reliable, IV + greeks + OI sab. `/v2/option/chain` + `/v2/option/contract` |
| 2 | **Groww** public pages | Nahi | Automatic fallback jab token na ho ya Upstox fail ho |

- Token **sirf server ke paas** rehta hai — browser tak kabhi nahi jaata (koi leak nahi).
- Token expire ho jaye ya galat ho → app **automatically Groww** pe chali jaati hai (kabhi band nahi hoti).
- Upstox token kaise mile: [account.upstox.com](https://account.upstox.com/developer/apps) → Developer Apps → **Analytics Token** (long-lived hota hai).

> 📌 Upstox ke instrument keys: `NSE_INDEX|Nifty 50`, `NSE_INDEX|Nifty Bank`, `BSE_INDEX|SENSEX` — sab server me set hain.

---

## 📁 Files (deploy/ folder)

| File | Kaam |
|---|---|
| `index.html` | Calculator UI |
| `server.py` | Python server: static files + `/api/oc` live proxy (stdlib only) |
| `requirements.txt` | Khali (koi package nahi chahiye) |
| `render.yaml` | Render Blueprint config (token env var ke saath) |

## ⚡ Render par deploy — GitHub aur Render account alag hain (NO problem)

1. Apne GitHub me **public** repo banao aur `deploy/` ki saari files push karo:
   ```bash
   cd deploy
   git init && git add . && git commit -m "BTST calculator with live data"
   git branch -M main
   git remote add origin https://github.com/<tumhara-username>/btst-calculator.git
   git push -u origin main
   ```
2. Render dashboard (jo bhi alag ID hai) → **New +** → **Web Service** (⚠️ Static Site **nahi**)
3. **"Public Git Repository"** me apna repo URL paste karo → Connect
4. Settings:
   - **Language/Runtime:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python3 server.py`
   - **Instance Type:** Free
5. **Environment Variables** me add karo:
   - `UPSTOX_ANALYTICS_TOKEN` = *(aapka analytics token)* ← abhi **optional** hai; na do to Groww fallback chalega
6. **Create Web Service** → live! 🎉

URL milega: `https://btst-premium-calculator.onrender.com`

> 💡 **Free plan catch:** 15 min inactivity ke baad service so jaati hai — pehla open ~30-50 sec le sakta hai (wake up), phir normal speed.

## 🖥️ Local par chalana

```bash
cd deploy
UPSTOX_ANALYTICS_TOKEN=xxxx python3 server.py
# browser me kholo: http://localhost:8000
```

Ya sirf `index.html` double-click karo → **manual mode** (offline).

## 🔌 API (server ke endpoints)

- `GET /api/health` → `{"ok":true, "upstox":true|false, "providers":[...]}`
- `GET /api/oc?index=NIFTY|BANKNIFTY|SENSEX` → live spot, expiries, lot, poora option chain
- `GET /api/oc?index=NIFTY&expiry=2026-12-22` → us expiry ka chain (galat date par current expiry fallback)

Server cache ~20s, frontend auto-refresh 45s. Response me `source: "upstox" | "groww"` batata hai data kahan se aaya.

## 🔧 Updates

Public Git Repository mode me `git push` se auto-deploy nahi hota —
dashboard me **Manual Deploy → Deploy latest commit** dabao.
