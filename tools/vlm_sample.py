"""vlm 后端小样验证：选代表单元并发感知→引擎裁决→对照 gold。

用法：
  LLM_API_KEY/LLM_BASE_URL 已在环境 → 本脚本自动映射到 OPENAI_*
  python tools/vlm_sample.py [N 单元数，默认 12]
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("OPENAI_BASE_URL", os.environ.get("LLM_BASE_URL", ""))
os.environ.setdefault("OPENAI_API_KEY", os.environ.get("LLM_API_KEY", ""))

import gateway  # noqa: E402
import perceive  # noqa: E402
from engine.evaluator import evaluate  # noqa: E402
from iox import rows  # noqa: E402
from specs import get_spec  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")
MODEL = os.environ.get("O2_VLM_MODEL", "deepseek-flash")

# 代表性单元：每类感知形态至少 1 个
PICK_CASES = [
    ("R010", "主型号匹配"), ("R010", "允许型号归一"), ("R010", "兼容不替代"),
    ("R021", "同标签"), ("R021", "分标签"), ("R026", "三角单点"), ("R026", "无点"),
    ("R041", "差距过大"), ("R050", "矩阵关系恢复 match"), ("R050", "矩阵关系恢复 swap"),
    ("R050", "一项不可读"),
]
B001_IDS = ["u5795173a64dcbc749884037b2221ed52"]  # R021 分标签备用


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    gateway.set_model(MODEL)
    perceive.set_policy({"model": MODEL})
    tasks = {t["audit_unit_id"]: t for t in rows(PKG / "inputs/audit_inputs.jsonl")}
    golds = [g for g in rows(PKG / "references/audit_gold.jsonl")]
    chosen = []
    seen_cases = set()
    for g in golds:
        key = (g["rule_id"], g.get("case_name"))
        if key in PICK_CASES and key not in seen_cases and len(chosen) < n:
            seen_cases.add(key)
            chosen.append(g)
    # B001 补一个（附签/复合规则）
    for g in golds:
        if g["rule_id"] == "B001" and len(chosen) < n and g["audit_unit_id"] not in {c["audit_unit_id"] for c in chosen}:
            chosen.append(g)
            break

    print(f"小样 {len(chosen)} 单元 | model={MODEL}")
    results, t0 = [], time.monotonic()

    def run_one(g):
        t = tasks[g["audit_unit_id"]]
        spec = get_spec(t["rule_id"], t["rule_version"])
        traces = []
        try:
            cards = perceive.fact_cards(t, str(PKG / "inputs"), spec, traces)
            r = evaluate(t, spec, cards)
            return {"unit": g["audit_unit_id"], "rule": g["rule_id"],
                    "case": g.get("case_name"), "want": g["label"],
                    "got": r["label"], "code": r["reason_code"], "ok": r["label"] == g["label"]}
        except Exception as e:
            return {"unit": g["audit_unit_id"], "rule": g["rule_id"], "case": g.get("case_name"),
                    "want": g["label"], "got": "ERROR", "code": getattr(e, "error_code", type(e).__name__),
                    "ok": False, "err": str(e)[:150]}

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(run_one, chosen))

    n_ok = sum(1 for r in results if r["ok"])
    for r in results:
        mark = "✓" if r["ok"] else "✗"
        print(f"{mark} {r['rule']} {r['case']} want={r['want']} got={r['got']} ({r['code']})")
        if not r["ok"] and r.get("err"):
            print(f"   err: {r['err']}")
    dt = time.monotonic() - t0
    print(f"\n准确 {n_ok}/{len(results)} | 耗时 {dt:.0f}s | 平均 {dt/len(results):.1f}s/单元(6并发)")
    print("tokens:", json.dumps(gateway.USAGE_LOG[-1].get("usage", {}) if gateway.USAGE_LOG else {}))


if __name__ == "__main__":
    main()
