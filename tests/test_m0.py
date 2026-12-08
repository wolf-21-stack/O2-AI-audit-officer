"""M0 冒烟：接口与契约自检（离线，不调模型，不读隐藏答案）。

对应官方 smoke.py 的自查范围，适配本项目结构：
  1. 哈希契约 fixture 向量
  2. build 幂等（新目录 ×2 / 同目录清空重建）
  3. manifest/台账结构
  4. 离线 infer 全部 error 且逐条合法（prediction_errors 通过）
  5. 离线 annotate 失败记录保留
  6. iterate no_change 且 baseline 不可变
  7. evaluate demo 插件对官方参考输出 quality==1
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
sys.path.insert(0, str(SRC))

from artifact_hash import path_digest, tree_digest  # noqa: E402
from contracts import prediction_errors  # noqa: E402
from iox import load_json, rows  # noqa: E402

RULES = str(ROOT / "data/rules/rules.jsonl")
CONFIG = str(ROOT / "data/rules/config.json")
INPUTS = str(PKG / "03_公开开发集/inputs/audit_inputs.jsonl")
GOLD = str(PKG / "03_公开开发集/references/audit_gold.jsonl")
REF_PRED = str(PKG / "03_公开开发集/reference_predictions.jsonl")
TARGETS = str(PKG / "03_公开开发集/标注样例/inputs/targets.jsonl")
FEEDBACK = ROOT / "data/feedback.example.json"

PASS = 0


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    PASS += 1
    print(f"pass {name}")


def app(*args, clear_openai=True):
    env = dict(os.environ)
    if clear_openai:
        for k in list(env):
            if k.startswith("OPENAI_"):
                env.pop(k)
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), *args],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode:
        raise AssertionError(f"app {' '.join(args[:2])} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def main():
    tmp = Path(tempfile.mkdtemp(prefix="o2m0-"))

    # 1. 哈希契约
    exp = load_json(PKG / "02_协议与评分/hash_fixture_expected.json")
    got = tree_digest(PKG / "02_协议与评分/hash_fixture")
    ok("hash_fixture", got == exp["tree_sha256"], f"{got} != {exp['tree_sha256']}")

    # 2. build 幂等
    b1, b2 = tmp / "b1", tmp / "b2"
    app("build", "--rules", RULES, "--config", CONFIG, "--out", str(b1))
    d1 = path_digest(b1)
    app("build", "--rules", RULES, "--config", CONFIG, "--out", str(b2))
    ok("build_fresh_dirs_equal", path_digest(b2) == d1)
    app("build", "--rules", RULES, "--config", CONFIG, "--out", str(b1))  # 同目录清空重建
    ok("build_rebuild_idempotent", path_digest(b1) == d1)

    # 3. manifest 与台账
    manifest = load_json(b1 / "artifact_manifest.json")
    entries = manifest["entries"]
    keys = [e["rule_id"] + "@" + e["rule_version"] for e in entries]
    ok("manifest_62", len(entries) == 62 and len(set(keys)) == 62)
    ok("manifest_sha", all(e["sha256"] == path_digest(b1 / e["path"]) for e in entries))
    ok("manifest_version", all(e["artifact_version"] == "av-" + e["sha256"][:16] for e in entries))
    ledger = (b1 / "ledger.csv").read_text(encoding="utf-8").splitlines()
    ok("ledger_60", len(ledger) == 61 and ledger[0].startswith("rule_id,rule_version,build_status"))
    ok("ledger_rule_ids", all(ledger[i].startswith(f"R{str(i).zfill(3)},") for i in range(1, 61)))
    meta = load_json(b1 / "build_meta.json")
    ok("base_rules_tracked", set(meta["base_rules"]) == {"B001@3.0", "B001@3.1"})

    # 4. infer：62 条全编译（M3 后）→ 64 单元全 completed（gold 感知后端）且记录合法
    pred = tmp / "pred.jsonl"
    app("infer", "--input", INPUTS, "--artifacts", str(b1), "--out", str(pred))
    tasks = {t["audit_unit_id"]: t for t in rows(INPUTS)}
    preds = rows(pred)
    ok("infer_count", len(preds) == 64)
    n_completed = sum(1 for r in preds if r["execution_status"] == "completed")
    ok("infer_all_completed", n_completed == 64,
       str([r["audit_unit_id"][:10] + ":" + str(r.get("error_code")) for r in preds
            if r["execution_status"] != "completed"][:5]))
    ev = {e["rule_id"] + "@" + e["rule_version"]: e for e in entries}
    ok("infer_version_binding",
       all(r["artifact_version"] == ev[r["rule_id"] + "@" + r["rule_version"]]["artifact_version"] for r in preds))
    ok("infer_error_legal", all(prediction_errors(r, tasks[r["audit_unit_id"]]) == [] for r in preds))
    ok("infer_trace", Path(str(pred) + ".trace.jsonl").exists())

    # 5. annotate（M4 后）：3 个官方标注目标全部产出，无失败
    ann = tmp / "ann.jsonl"
    app("annotate", "--input", INPUTS, "--targets", TARGETS, "--artifacts", str(b1), "--out", str(ann))
    fails = load_json(str(ann) + ".errors.json")
    ok("annotate_3_records", len(rows(ann)) == 3 and fails == [],
       json.dumps(fails, ensure_ascii=False)[:300])

    # 6. iterate no_change：baseline 不可变
    fb = load_json(FEEDBACK)
    fb["base_artifact_sha256"] = path_digest(b1)
    fbp = tmp / "fb.json"
    fbp.write_text(json.dumps(fb, ensure_ascii=False), encoding="utf-8")
    cand = tmp / "cand"
    app("iterate", "--base", str(b1), "--feedback", str(fbp), "--input", INPUTS, "--out", str(cand))
    from artifact_hash import inventory
    ok("iterate_baseline_unchanged", path_digest(b1) == d1)
    inv_b, inv_c = inventory(b1), inventory(cand)
    ok("iterate_candidate_files", {k: v for k, v in inv_c.items() if k != "iteration_report.json"} == inv_b)
    report = load_json(cand / "iteration_report.json")
    ok("iterate_report", report["action"] == "no_change" and len(report["decisions"]) == len(fb["items"]))

    # 7. evaluate：demo 插件对官方参考输出 quality==1
    rep = tmp / "report.json"
    app("evaluate", "--plugin", "plugins.demo:conclusion", "--inputs", INPUTS,
        "--outputs", REF_PRED, "--references", GOLD, "--out", str(rep))
    m = load_json(rep)["metrics"]
    ok("evaluate_quality1", m["quality"] == 1 and m["accuracy"] == 1)

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()


def test_m0_protocol():
    main()
