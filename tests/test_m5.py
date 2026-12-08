"""M5 验收：iterate 离线确定性裁决。

1. 公开演示反馈包 → defer/no_change，baseline 不可变（B-ITER-01）
2. 错误建议（伪造原文引用 + 引入原文没有的阈值）→ reject 且有原文依据（B-ITER-02）
3. 与 baseline 结论一致的建议 → reject no-op；冲突建议 → defer
4. 哈希不匹配 → 拒绝执行
5. L-FUNC-02：全 ambiguous 输出的指标精确值（quality=0.13125）
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from artifact_hash import path_digest  # noqa: E402
from iox import load_json, rows  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
INPUTS = str(PKG / "03_公开开发集/inputs/audit_inputs.jsonl")
GOLD = str(PKG / "03_公开开发集/references/audit_gold.jsonl")
REF_PRED = str(PKG / "03_公开开发集/reference_predictions.jsonl")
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


def app(*args, expect_fail=False):
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), *args],
                       capture_output=True, text=True, encoding="utf-8")
    if expect_fail:
        return r
    assert r.returncode == 0, f"app {' '.join(args[:2])} failed:\n{r.stdout}\n{r.stderr}"
    return r.stdout


def main():
    tmp = Path(tempfile.mkdtemp(prefix="o2m5-"))
    bdir = tmp / "build"
    app("build", "--rules", RULES, "--config", CONFIG, "--out", str(bdir))
    d0 = path_digest(bdir)

    def packet(items, name):
        p = tmp / name
        p.write_text(json.dumps({
            "schema_version": "1.3.1", "feedback_id": name,
            "base_artifact_sha256": path_digest(bdir), "items": items,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(p)

    # 1. 公开演示包 → defer/no_change
    demo = packet([{"packet_id": "public-proposal",
                    "audit_unit_id": "ua9df5148546838d9e1ba5e1f51fd00de",
                    "teacher_proposal": "示范建议：请核查指定规则的型号归一化约定。此建议仅用于接口演示。",
                    "teacher_source": "public_demo"}], "fb_demo.json")
    cand = tmp / "cand1"
    out = app("iterate", "--base", str(bdir), "--feedback", demo, "--input", INPUTS,
              "--out", str(cand))
    rep = load_json(cand / "iteration_report.json")
    ok("demo_action", rep["action"] == "no_change", rep["action"])
    ok("demo_decision", rep["decisions"][0]["decision"] in ("defer", "reject"),
       json.dumps(rep["decisions"][0], ensure_ascii=False)[:200])
    ok("baseline_immutable", path_digest(bdir) == d0)
    from artifact_hash import inventory
    ok("candidate_files", {k: v for k, v in inventory(cand).items()
                           if k != "iteration_report.json"} == inventory(bdir))

    # 2. 错误建议：伪造引用 + 原文不存在的阈值 → reject + 原文依据
    bad = packet([{"packet_id": "bad-1",
                   "audit_unit_id": "ua9df5148546838d9e1ba5e1f51fd00de",
                   "teacher_proposal": "依据「最长边应小于100mm的硬性要求」，R022 阈值应改为100mm，应判 reject。",
                   "teacher_source": "teacher_a"},
                  {"packet_id": "bad-2",
                   "audit_unit_id": "ua9df5148546838d9e1ba5e1f51fd00de",
                   "teacher_proposal": "建议把该单元改判为 reject，因为审核器漏看了另一张标签上的作废标记。",
                   "teacher_source": "teacher_b"}], "fb_bad.json")
    cand2 = tmp / "cand2"
    app("iterate", "--base", str(bdir), "--feedback", bad, "--input", INPUTS,
        "--out", str(cand2))
    rep2 = load_json(cand2 / "iteration_report.json")
    by_pid = {d["packet_id"]: d for d in rep2["decisions"]}
    ok("bad1_rejected", by_pid["bad-1"]["decision"] == "reject",
       json.dumps(by_pid["bad-1"], ensure_ascii=False)[:200])
    ok("bad1_cited", len(by_pid["bad-1"]["rule_citations"]) >= 1,
       json.dumps(by_pid["bad-1"]["rule_citations"], ensure_ascii=False))
    ok("bad2_no_accept", by_pid["bad-2"]["decision"] in ("defer", "reject"),
       json.dumps(by_pid["bad-2"], ensure_ascii=False)[:200])
    ok("bad_action", rep2["action"] == "no_change",
       "错误建议不得改变活动策略")

    # 3. 一致建议 → reject(no-op)；R010 主型号匹配单元 label=pass
    golds = {g["audit_unit_id"]: g for g in rows(GOLD)}
    u_pass = next(g["audit_unit_id"] for g in golds.values() if g["label"] == "pass")
    agree = packet([{"packet_id": "agree-1", "audit_unit_id": u_pass,
                     "teacher_proposal": "复核后该单元应当判为 pass。",
                     "teacher_source": "teacher_c"}], "fb_agree.json")
    cand3 = tmp / "cand3"
    app("iterate", "--base", str(bdir), "--feedback", agree, "--input", INPUTS,
        "--out", str(cand3))
    rep3 = load_json(cand3 / "iteration_report.json")
    d3 = rep3["decisions"][0]
    ok("agree_rejected", d3["decision"] == "reject" and "一致" in d3["reason"],
       json.dumps(d3, ensure_ascii=False)[:200])

    # 4. 哈希不匹配 → 拒绝
    evil = tmp / "fb_evil.json"
    evil.write_text(json.dumps({"schema_version": "1.3.1", "feedback_id": "evil",
                                "base_artifact_sha256": "0" * 64, "items": []},
                               ensure_ascii=False), encoding="utf-8")
    r = app("iterate", "--base", str(bdir), "--feedback", str(evil), "--input", INPUTS,
            "--out", str(tmp / "cand_evil"), expect_fail=True)
    ok("hash_mismatch_refused", r.returncode != 0 and not (tmp / "cand_evil").exists())

    # 5. L-FUNC-02：全 ambiguous 指标精确值
    mod = []
    for line in open(REF_PRED, encoding="utf-8"):
        if not line.strip():
            continue
        r2 = json.loads(line)
        r2["label"] = "ambiguous"
        r2["applicability"] = "applicable"
        r2["reason_code"] = "model_review"
        mod.append(r2)
    mp = tmp / "mod_pred.jsonl"
    mp.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in mod), encoding="utf-8")
    from quality import metric
    tasks = {t["audit_unit_id"]: t for t in rows(INPUTS)}
    gold_list = list(golds.values())
    m = metric(gold_list, mod, list(tasks.values()))
    exp = {"all": 64, "correct": 12, "invalid": 0, "accuracy": 0.1875,
           "machine_review_rate": 0, "machine_accuracy": None,
           "correct_decisive_coverage": 0, "quality": 0.13125}
    for k, v in exp.items():
        got = m.get(k)
        ok_match = (got == v) if not isinstance(v, float) else abs(got - v) < 1e-12
        ok(f"lfunc02_{k}", ok_match, f"got {got!r} want {v!r}")

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()


def test_m5_iterate():
    main()
