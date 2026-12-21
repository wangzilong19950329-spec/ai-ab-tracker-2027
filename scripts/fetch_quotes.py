#!/usr/bin/env python3
"""Multi-source exact A-share quote fetcher for the 8 benchmark stocks + CSI300 & STAR50.

Primary: Tencent Finance (qt.gtimg.cn) — exact exchange close & timestamp.
Fallback: Sina Finance (hq.sinajs.cn) — in case Tencent rate-limits an overseas runner IP.
"""

import json
import sys
import time
import urllib.request

SYMBOLS = [
    ("sz002028", "002028.SZ", "思源电气"),
    ("sz002463", "002463.SZ", "沪电股份"),
    ("sh601138", "601138.SH", "工业富联"),
    ("sz002920", "002920.SZ", "德赛西威"),
    ("sz300308", "300308.SZ", "中际旭创"),
    ("sz300476", "300476.SZ", "胜宏科技"),
    ("sh688256", "688256.SH", "寒武纪"),
    ("sz002837", "002837.SZ", "英维克"),
    ("sh000300", "000300.SH", "沪深300"),
    ("sh000688", "000688.SH", "科创50"),
]

# Cumulative cash dividends paid AFTER T0 (2026-12-17 close) for total-return calculation
DIVIDENDS_SINCE_T0 = {
    "002028.SZ": 0.20,  # 2026-12-18 ex-dividend: 10派1.999568元 (~0.20元/股)
}


def fetch_tencent() -> dict:
    q = ",".join(s[0] for s in SYMBOLS)
    url = f"https://qt.gtimg.cn/q={q}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        raw = resp.read().decode("gbk", errors="replace")

    sym_map = {s[0]: (s[1], s[2]) for s in SYMBOLS}
    results = {}
    for line in raw.strip().splitlines():
        if '="' not in line:
            continue
        prefix = line.split("=")[0].replace("v_", "").strip()
        if prefix not in sym_map:
            continue
        ticker, name = sym_map[prefix]
        parts = line.split('="', 1)[1].rstrip('";').split("~")
        if len(parts) < 34:
            continue
        price = float(parts[3])
        prev_close = float(parts[4])
        ts_raw = parts[30]  # YYYYMMDDHHMMSS
        trade_date = f"{ts_raw[0:4]}-{ts_raw[4:6]}-{ts_raw[6:8]}" if len(ts_raw) >= 8 else ""
        chg_pct = float(parts[32])
        turnover_wan = float(parts[37]) if len(parts) > 37 and parts[37] else 0.0
        div_adj = DIVIDENDS_SINCE_T0.get(ticker, 0.0)
        results[ticker] = {
            "name": name,
            "close": price,
            "prev_close": prev_close,
            "daily_chg_pct": chg_pct,
            "trade_date": trade_date,
            "timestamp": ts_raw,
            "turnover_yi": round(turnover_wan / 10000.0, 2),
            "div_since_t0": div_adj,
            "total_return_adj_price": round(price + div_adj, 4),
            "source": "qt.gtimg.cn",
        }
    if len(results) < len(SYMBOLS):
        raise RuntimeError(f"Tencent partial quote response: {len(results)}/{len(SYMBOLS)}")
    return results


def fetch_sina() -> dict:
    q = ",".join(s[0] for s in SYMBOLS)
    url = f"https://hq.sinajs.cn/list={q}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        raw = resp.read().decode("gbk", errors="replace")

    sym_map = {s[0]: (s[1], s[2]) for s in SYMBOLS}
    results = {}
    for line in raw.strip().splitlines():
        if '="' not in line:
            continue
        prefix = line.split("=")[0].replace("var hq_str_", "").strip()
        if prefix not in sym_map:
            continue
        ticker, name = sym_map[prefix]
        parts = line.split('="', 1)[1].rstrip('";').split(",")
        if len(parts) < 32:
            continue
        prev_close = float(parts[2])
        price = float(parts[3])
        turnover_yuan = float(parts[9]) if parts[9] else 0.0
        trade_date = parts[30]
        chg_pct = round(((price - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
        div_adj = DIVIDENDS_SINCE_T0.get(ticker, 0.0)
        results[ticker] = {
            "name": name,
            "close": price,
            "prev_close": prev_close,
            "daily_chg_pct": chg_pct,
            "trade_date": trade_date,
            "timestamp": f"{trade_date} {parts[31]}",
            "turnover_yi": round(turnover_yuan / 1e8, 2),
            "div_since_t0": div_adj,
            "total_return_adj_price": round(price + div_adj, 4),
            "source": "hq.sinajs.cn",
        }
    if len(results) < len(SYMBOLS):
        raise RuntimeError(f"Sina partial quote response: {len(results)}/{len(SYMBOLS)}")
    return results


def fetch_all_quotes() -> dict:
    last_err = None
    for fn in (fetch_tencent, fetch_sina):
        for attempt in range(2):
            try:
                return fn()
            except Exception as e:
                last_err = e
                time.sleep(1.5)
    raise RuntimeError(f"All quote sources failed: {last_err}")


def main() -> int:
    data = fetch_all_quotes()
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
