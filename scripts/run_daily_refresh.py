#!/usr/bin/env python3
"""Daily 18:30 (Beijing) A-Share Dual-Framework A/B Benchmark Refresh Engine.

- 100% Python stdlib (zero external pip dependencies).
- Immutable T0 predictions (`frozen_t0_predictions` is NEVER modified).
- Auto-skips holidays/non-trading days by verifying exchange quote timestamp.
- Updates: data/ab_benchmark_ledger.json, README.md, reports/ab_benchmark_report.md,
  reports/daily/YYYY-MM-DD.md, and docs/index.html (live cloud prices snapshot).
- Optional GEMINI_API_KEY env var: if set, adds Gemini grounded daily commentary.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from fetch_eastmoney import fetch_all_telemetry  # noqa: E402
from fetch_quotes import fetch_all_quotes  # noqa: E402
from send_email import send_report_email  # noqa: E402

LEDGER_PATH = ROOT / "data" / "ab_benchmark_ledger.json"
README_PATH = ROOT / "README.md"
REPORT_PATH = ROOT / "reports" / "ab_benchmark_report.md"
DASHBOARD_PATH = ROOT / "docs" / "index.html"
DAILY_DIR = ROOT / "reports" / "daily"

ID_BY_TICKER = {
    "002028.SZ": "sieyuan",
    "002463.SZ": "wus",
    "601138.SH": "fii",
    "002920.SZ": "desaysv",
    "300308.SZ": "innolight",
    "300476.SZ": "victory",
    "688256.SH": "cambricon",
    "002837.SZ": "envicool",
}

# T0 benchmark index closes (2026-12-17)
T0_INDICES = {
    "000300.SH": 3992.54,
    "000688.SH": 1340.12,
}


def eval_prediction(pred_fw: dict, t0_price: float, adj_price: float) -> dict:
    ret_pct = ((adj_price - t0_price) / t0_price) * 100.0
    lo, hi = pred_fw["target_price"]
    in_range = lo <= adj_price <= hi
    call = pred_fw["call"]
    if call in ("bullish", "strong_bullish", "mild_bullish"):
        dir_hit = ret_pct > 2.0
    elif call in ("bearish_avoid", "veto_bearish", "pullback_wait", "veto_avoid"):
        dir_hit = ret_pct < -2.0
    elif call in ("neutral_weak", "neutral_avoid"):
        dir_hit = pred_fw["range_pct"][0] <= ret_pct <= pred_fw["range_pct"][1]
    else:  # event_swing
        dir_hit = in_range
    return {
        "ret_pct": round(ret_pct, 2),
        "in_range": in_range,
        "dir_hit": dir_hit,
    }


def compute_max_drawdown(nav_series: list[float]) -> float:
    peak = 1.0
    max_dd = 0.0
    for v in nav_series:
        if v > peak:
            peak = v
        dd = (v - peak) / peak
        if dd < max_dd:
            max_dd = dd
    return round(max_dd * 100.0, 2)


def optional_gemini_commentary(summary_payload: dict) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    prompt = (
        "你是机构级 A 股 AI 产业链双框架 A/B 盲测跟踪助手。"
        "请根据以下今日真实收盘与公告快照，用不超过 200 字的精炼中文总结："
        "1) 今日框架 A（signal-triage）与框架 B（权力博弈）表现差异；"
        "2) 重点公告或高两融标的的异动提示；"
        "3) 明日最需要盯紧的 1-2 个信号。严禁编造数据。\n\n"
        + json.dumps(summary_payload, ensure_ascii=False)
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        parts = res.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return text or None
    except Exception as e:
        return f"（Gemini API 选配摘要暂不可用：{e}）"


def update_dashboard_html(trade_date: str, quotes: dict, ledger: dict) -> None:
    if not DASHBOARD_PATH.exists():
        return
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    cloud_prices = {
        ID_BY_TICKER[t]: round(quotes[t]["total_return_adj_price"], 2)
        for t in ID_BY_TICKER
        if t in quotes
    }
    cloud_meta = {
        "tradeDate": trade_date,
        "prices": cloud_prices,
        "navA": ledger["portfolios"]["framework_a"]["current_nav"],
        "navB": ledger["portfolios"]["framework_b"]["current_nav"],
        "mddA": ledger["portfolios"]["framework_a"].get("max_drawdown_pct", 0.0),
        "mddB": ledger["portfolios"]["framework_b"].get("max_drawdown_pct", 0.0),
        "alerts": (ledger["refresh_log"][-1].get("alerts") or [])[:8],
        "navHistory": [
            {
                "date": "2026-12-17",
                "navA": 1.0,
                "navB": 1.0,
                "csi": 1.0,
            }
        ] + [
            {
                "date": x["date"],
                "navA": x["framework_a"]["nav"],
                "navB": x["framework_b"]["nav"],
                "csi": round(x["market"]["csi300_close"] / T0_INDICES["000300.SH"], 4),
            }
            for x in ledger.get("refresh_log", [])
        ],
    }
    marker_start = "/* CLOUD_SNAPSHOT_START */"
    marker_end = "/* CLOUD_SNAPSHOT_END */"
    snippet = (
        f"{marker_start}\n"
        f"    const CLOUD_SNAPSHOT = {json.dumps(cloud_meta, ensure_ascii=False)};\n"
        f"    {marker_end}"
    )
    if marker_start in html and marker_end in html:
        html = re.sub(
            re.escape(marker_start) + r"[\s\S]*?" + re.escape(marker_end),
            snippet,
            html,
        )
    else:
        # Inject right before `function loadSavedPrices()` and make loadSavedPrices prefer CLOUD_SNAPSHOT
        old_fn = """    function loadSavedPrices() {
      try {
        const raw = localStorage.getItem(AB_DATA.storageKey);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === "object") state.livePrices = parsed;
        }
      } catch (e) {}
      AB_DATA.stocks.forEach(s => {
        if (typeof state.livePrices[s.id] !== "number" || !isFinite(state.livePrices[s.id]) || state.livePrices[s.id] <= 0) {
          state.livePrices[s.id] = s.t0Price;
        }
      });
    }"""
        new_fn = (
            f"    {snippet}\n\n"
            """    function loadSavedPrices() {
      if (typeof CLOUD_SNAPSHOT !== "undefined" && CLOUD_SNAPSHOT && CLOUD_SNAPSHOT.prices) {
        Object.assign(state.livePrices, CLOUD_SNAPSHOT.prices);
      }
      try {
        const savedDate = localStorage.getItem(AB_DATA.storageKey + "_date");
        const raw = localStorage.getItem(AB_DATA.storageKey);
        if (raw && (!CLOUD_SNAPSHOT || savedDate === CLOUD_SNAPSHOT.tradeDate)) {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === "object") Object.assign(state.livePrices, parsed);
        }
      } catch (e) {}
      AB_DATA.stocks.forEach(s => {
        if (typeof state.livePrices[s.id] !== "number" || !isFinite(state.livePrices[s.id]) || state.livePrices[s.id] <= 0) {
          state.livePrices[s.id] = s.t0Price;
        }
      });
    }"""
        )
        if old_fn in html:
            html = html.replace(old_fn, new_fn, 1)
            html = html.replace(
                "localStorage.setItem(AB_DATA.storageKey, JSON.stringify(state.livePrices));",
                'localStorage.setItem(AB_DATA.storageKey, JSON.stringify(state.livePrices));\n        if (typeof CLOUD_SNAPSHOT !== "undefined" && CLOUD_SNAPSHOT) localStorage.setItem(AB_DATA.storageKey + "_date", CLOUD_SNAPSHOT.tradeDate);',
                1,
            )
    DASHBOARD_PATH.write_text(html, encoding="utf-8")


def render_markdown_views(ledger: dict, latest: dict) -> tuple[str, str]:
    fa = ledger["portfolios"]["framework_a"]
    fb = ledger["portfolios"]["framework_b"]
    mkt = latest["market"]
    ret_a = round((fa["current_nav"] - 1.0) * 100.0, 2)
    ret_b = round((fb["current_nav"] - 1.0) * 100.0, 2)
    csi_cum = round(((mkt["csi300_close"] - T0_INDICES["000300.SH"]) / T0_INDICES["000300.SH"]) * 100.0, 2)
    star_cum = round(((mkt["star50_close"] - T0_INDICES["000688.SH"]) / T0_INDICES["000688.SH"]) * 100.0, 2)

    leader = "平局"
    if abs(ret_a - ret_b) >= 0.01:
        leader = f"框架 A 领先 +{ret_a - ret_b:.2f}pp" if ret_a > ret_b else f"框架 B 领先 +{ret_b - ret_a:.2f}pp"

    rows = []
    for pred in ledger["frozen_t0_predictions"]:
        t = pred["ticker"]
        st = latest["stocks"][t]
        m = latest.get("margins", {}).get(t)
        m_str = f"{m['rzye_yi']:.1f}亿 ({m['float_pct']:.2f}%)" if m else "—"
        pa_w = int(round(fa["positions"][t]["weight"] * 100))
        pb_w = int(round(fb["positions"][t]["weight"] * 100))
        hit_a = "✓" if st.get("eval_a", {}).get("in_range") else "—"
        hit_b = "✓" if st.get("eval_b", {}).get("in_range") else "—"
        if st.get("b_stop_alert"):
            hit_b = f"🛑 {st['b_stop_alert']}"
        rows.append(
            f"| **{pred['name']}** `{t}` | {pred['t0_close']:.2f} | **{st['close']:.2f}** | "
            f"{st['daily_chg_pct']:+.2f}% | **{st['cum_ret_pct']:+.2f}%** | {m_str} | "
            f"{pred['framework_a']['target_price'][0]}–{pred['framework_a']['target_price'][1]} ({pa_w}% · {hit_a}) | "
            f"{pred['framework_b']['target_price'][0]}–{pred['framework_b']['target_price'][1]} ({pb_w}% · {hit_b}) |"
        )

    alerts = latest.get("alerts") or []
    alerts_md = "\n".join(f"- {a}" for a in alerts) if alerts else "- 今日 8 只对照股无触发止损线或重大减持/暴雷公告。"

    ai_note = latest.get("ai_commentary")
    ai_block = f"\n### AI 研判摘要（Gemini 联网）\n{ai_note}\n" if ai_note else ""

    checkpoints_rows = []
    for cp in ledger.get("checkpoints", []):
        checkpoints_rows.append(
            f"| **{cp['id']}** | `{cp['date']}` | {cp['label']} | {cp.get('status', 'pending')} | {cp.get('summary', '待到日核验')} |"
        )

    hist_rows = []
    for item in ledger.get("refresh_log", [])[-15:][::-1]:
        hist_rows.append(
            f"| `{item['date']}` | {item['market']['csi300_chg_pct']:+.2f}% | {item['market']['star50_chg_pct']:+.2f}% | "
            f"**{item['framework_a']['nav']:.4f}** ({item['framework_a']['cum_ret_pct']:+.2f}%) | "
            f"**{item['framework_b']['nav']:.4f}** ({item['framework_b']['cum_ret_pct']:+.2f}%) | "
            f"{len(item.get('alerts') or [])} 条 |"
        )

    readme = f"""# 2026Q4–2027Q1 A 股 AI 双方法论实盘 A/B 盲测云端追踪

