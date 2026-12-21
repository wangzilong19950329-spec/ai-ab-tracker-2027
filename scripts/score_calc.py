#!/usr/bin/env python3
"""Exact weighted score & position-sizing calculator for the A-Share Power Game framework.

Usage:
  python3 score_calc.py --rules 1 --national 0 --industrial 2 \
    --institutional -1 --micro -2 --tape -1 --fundamental 3 [--veto "reason"]
"""

from __future__ import annotations

import argparse
import json
import sys

WEIGHTS = {
    "rules": ("第一层：规则信号", 0.30),
    "national": ("第二层：国家队/系统性资金", 0.25),
    "industrial": ("第三层：产业资本行为", 0.20),
    "institutional": ("第四层：机构行为", 0.12),
    "micro": ("第五层：微观结构与情绪", 0.05),
    "tape": ("第六层：盘面数据", 0.03),
    "fundamental": ("第七层：公司基本面", 0.05),
}


def classify(score: float, vetoes: list[str]) -> dict:
    if vetoes:
        return {
            "zone": "一票否决（禁止进场）",
            "total_position": "0%",
            "single_stock_cap": "0%",
            "action": f"触发入场否决清单（{'；'.join(vetoes)}），无条件空仓/观望",
        }
    if score >= 50:
        return {
            "zone": "多因素共振（+50以上）",
            "total_position": "20%–30%",
            "single_stock_cap": "20%",
            "action": "分批建仓（首仓 ≤ 计划仓位 1/3）",
        }
    if score >= 25:
        return {
            "zone": "偏有利（+25 至 +49）",
            "total_position": "10%–20%",
            "single_stock_cap": "10%",
            "action": "小仓试错（首仓 ≤ 5%）",
        }
    if score >= -24:
        return {
            "zone": "中性 / 矛盾区间（-24 至 +24）",
            "total_position": "0%–5%",
            "single_stock_cap": "5%",
            "action": "仅观察 / 不追高（等关键信号转向）",
        }
    if score >= -49:
        return {
            "zone": "偏不利（-49 至 -25）",
            "total_position": "0%",
            "single_stock_cap": "0%",
            "action": "空仓回避（持仓须按纪律清仓）",
        }
    return {
        "zone": "极端不利（-50以下）",
        "total_position": "0%",
        "single_stock_cap": "0%",
        "action": "坚决空仓（严防流动性踩踏）",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compute A-Share Power Game weighted score (-100 to +100).")
    for key, (label, weight) in WEIGHTS.items():
        parser.add_argument(f"--{key}", type=float, required=True, help=f"{label} ({int(weight*100)}%%), range -5 to +5")
    parser.add_argument("--veto", action="append", default=[], help="Triggered hard-veto item (repeatable)")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    args = parser.parse_args()

    breakdown = []
    total = 0.0
    for key, (label, weight) in WEIGHTS.items():
        val = getattr(args, key)
        if val < -5.0 or val > 5.0:
            print(f"ERROR: --{key} ({val}) must be between -5 and +5", file=sys.stderr)
            return 2
        contrib = round(val * weight * 20.0, 2)
        total += contrib
        breakdown.append({
            "layer": key,
            "label": label,
            "weight_pct": int(round(weight * 100)),
            "raw_score": val,
            "weighted_contribution": contrib,
        })

    total = round(total, 2)
    verdict = classify(total, args.veto)
    result = {
        "weighted_total": total,
        "vetoes": args.veto,
        "verdict": verdict,
        "breakdown": breakdown,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"加权总分: {total:+.2f} / 100")
        print(f"区间定性: {verdict['zone']}")
        print(f"仓位上限: 总仓位 {verdict['total_position']} | 单票上限 {verdict['single_stock_cap']}")
        print(f"执行动作: {verdict['action']}")
        print("-" * 60)
        for row in breakdown:
            print(f"{row['label']:<18} ({row['weight_pct']:>2}%): 评分 {row['raw_score']:+5.2f} -> 贡献 {row['weighted_contribution']:+6.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
