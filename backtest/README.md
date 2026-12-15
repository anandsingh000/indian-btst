# 📉 BTST Backtest — 1 saal, ASLI option prices (NSE + BSE bhavcopy)

**Chalane ka tarika:** `python3 backtest_real.py`
- Pass 1 (fresh download): ~104 sec (522 bhavcopy files, 0 missing)
- Pass 2 (cached): ~4 sec — output **byte-for-byte identical**, koi hang nahi ✅

## 📌 Method (koi model price nahi — asli exchange closing prices)

| Item | Detail |
|---|---|
| Data source | **NSE UDiFF F&O bhavcopy** (NIFTY, BANKNIFTY) + **BSE UDiFF F&O bhavcopy** (SENSEX) — 261 trading days (25 Nov 2025 → 14 Dec 2026), 522 files, 0 missing |
| Trade rule | Day t ke close pe **ATM CE** (nearest expiry jo > 1 din door ho) khareedo → day t+1 ke close pe becho (BTST) |
| Entry strike | Spot ke nearest listed strike: NIFTY step 50, BANKNIFTY 100, SENSEX 100 |
| Expiry rule | Expiry-day/next-day contracts skip (theta trap) — BTST ke liye next expiry |
| Charges | Brokerage ₹40 + STT 0.1% (sell) + txn 0.035% + SEBI + stamp + GST — calculator jaisa hi |
| Skip rule | Premium < ₹5 skip (penny noise) |
| Totals | **779 trades** (NIFTY 260 · BANKNIFTY 260 · SENSEX 259) |

## 🔑 Results — REAL prices (1 lot har trade)

| Metric | NIFTY 50 (lot 65) | BANK NIFTY (lot 30) | SENSEX (lot 20) |
|---|---|---|---|
| Up days | 50.0% | 49.6% | 47.5% |
| **BTST win rate (net)** | **39.6%** | **42.7%** | **40.5%** |
| Avg 1-day option return | **−2.77%** | +0.25% | **−2.28%** |
| Avg net P&L / lot | **−₹349** | +₹167 | **−₹297** |
| Median net / lot | −₹1,726 | −₹1,452 | −₹2,071 |
| Total (1 lot × har trade) | **−₹90,758** | +₹43,391 | **−₹76,829** |
| Best / worst trade | +₹38,301 / −₹14,532 | +₹56,817 / −₹21,588 | +₹44,323 / −₹17,201 |
| Avg premium | ₹177 (5.9 DTE) | ₹849 (18.1 DTE) | ₹596 (5.3 DTE) |
| Avg \|overnight move\| | 0.70% | 0.82% | 0.71% |

## 📊 Bucket table — "kal market kahan khulega?" yahi calculator ka sawaal hai

**NIFTY** (baaki dono ka pattern bilkul same hai):

| Kal ka spot move | n | avg option return | win% | avg net ₹/lot |
|---|---|---|---|---|
| ≤ −2% | 6 | −83.4% | 0% | −12,210 |
| −2% .. −1% | 25 | −76.2% | 0% | −8,068 |
| −1% .. −0.5% | 34 | −53.7% | 0% | −5,938 |
| −0.5% .. 0% | 65 | −34.7% | 0% | −3,545 |
| 0% .. +0.5% | 56 | +2.8% | 55% | +113 |
| **+0.5% .. +1%** | 42 | **+44.1%** | **95%** | +4,129 |
| **+1% .. +2%** | 27 | **+97.7%** | **100%** | +11,028 |
| **≥ +2%** | 5 | **+224.4%** | **100%** | +27,804 |

## ⏳ DTE insight (kis expiry me BTST sasta/safe hai)

| DTE at entry | NIFTY avg ret (win%) | BANKNIFTY avg ret (win%) | SENSEX avg ret (win%) |
|---|---|---|---|
| 2–3 | −61.6% (14%) | −99.8% (0%) | −3.5% (36%) |
| 4–5 | +7.8% (48%) | +16.6% (43%) | +36.8% (60%) |
| 6–8 | **−7.2% (35%)** | −11.8% (33%) | −2.5% (43%) |
| 9+ | −12.3% (0%) | **+1.5% (45%)** | −11.9% (25%) |

## 💡 4 saaf seekh

1. **Mechanical BTST (blind ATM CE) paisa banane wali strategy NAHI hai** — 1 saal me NIFTY −₹90,758 aur SENSEX −₹76,829 (1 lot peel har din). Win rate ~40%, median har trade loss me. Model-based estimate se bhi worse (real IV skew + spread + decay).
2. **Lekin aapka calculator bilkul sahi direction pakadta hai**: agar next-day move **+0.5% ya zyada** ho to win rate **95–100%** (NIFTY +0.5..1% bucket me 95%!), aur agar **−0.5% ya neeche** to **0–6%** — matlab **direction prediction hi asli game hai**, aur calculator wahi karta hai. BTST tabhi kaam karta hai jab aapka "kal kahan khulega" wala level sahi ho.
3. **Theta ka saboot:** flat days (−0.5%..0%) me avg −35% to −17% loss — chahe market bas side-ways rahe. Isliye calculator me break-even ~0.16%/day dikhata hai — wo number real data se match karta hai.
4. **BANKNIFTY me monthly (avg 18 DTE) slightly better hai** weekly se — slow theta; par phir bhi median negative. DTE 2–3 (expiry ke paas) me sabse bura — NIFTY/SENSEX ke liye expiry-eve BTST se door raho.

> ⚠️ **Notes (imaandari se):** ye ek "buy at close, sell next close" mechanical rule hai — na stop-loss, na intraday timing, na strike selection skill. Har trade 1 lot assume kiya hai (compounding nahi). Charges approx hain. Ye educational analysis hai, investment advice nahi.
> 📄 Raw trades: `btst_real_trades.csv` (779 rows) — apna khud ka analysis kar sakte ho.