> **在线实时交互看板**：https://wangzilong19950329-spec.github.io/ai-ab-tracker-2027/  
> **最新自动刷新**：`{latest['date']}`（GitHub Actions 云端自动运行，Mac 关机照跑不误）  
> **基准锁定日**：`2026-12-18`（锚定 `12/17` 收盘价；静态预测 `frozen_t0_predictions` 永不篡改，Git 永久留痕防作弊）  
> **免责声明**：本仓库用于投资方法论实证研究与纪律追踪，不构成具体证券投资建议。

---

## 一、实时记分牌（截至 `{latest['date']}` 收盘）

| 组合 / 基准 | 当前仓位 | 最新净值 | 累计收益（含息） | 历史最大回撤 | 区间命中数 | 当前领先 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **框架 A · `signal-triage`（产业链四门）** | {int(round(sum(p['weight'] for p in fa['positions'].values())*100))}% | **{fa['current_nav']:.4f}** | **{ret_a:+.2f}%** | {fa.get('max_drawdown_pct', 0.0):.2f}% | {latest['framework_a'].get('range_hits', 0)}/8 | {leader} |
| **框架 B · `a-share-power-game`（权力博弈）** | {int(round(sum(p['weight'] for p in fb['positions'].values())*100))}% | **{fb['current_nav']:.4f}** | **{ret_b:+.2f}%** | {fb.get('max_drawdown_pct', 0.0):.2f}% | {latest['framework_b'].get('range_hits', 0)}/8 | — |
| 基准 · 沪深 300 (`000300.SH`) | 100% | `{mkt['csi300_close']:.2f}` | `{csi_cum:+.2f}%`（当日 `{mkt['csi300_chg_pct']:+.2f}%`） | — | — | — |
| 基准 · 科创 50 (`000688.SH`) | 100% | `{mkt['star50_close']:.2f}` | `{star_cum:+.2f}%`（当日 `{mkt['star50_chg_pct']:+.2f}%`） | — | — | — |

