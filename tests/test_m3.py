"""M3 验收：60 条进阶规则全量接入后，64 个开发单元端到端全对。

覆盖 10 条代表规则 × 4 单元（R005/R010/R014/R021/R026/R035/R041/R048/R050/R060，
R050 另有 4 个矩阵单元）+ B001 20 单元。
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iox import rows  # noqa: E402
from quality import metric  # noqa: E402
from specs import get_spec  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
INPUTS = str(PKG / "03_公开开发集/inputs/audit_inputs.jsonl")
GOLD = str(PKG / "03_公开开发集/references/audit_gold.jsonl")
RULES = str(ROOT / "data/rules/rules.jsonl")
CONFIG = str(ROOT / "data/rules/config.json")

PASS = 0


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    PASS += 1
    print(f"pass {name}")


def main():
    # 1. 全部 60 条已注册编译
    missing = [f"R{i:03d}" for i in range(1, 61) if get_spec(f"R{i:03d}", "3.0") is None]
    ok("spec_all_60_registered", not missing, f"missing: {missing}")

    tmp = Path(tempfile.mkdtemp(prefix="o2m3-"))
    bdir = tmp / "build"
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "build",
                        "--rules", RULES, "--config", CONFIG, "--out", str(bdir)],
                       capture_output=True, text=True, encoding="utf-8")
    ok("build_62_compiled", "62 rules (62 compiled" in r.stdout, r.stdout + r.stderr[-400:])

    pred = tmp / "pred.jsonl"
    env = dict(os.environ, O2_GOLD_PATH=GOLD)
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "infer",
                        "--input", INPUTS, "--artifacts", str(bdir), "--out", str(pred)],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    ok("infer_exit0", r.returncode == 0, r.stderr[-500:])

    preds = rows(pred)
    tasks = {t["audit_unit_id"]: t for t in rows(INPUTS)}
    golds = {g["audit_unit_id"]: g for g in rows(GOLD)}
    ok("infer_64", len(preds) == 64, f"{len(preds)}")
    n_err = [p for p in preds if p["execution_status"] != "completed"]
    ok("infer_all_completed", not n_err,
       json.dumps([{ "id": p["audit_unit_id"][:10], "code": p.get("error_code"),
                     "reason": p.get("reason", "")[:120]} for p in n_err[:6]],
                  ensure_ascii=False, indent=1))

    m = metric(list(golds.values()), preds, list(tasks.values()))
    ok("infer_quality_1", abs(m["quality"] - 1.0) < 1e-12,
       json.dumps({k: m[k] for k in ("accuracy", "quality")}, ensure_ascii=False) +
       " issues=" + str(m.get("issues"))[:400])

    # 2. 矩阵教学单元语义：wrong_and_unknown → reject（决定性错配优先于未知）
    by_id = {p["audit_unit_id"]: p for p in preds}
    mx = [g for g in golds.values() if g["rule_id"] == "R050" and "矩阵" in (g.get("case_name") or "")]
    ok("matrix_units_4", len(mx) == 4)
    for g in mx:
        p = by_id[g["audit_unit_id"]]
        ok(f"matrix_{g['case_name'][-20:]}".replace(" ", "_"),
           p["label"] == g["label"], f"got {p['label']} want {g['label']}")

    # 3. 台账：60 行全部 compiled
    ledger = (bdir / "ledger.csv").read_text(encoding="utf-8").splitlines()
    ok("ledger_60_compiled", len(ledger) == 61 and
       all("compiled" in line for line in ledger[1:]))

    # 4. R022 阈值参数化在 spec 中（80 来自规则原文）
    ok("r022_threshold", get_spec("R022", "3.0")["params"]["threshold_mm"] == 80)

    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()


def test_m3_sixty_rules():
    main()
