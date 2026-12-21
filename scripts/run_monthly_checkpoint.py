#!/usr/bin/env python3
"""Monthly A/B Checkpoint Evaluator for T+1M (2027-01-18), T+2M (2027-02-18), T+3M (2027-03-18)."""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from run_daily_refresh import LEDGER_PATH, T0_INDICES, render_markdown_views, run_daily  # noqa: E402
from send_email import send_report_email  # noqa: E402

REPORTS_DIR = ROOT / "reports"
README_PATH = ROOT / "README.md"
REPORT_PATH = ROOT / "reports" / "ab_benchmark_report.md"


def detect_checkpoint_id(today_str: str) -> str:
    month = int(today_str.split("-")[1])
    if month == 1:
        return "T+1M"
    if month == 2:
        return "T+2M"
    if month == 3:
        return "T+3M"
    return f"ADHOC-{today_str}"


def score_framework(entry: dict, fw_key: str, csi_ret: float) -> dict:
    fw = entry[fw_key]
    # 1. Accuracy (35 pts): range hits (20 pts) + direction hits (15 pts)
    acc_score = (fw.get("range_hits", 0) / 8.0) * 20.0 + (fw.get("dir_hits", 0) / 8.0) * 15.0
    # 2. Return & Alpha (35 pts): base 17.5 + excess return vs CSI300 scaled (capped 0..35)
    excess = fw["cum_ret_pct"] - csi_ret
    ret_score = max(0.0, min(35.0, 17.5 + excess * 1.2 + fw["cum_ret_pct"] * 0.5))
    # 3. Risk Control (30 pts): penalize max drawdown (0% DD = 30 pts, -15% DD = 0 pts)
    mdd_abs = abs(fw.get("max_drawdown_pct", 0.0))
    risk_score = max(0.0, min(30.0, 30.0 - mdd_abs * 2.0))
    total = round(acc_score + ret_score + risk_score, 1)
    calmar = round(fw["cum_ret_pct"] / mdd_abs, 2) if mdd_abs >= 0.1 else None
    return {
        "accuracy_35": round(acc_score, 1),
        "return_35": round(ret_score, 1),
        "risk_30": round(risk_score, 1),
        "total_100": total,
        "calmar": calmar,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", default="", help="Override checkpoint ID (e.g. T+1M, T+2M, T+3M)")
    args = parser.parse_args()

    # Ensure latest trading day is logged first
    run_daily(force=True)

    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    latest = ledger["refresh_log"][-1]
    trade_date = latest["date"]
    cp_id = args.checkpoint or detect_checkpoint_id(trade_date)

    csi_ret = round(
        ((latest["market"]["csi300_close"] - T0_INDICES["000300.SH"]) / T0_INDICES["000300.SH"]) * 100.0, 2
    )
    sa = score_framework(latest, "framework_a", csi_ret)
    sb = score_framework(latest, "framework_b", csi_ret)

    if abs(sa["total_100"] - sb["total_100"]) < 1.0:
        winner = "平局（综合得分差距 <1 分）"
    elif sa["total_100"] > sb["total_100"]:
        winner = f"框架 A（signal-triage）胜出（{sa['total_100']} vs {sb['total_100']}）"
    else:
        winner = f"框架 B（a-share-power-game）胜出（{sb['total_100']} vs {sa['total_100']}）"

    summary_line = (
        f"{winner}｜A 净值 {latest['framework_a']['nav']:.4f}（{latest['framework_a']['cum_ret_pct']:+.2f}%，回撤 {latest['framework_a']['max_drawdown_pct']:.2f}%）"
        f" vs B 净值 {latest['framework_b']['nav']:.4f}（{latest['framework_b']['cum_ret_pct']:+.2f}%，回撤 {latest['framework_b']['max_drawdown_pct']:.2f}%）"
    )

    updated = False
    for cp in ledger.get("checkpoints", []):
        if cp["id"] == cp_id:
            cp["status"] = f"done ({trade_date})"
            cp["summary"] = summary_line
            cp["scores"] = {"framework_a": sa, "framework_b": sb}
            updated = True
    if not updated:
        ledger.setdefault("checkpoints", []).append({
            "id": cp_id,
            "date": trade_date,
            "label": "手动加试检查点",
            "status": f"done ({trade_date})",
            "summary": summary_line,
            "scores": {"framework_a": sa, "framework_b": sb},
        })

    LEDGER_PATH.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    readme_md, _ = render_markdown_views(ledger, latest)
    README_PATH.write_text(readme_md, encoding="utf-8")
    REPORT_PATH.write_text(readme_md, encoding="utf-8")

    cp_md = f"""# A/B 盲测月度大考报告 · {cp_id}（{trade_date}）

> **阶段裁决**：**{winner}**  
> **同期基准**：沪深 300 累计 `{csi_ret:+.2f}%`

## 综合百分制评分卡（准度 35 + 收益超额 35 + 风控 30）

| 评估维度 | 框架 A（`signal-triage`） | 框架 B（`a-share-power-game`） |
| :--- | :---: | :---: |
| 静态 T0 预测准度（35 分） | **{sa['accuracy_35']}**（区间 {latest['framework_a']['range_hits']}/8 · 方向 {latest['framework_a']['dir_hits']}/8） | **{sb['accuracy_35']}**（区间 {latest['framework_b']['range_hits']}/8 · 方向 {latest['framework_b']['dir_hits']}/8） |
| 动态净值与超额收益（35 分） | **{sa['return_35']}**（净值 `{latest['framework_a']['nav']:.4f}` · `{latest['framework_a']['cum_ret_pct']:+.2f}%`） | **{sb['return_35']}**（净值 `{latest['framework_b']['nav']:.4f}` · `{latest['framework_b']['cum_ret_pct']:+.2f}%`） |
| 最大回撤与风控质量（30 分） | **{sa['risk_30']}**（最大回撤 `{latest['framework_a']['max_drawdown_pct']:.2f}%`） | **{sb['risk_30']}**（最大回撤 `{latest['framework_b']['max_drawdown_pct']:.2f}%`） |
| **综合总分（100 分）** | **`{sa['total_100']}`** | **`{sb['total_100']}`** |
"""
    out_file = REPORTS_DIR / f"checkpoint_{cp_id}_{trade_date}.md"
    out_file.write_text(cp_md, encoding="utf-8")

    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if gh_summary:
        with open(gh_summary, "a", encoding="utf-8") as sf:
            sf.write(cp_md + "\n")

    send_report_email(f"【月度大考 {cp_id}】A股AI双框架裁决 ({trade_date})：{winner}", cp_md)

    print(f"CHECKPOINT {cp_id} COMPLETE: {summary_line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