### 今日核心警报与事件（`{latest['date']}`）
{alerts_md}
{ai_block}
---

## 二、8 只同股 1v1 实时追踪表（T0 基准 vs `{latest['date']}` 收盘）

| 标的 | T0 基准价 | 最新收盘 | 当日涨跌 | 累计含息回报 | 最新两融（占流通%） | 框架 A 目标区间（仓位·命中） | 框架 B 目标区间（仓位·命中） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
{chr(10).join(rows)}

---

## 三、三大固定验收里程碑（2027-01-18 / 02-18 / 03-18）

| 里程碑 | 考核日期 | 考核重点 | 状态 | 阶段裁决 |
| :--- | :---: | :--- | :---: | :--- |
{chr(10).join(checkpoints_rows)}

---

## 四、近期每日净值流水（最近 15 个交易日）

| 日期 | 沪深300 | 科创50 | 框架 A 净值（累计） | 框架 B 净值（累计） | 当日警报 |
| :--- | :---: | :---: | :---: | :---: | :---: |
{chr(10).join(hist_rows)}

---

## 五、云端自动化架构（3 个定时工作流）

1. **`daily-refresh.yml`**：每周一至周五 `18:30`（北京时间 / UTC `10:30`）自动拉取精确收盘价、东财两融与 17:00 公告，更新账本、本主页与交互式看板 `docs/index.html`；
2. **`monthly-checkpoint.yml`**：`2027-01-18`、`02-18`、`03-18` `20:00`（北京时间）自动执行月度大考评分卡；
3. **`monthly-supplychain.yml`**：每月 `10 日 20:00`（北京时间）自动拉取台交所 OpenAPI 七大 AI 供应链月度法定营收，生成 [monthly_supplychain_log.md](reports/monthly_supplychain_log.md)。

