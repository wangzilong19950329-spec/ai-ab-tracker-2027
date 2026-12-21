#!/usr/bin/env python3
"""Fetch official Eastmoney margin-trading data (融资余额/占流通市值比) and 17:00 company announcements.

Gracefully degrades if an overseas datacenter IP is rate-limited so daily NAV calculation never crashes.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

STOCKS = [
    ("002028.SZ", "002028", "思源电气"),
    ("002463.SZ", "002463", "沪电股份"),
    ("601138.SH", "601138", "工业富联"),
    ("002920.SZ", "002920", "德赛西威"),
    ("300308.SZ", "300308", "中际旭创"),
    ("300476.SZ", "300476", "胜宏科技"),
    ("688256.SH", "688256", "寒武纪"),
    ("002837.SZ", "002837", "英维克"),
]

ALERT_KEYWORDS = [
    ("🔴 减持警报", ["减持", "大宗交易", "清仓"]),
    ("🟢 回购/增持", ["回购", "增持", "注销", "员工持股", "股权激励"]),
    ("⚠️ 业绩预告/财报", ["业绩预告", "业绩快报", "年度报告", "季度报告", "修正"]),
    ("📌 除权/解禁/定增", ["权益分派", "除权", "除息", "限售股", "解禁", "定增", "向特定对象发行"]),
    ("📄 重大订单/合同", ["重大合同", "中标", "采购框架"]),
]


def _get_json(url: str, timeout: int = 10) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Referer": "https://data.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_margin_for_code(code: str) -> dict | None:
    flt = urllib.parse.quote(f'(SCODE="{code}")')
    url = (
        "https://datacenter-web.eastmoney.com/api/data/v1/get"
        f"?reportName=RPTA_WEB_RZRQ_GGMX&columns=ALL&pageNumber=1&pageSize=2"
        f"&sortTypes=-1&sortColumns=DATE&filter={flt}"
    )
    d = _get_json(url)
    rows = (d.get("result") or {}).get("data") or []
    if not rows:
        return None
    r = rows[0]
    rzye_yi = round(float(r.get("RZYE") or 0) / 1e8, 2)
    rzjme_yi = round(float(r.get("RZJME") or 0) / 1e8, 2)
    rqye_yi = round(float(r.get("RQYE") or 0) / 1e8, 2)
    float_pct = round(float(r.get("RZYEZB") or 0), 2)
    return {
        "date": str(r.get("DATE", ""))[:10],
        "rzye_yi": rzye_yi,
        "rzjme_yi": rzjme_yi,
        "rqye_yi": rqye_yi,
        "float_pct": float_pct,
    }


def fetch_announcements_for_code(code: str, limit: int = 5) -> list[dict]:
    url = (
        "https://np-anotice-stock.eastmoney.com/api/security/ann"
        f"?sr=-1&page_size={limit}&page_index=1&ann_type=A&stock_list={code}"
    )
    d = _get_json(url)
    items = (d.get("data") or {}).get("list") or []
    out = []
    for it in items:
        title = str(it.get("title") or "").strip()
        ndate = str(it.get("notice_date") or "")[:10]
        tags = []
        for tag, kws in ALERT_KEYWORDS:
            if any(k in title for k in kws):
                tags.append(tag)
        out.append({"date": ndate, "title": title, "tags": tags})
    return out


def fetch_all_telemetry() -> dict:
    result = {"margins": {}, "announcements": {}, "errors": []}
    for ticker, code, name in STOCKS:
        try:
            m = fetch_margin_for_code(code)
            if m:
                result["margins"][ticker] = m
        except Exception as e:
            result["errors"].append(f"margin:{ticker}:{e}")
        try:
            anns = fetch_announcements_for_code(code, limit=4)
            result["announcements"][ticker] = anns
        except Exception as e:
            result["errors"].append(f"ann:{ticker}:{e}")
    return result


def main() -> int:
    print(json.dumps(fetch_all_telemetry(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
