"""M2 验收：B001 双版本 spec + 确定性引擎。

  1. caps 能力库边界单测（型号归一化 O≠0、公历日期、QLAB 格式、闭区间）
  2. spec 注册表：双版本编译产物，阈值 100/80，版本共存
  3. 引擎对 20 个 B001 开发单元（gold 事实卡基座）：label+applicability 联合全对
  4. 端到端 infer（app.py CLI + gold 感知后端）：B001 子集 quality==1.0
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from artifact_hash import path_digest  # noqa: E402
from engine.capabilities import caps  # noqa: E402
from engine.evaluator import evaluate  # noqa: E402
from iox import load_json, rows  # noqa: E402
from quality import metric  # noqa: E402
from specs import get_spec  # noqa: E402

import goldcards  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
RULES = str(ROOT / "data/rules/rules.jsonl")
CONFIG = str(ROOT / "data/rules/config.json")
INPUTS = str(PKG / "03_公开开发集/inputs/audit_inputs.jsonl")
GOLD = str(PKG / "03_公开开发集/references/audit_gold.jsonl")

PASS = 0


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    PASS += 1
    print(f"pass {name}")


def test_caps():
    ok("nfkc_fullwidth", caps.text_equal("ＡＢ－１", "AB-1"))  # 全角归一
    ok("model_case_space_hyphen", caps.model_equal("edu 753", "EDU-753"))
    ok("model_O_not_zero", not caps.model_equal("EDU-O53", "EDU-053"))  # O≠0
    ok("code_strict", not caps.code_equal("QLAB-753826 ", "qlab-753826"))  # 编号内部须一致
    ok("code_nfkc_only", caps.code_equal("ＱＬＡＢ-753826", "QLAB-753826"))
    ok("qlab_ok", caps.qlab_format_ok("QLAB-753826"))
    for bad in ("QLAB-75382", "QLAB-7538266", "QLAB-75O826", "qlab-753826", "QLAB753826", ""):
        ok(f"qlab_bad_{bad[:12]}", not caps.qlab_format_ok(bad))
    ok("date_valid_leap", caps.parse_date("2032-02-29") is not None)
    ok("date_invalid_feb30", caps.parse_date("2029-02-30") is None)
    ok("date_invalid_format", caps.parse_date("2029-2-30") is None)
    ok("interval_closed", caps.in_closed_interval(caps.parse_date("2029-07-12"),
                                                 caps.parse_date("2029-01-01"),
                                                 caps.parse_date("2029-07-12")) is True)


def test_specs():
    s30, s31 = get_spec("B001", "3.0"), get_spec("B001", "3.1")
    ok("spec_threshold_30", s30["params"]["carrier_threshold_mm"] == 100)
    ok("spec_threshold_31", s31["params"]["carrier_threshold_mm"] == 80)
    ok("spec_engine", s30["engine"] == "b001")
    ok("spec_version_coexist", s30 is not s31 and get_spec("B001", "3.0") is not None)
    ok("spec_quotes_thr", any("100" in q["quote"] for q in s30["source_quotes"])
       and any("80" in q["quote"] for q in s31["source_quotes"]))
    ok("spec_sop_fields", all(k in s30["sop"] for k in
       ("applicability", "decision_order", "label_conditions", "clarifications")))


def test_engine_20_units():
    bad = []
    for task, gold in goldcards.b001_units():
        spec = get_spec("B001", gold["rule_version"])
        cards = goldcards.build_cards(task, gold)
        r = evaluate(task, spec, cards)
        if r["label"] != gold["label"] or r["applicability"] != gold["applicability"]:
            bad.append((gold["audit_unit_id"], gold["rule_version"], gold.get("case_name"),
                        gold["label"], gold["applicability"], r["label"], r["applicability"], r["reason"]))
    ok("engine_20_all_correct", not bad, json.dumps(bad, ensure_ascii=False, indent=1))


def test_e2e_infer():
    tmp = Path(tempfile.mkdtemp(prefix="o2m2-"))
    bdir = tmp / "build"
    subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "build",
                    "--rules", RULES, "--config", CONFIG, "--out", str(bdir)],
                   check=True, capture_output=True, text=True, encoding="utf-8")
    b001_ids = {g["audit_unit_id"] for g in rows(GOLD) if g["rule_id"] == "B001"}
    sub_in = tmp / "b001_inputs.jsonl"
    sub_in.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n"
                              for t in rows(INPUTS) if t["audit_unit_id"] in b001_ids),
                      encoding="utf-8")
    pred = tmp / "pred.jsonl"
    import os
    env = dict(os.environ, O2_GOLD_PATH=GOLD)
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "infer",
                        "--input", str(sub_in), "--artifacts", str(bdir), "--out", str(pred)],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    ok("infer_exit0", r.returncode == 0, r.stderr[-500:])
    preds = rows(pred)
    ok("infer_20_rows", len(preds) == 20, f"{len(preds)}")
    ok("infer_all_completed", all(p["execution_status"] == "completed" for p in preds))

    golds = {g["audit_unit_id"]: g for g in rows(GOLD) if g["rule_id"] == "B001"}
    from contracts import prediction_errors
    tasks = {t["audit_unit_id"]: t for t in rows(sub_in)}
    legal = all(prediction_errors(p, tasks[p["audit_unit_id"]]) == [] for p in preds)
    ok("infer_protocol_legal", legal)

    m = metric(list(golds.values()), preds, list(tasks.values()))
    ok("infer_quality_1", abs(m["quality"] - 1.0) < 1e-12, json.dumps(
        {k: m[k] for k in ("accuracy", "quality", "issues")}, ensure_ascii=False)[:600])

    # 版本隔离：90mm 附签案例组在 3.0 pass / 3.1 reject
    by_id = {p["audit_unit_id"]: p for p in preds}
    dev8 = next(g for g in golds.values() if g.get("case_name") == "90毫米附签" and g["rule_version"] == "3.0")
    dev9 = next(g for g in golds.values() if g.get("case_name") == "90毫米附签" and g["rule_version"] == "3.1")
    ok("version_isolation_90mm", by_id[dev8["audit_unit_id"]]["label"] == "pass"
       and by_id[dev9["audit_unit_id"]]["label"] == "reject")

    # build 幂等不受 B001 spec 编译影响
    bdir2 = tmp / "build2"
    subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "build",
                    "--rules", RULES, "--config", CONFIG, "--out", str(bdir2)],
                   check=True, capture_output=True, text=True, encoding="utf-8")
    ok("build_still_idempotent", path_digest(bdir) == path_digest(bdir2))

    # 产物中 B001 已 compiled，SOP 已生成且与 spec 同源
    sop30 = load_json(bdir / "rules" / "B001@3.0" / "sop.json")
    ok("sop_generated", sop30["rule_id"] == "B001" and sop30["rule_version"] == "3.0"
       and sop30["sop"]["decision_order"][0] == "适用性")
    ledger = (bdir / "ledger.csv").read_text(encoding="utf-8").splitlines()
    ok("ledger_still_60", len(ledger) == 61 and "B001" not in "".join(ledger[1:]))


def main():
    test_caps()
    test_specs()
    test_engine_20_units()
    test_e2e_infer()
    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()