> 可选升级：在仓库 `Settings → Secrets → Actions` 添加 `GEMINI_API_KEY` 即可自动开启每日/月度 Gemini 联网定性研判摘要；不配置则以 0 费用纯确定性模式稳定运行。
"""

    daily_md = f"""# 每日收盘刷新日报 · {latest['date']}

- **沪深 300**：`{mkt['csi300_close']:.2f}` (`{mkt['csi300_chg_pct']:+.2f}%`，较 T0 `{csi_cum:+.2f}%`)
- **科创 50**：`{mkt['star50_close']:.2f}` (`{mkt['star50_chg_pct']:+.2f}%`，较 T0 `{star_cum:+.2f}%`)
- **框架 A 净值**：`{fa['current_nav']:.4f}` (`{ret_a:+.2f}%`，最大回撤 `{fa.get('max_drawdown_pct', 0.0):.2f}%`) — {latest['framework_a']['actions']}
- **框架 B 净值**：`{fb['current_nav']:.4f}` (`{ret_b:+.2f}%`，最大回撤 `{fb.get('max_drawdown_pct', 0.0):.2f}%`) — {latest['framework_b']['actions']}

## 警报与 17:00 公告扫描
{alerts_md}
{ai_block}
## 8 股收盘明细
| 标的 | T0 基准价 | 最新收盘 | 当日涨跌 | 累计含息回报 | 最新两融（占流通%） | 框架 A 目标区间（仓位·命中） | 框架 B 目标区间（仓位·命中） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
{chr(10).join(rows)}
"""
    return readme, daily_md


def run_daily(force: bool = False) -> dict:
    with open(LEDGER_PATH, encoding="utf-8") as f:
        ledger = json.load(f)

    quotes = fetch_all_quotes()
    trade_date = quotes["000300.SH"]["trade_date"]
    if not trade_date:
        trade_date = datetime.date.today().isoformat()

    existing_dates = [x.get("date") for x in ledger.get("refresh_log", [])]
    if trade_date in existing_dates and not force:
        print(f"SKIP: {trade_date} already logged (holiday or duplicate run).")
        return {"skipped": True, "date": trade_date}

    telemetry = fetch_all_telemetry()
    margins = telemetry.get("margins", {})
    announcements = telemetry.get("announcements", {})

    fa = ledger["portfolios"]["framework_a"]
    fb = ledger["portfolios"]["framework_b"]
    pred_map = {p["ticker"]: p for p in ledger["frozen_t0_predictions"]}

    nav_a = 1.0
    nav_b = 1.0
    range_hits_a = 0
    dir_hits_a = 0
    range_hits_b = 0
    dir_hits_b = 0
    stock_perf = {}
    alerts = []

    cutoff_dt = datetime.date.fromisoformat(trade_date) - datetime.timedelta(days=2)

    for ticker, pred in pred_map.items():
        q = quotes[ticker]
        t0 = pred["t0_close"]
        adj_price = q["total_return_adj_price"]
        raw_ret = (adj_price - t0) / t0
        ev_a = eval_prediction(pred["framework_a"], t0, adj_price)
        ev_b = eval_prediction(pred["framework_b"], t0, adj_price)

        if ev_a["in_range"]:
            range_hits_a += 1
        if ev_a["dir_hit"]:
            dir_hits_a += 1
        if ev_b["in_range"]:
            range_hits_b += 1
        if ev_b["dir_hit"]:
            dir_hits_b += 1

        wa = fa["positions"][ticker]["weight"]
        wb = fb["positions"][ticker]["weight"]
        nav_a += wa * raw_ret

        b_stop_alert = None
        eff_ret_b = raw_ret
        if wb > 0:
            if raw_ret <= -0.10:
                eff_ret_b = -0.10
                b_stop_alert = "触发-10%无条件止损"
                alerts.append(f"🛑 **框架 B 硬止损触发**：{pred['name']} (`{ticker}`) 累计跌 `{raw_ret*100:.2f}%`，触及 `-10%` 止损红线！")
            elif raw_ret <= -0.08:
                b_stop_alert = "警戒-8%止损区"
                alerts.append(f"⚠️ **框架 B 止损警戒**：{pred['name']} (`{ticker}`) 累计跌 `{raw_ret*100:.2f}%`，进入 `-8%~-10%` 止损观察区。")
            elif raw_ret >= 0.20:
                b_stop_alert = "触发+20%分批止盈"
                alerts.append(f"💰 **框架 B 止盈触发**：{pred['name']} (`{ticker}`) 累计涨 `+{raw_ret*100:.2f}%`，按纪律减仓 1/3。")
        nav_b += wb * eff_ret_b

        if wa > 0 and raw_ret <= -0.12:
            alerts.append(f"⚠️ **框架 A 持仓深跌核查**：{pred['name']} (`{ticker}`) 累计跌 `{raw_ret*100:.2f}%`，请核查证伪红线。")

        # Margin crowding alerts
        m = margins.get(ticker)
        if m and m["float_pct"] >= 6.0:
            alerts.append(f"🔥 **高两融拥挤警示**：{pred['name']} (`{ticker}`) 融资占流通市值 `{m['float_pct']:.2f}%`（融资余额 `{m['rzye_yi']:.1f}亿`，{m['date']}）。")

        # Recent 17:00 announcement scanner
        for ann in announcements.get(ticker, []):
            try:
                ad = datetime.date.fromisoformat(ann["date"])
            except Exception:
                continue
            if ad >= cutoff_dt and ann["tags"]:
                tag_str = " / ".join(ann["tags"])
                alerts.append(f"{tag_str} · **{pred['name']}** (`{ann['date']}`)：{ann['title']}")

        stock_perf[ticker] = {
            "name": pred["name"],
            "close": q["close"],
            "adj_price": adj_price,
            "daily_chg_pct": q["daily_chg_pct"],
            "cum_ret_pct": round(raw_ret * 100.0, 2),
            "turnover_yi": q.get("turnover_yi", 0.0),
            "eval_a": ev_a,
            "eval_b": ev_b,
            "b_stop_alert": b_stop_alert,
        }

    nav_a = round(nav_a, 4)
    nav_b = round(nav_b, 4)

    # Replace same-date entry if --force, else append
    log = [x for x in ledger.get("refresh_log", []) if x.get("date") != trade_date]
    nav_hist_a = [1.0] + [x["framework_a"]["nav"] for x in log] + [nav_a]
    nav_hist_b = [1.0] + [x["framework_b"]["nav"] for x in log] + [nav_b]
    mdd_a = compute_max_drawdown(nav_hist_a)
    mdd_b = compute_max_drawdown(nav_hist_b)

    ai_commentary = optional_gemini_commentary({
        "date": trade_date,
        "csi300_chg": quotes["000300.SH"]["daily_chg_pct"],
        "star50_chg": quotes["000688.SH"]["daily_chg_pct"],
        "nav_a": nav_a,
        "nav_b": nav_b,
        "stocks": {k: {"name": v["name"], "chg": v["daily_chg_pct"], "cum": v["cum_ret_pct"]} for k, v in stock_perf.items()},
        "alerts": alerts[:8],
    })

    entry = {
        "date": trade_date,
        "market": {
            "csi300_close": quotes["000300.SH"]["close"],
            "csi300_chg_pct": quotes["000300.SH"]["daily_chg_pct"],
            "star50_close": quotes["000688.SH"]["close"],
            "star50_chg_pct": quotes["000688.SH"]["daily_chg_pct"],
            "quote_source": quotes["000300.SH"]["source"],
        },
        "stocks": stock_perf,
        "margins": margins,
        "alerts": alerts,
        "ai_commentary": ai_commentary,
        "framework_a": {
            "nav": nav_a,
            "cum_ret_pct": round((nav_a - 1.0) * 100.0, 2),
            "max_drawdown_pct": mdd_a,
            "range_hits": range_hits_a,
            "dir_hits": dir_hits_a,
            "actions": "维持 65% 仓位（按证伪红线与 AND-Gate 监控）",
        },
        "framework_b": {
            "nav": nav_b,
            "cum_ret_pct": round((nav_b - 1.0) * 100.0, 2),
            "max_drawdown_pct": mdd_b,
            "range_hits": range_hits_b,
            "dir_hits": dir_hits_b,
            "actions": "维持 20% 仓位（严守 8%–10% 止损与 +20% 止盈纪律）",
        },
    }

    log.append(entry)
    ledger["refresh_log"] = log
    fa["current_nav"] = nav_a
    fa["max_drawdown_pct"] = mdd_a
    fb["current_nav"] = nav_b
    fb["max_drawdown_pct"] = mdd_b

    LEDGER_PATH.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    readme_md, daily_md = render_markdown_views(ledger, entry)
    README_PATH.write_text(readme_md, encoding="utf-8")
    REPORT_PATH.write_text(readme_md, encoding="utf-8")
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    (DAILY_DIR / f"{trade_date}.md").write_text(daily_md, encoding="utf-8")
    update_dashboard_html(trade_date, quotes, ledger)

    # Write GitHub Actions Job Summary if available
    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as sf:
            sf.write(daily_md + "\n")

    # Send daily close email report (skipped gracefully if SMTP_PASS secret not configured)
    alert_prefix = f"[⚠️{len(alerts)}警报] " if alerts else ""
    subj = (
        f"{alert_prefix}A股AI双框架日报 {trade_date} | "
        f"A:{nav_a:.4f}({entry['framework_a']['cum_ret_pct']:+.2f}%) "
        f"vs B:{nav_b:.4f}({entry['framework_b']['cum_ret_pct']:+.2f}%)"
    )
    send_report_email(subj, daily_md)

    print(
        f"OK: Logged {trade_date} | A={nav_a:.4f} ({entry['framework_a']['cum_ret_pct']:+.2f}%) "
        f"| B={nav_b:.4f} ({entry['framework_b']['cum_ret_pct']:+.2f}%) | alerts={len(alerts)}"
    )
    return entry


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Overwrite if trade_date already exists")
    args = parser.parse_args()
    run_daily(force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
