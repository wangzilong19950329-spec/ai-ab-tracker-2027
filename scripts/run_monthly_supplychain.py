#!/usr/bin/env python3
"""Monthly 10th Taiwan AI Supply-Chain Statutory Revenue Telemetry (TWSE OpenAPI)."""

import datetime
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from send_email import send_report_email  # noqa: E402
HIST_PATH = ROOT / "data" / "monthly_supplychain_history.json"
LOG_MD_PATH = ROOT / "reports" / "monthly_supplychain_log.md"

TW_TARGETS = {
    "2330": ("台积电 TSMC", "晶圆代工与 CoWoS", "全产业链总闸门"),
    "2317": ("鸿海 Hon Hai", "NV 整机柜代工", "工业富联 (601138.SH)"),
    "2382": ("广达 Quanta", "AI 服务器整机柜", "工业富联 / 浪潮信息"),
    "6669": ("纬颖 Wiwynn", "北美云厂 ASIC/GPU 服务器", "北美 CapEx 实单验证"),
    "3017": ("奇鋐 AVC", "AI 液冷散热龙头", "英维克 (002837.SZ) 直接参照"),
    "2383": ("台光电 EMC", "AI 高阶覆铜板 CCL", "沪电股份 (002463.SZ) / 胜宏科技 (300476.SZ)"),
    "3037": ("欣兴 Unimicron", "ABF 载板", "封装与高端 PCB 景气度"),
}


def roc_ym_to_iso(roc_ym: str) -> str:
    s = str(roc_ym).strip()
    if len(s) >= 5:
        y = int(s[:-2]) + 1911
        m = int(s[-2:])
        return f"{y:04d}-{m:02d}"
    return s


def classify_signal(yoy: float, mom: float) -> str:
    if yoy >= 30.0 and mom >= -10.0:
        return "🟢 强扩张"
    if yoy >= 10.0 and mom >= -15.0:
        return "🟢 稳健扩张"
    if yoy >= 0.0:
        return "🟡 减速观察"
    return "🔴 同比转负预警"


def main() -> int:
    url = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        rows = json.loads(resp.read().decode("utf-8", errors="replace"))

    parsed = []
    period_iso = ""
    for r in rows:
        code = str(r.get("公司代號", "")).strip()
        if code not in TW_TARGETS:
            continue
        name, role, mapping = TW_TARGETS[code]
        period_iso = roc_ym_to_iso(r.get("資料年月", ""))
        rev_k = float(r.get("營業收入-當月營收") or 0)
        rev_ntd_b = round(rev_k / 1e6, 2)  # thousand -> billion NTD
        mom = round(float(r.get("營業收入-上月比較增減(%)") or 0), 2)
        yoy = round(float(r.get("營業收入-去年同月增減(%)") or 0), 2)
        ytd_yoy = round(float(r.get("累計營業收入-前期比較增減(%)") or 0), 2)
        sig = classify_signal(yoy, mom)
        parsed.append({
            "code": code,
            "name": name,
            "role": role,
            "a_share_mapping": mapping,
            "period": period_iso,
            "rev_ntd_b": rev_ntd_b,
            "mom_pct": mom,
            "yoy_pct": yoy,
            "ytd_yoy_pct": ytd_yoy,
            "signal": sig,
        })

    order = list(TW_TARGETS.keys())
    parsed.sort(key=lambda x: order.index(x["code"]))

    history = []
    if HIST_PATH.exists():
        history = json.loads(HIST_PATH.read_text(encoding="utf-8"))
    history = [h for h in history if h.get("period") != period_iso]
    history.append({
        "fetched_at": datetime.date.today().isoformat(),
        "period": period_iso,
        "items": parsed,
    })
    HIST_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Rebuild Markdown log (newest period on top)
    sections = ["# 台湾核心 AI 供应链法定月报自动巡检日志（TWSE OpenAPI）\n"]
    for h in reversed(history):
        sections.append(f"## {h['period']} 月度法定营收（抓取日：`{h['fetched_at']}`）\n")
        sections.append("| 台股代码 | 公司 | 环节 | 当月营收 (亿NTD) | 环比 MoM | 同比 YoY | 累计 YoY | 信号 | A 股映射标的 |")
        sections.append("| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |")
        for it in h["items"]:
            sections.append(
                f"| `{it['code']}.TW` | **{it['name']}** | {it['role']} | {it['rev_ntd_b']:.2f} | "
                f"{it['mom_pct']:+.2f}% | **{it['yoy_pct']:+.2f}%** | {it['ytd_yoy_pct']:+.2f}% | "
                f"{it['signal']} | {it['a_share_mapping']} |"
            )
        sections.append("")

    md_text = "\n".join(sections) + "\n"
    LOG_MD_PATH.write_text(md_text, encoding="utf-8")

    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as sf:
            sf.write(md_text)

    send_report_email(f"【台系月报巡检】{period_iso} AI供应链7大龙头法定营收与A股映射", md_text)

    print(f"OK: TWSE {period_iso} monthly revenue logged ({len(parsed)}/7 bellwethers).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
