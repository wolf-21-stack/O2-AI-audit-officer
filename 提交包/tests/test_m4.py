"""M4 验收：标注 8 字段记录。官方标注样例 3 目标全部联合正确（7/7），
矩阵单元目标语义正确（value 用有/无记录文字、bbox 圈格、label=整单元结论）。
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iox import load_json, rows, write_jsonl  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
ANNO = PKG / "03_公开开发集/标注样例"
GOLD = PKG / "03_公开开发集/references/audit_gold.jsonl"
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


def _nfkc(s):
    import unicodedata
    return unicodedata.normalize("NFKC", str(s)).strip() if s is not None else None


def _iou(a, b):
    if not a or not b:
        return 0.0
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def main():
    tmp = Path(tempfile.mkdtemp(prefix="o2m4-"))
    bdir = tmp / "build"
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "build",
                        "--rules", RULES, "--config", CONFIG, "--out", str(bdir)],
                       capture_output=True, text=True, encoding="utf-8")
    ok("build_ok", "62 rules (62 compiled" in r.stdout, r.stdout + r.stderr[-300:])

    pred = tmp / "anno.jsonl"
    env = dict(os.environ, O2_GOLD_PATH=str(GOLD))
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "annotate",
                        "--input", str(ANNO / "inputs/tasks.jsonl"),
                        "--targets", str(ANNO / "inputs/targets.jsonl"),
                        "--artifacts", str(bdir), "--out", str(pred)],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    ok("annotate_ok", r.returncode == 0 and "0 failures" in r.stdout,
       r.stdout + r.stderr[-400:])

    golds = {g["annotation_id"]: g for g in
             rows(ANNO / "references/annotation_gold.jsonl")}
    preds = {p["annotation_id"]: p for p in rows(pred)}
    ok("anno_all_3", len(preds) == 3, f"{len(preds)}")
    for aid, g in golds.items():
        p = preds.get(aid)
        assert p is not None
        v_ok = p["value"] == g["expected_value"] or (
            g["expected_value"] is not None and _nfkc(p["value"]) == _nfkc(g["expected_value"]))
        s_ok = p["status"] == g["expected_status"]
        l_ok = p["label"] == g["expected_label"]
        i = _iou(p.get("bbox"), g["expected_bbox"])
        ok(f"anno_{aid[-6:]}", v_ok and s_ok and l_ok and i >= g["bbox_iou_min"],
           json.dumps({"value": p.get("value"), "status": p.get("status"),
                       "label": p.get("label"), "iou": round(i, 3),
                       "want": [g["expected_value"], g["expected_status"],
                                g["expected_label"]]}, ensure_ascii=False))

    # 矩阵单元目标：R050 match 单元 T1×P279（有记录）与 T2×P470（无记录）
    sys.path.insert(0, str(ROOT / "src"))
    from specs import get_spec
    from perceive import set_policy, fact_cards
    from annotator import annotate_target

    set_policy({"model": None})  # gold 后端
    tasks = {t["audit_unit_id"]: t for t in rows(PKG / "03_公开开发集/inputs/audit_inputs.jsonl")}
    dev_gold = {g["audit_unit_id"]: g for g in rows(GOLD)}
    unit_gold = next(g for g in dev_gold.values()
                     if g["rule_id"] == "R050" and g.get("case_name") == "矩阵关系恢复 match")
    t = tasks[unit_gold["audit_unit_id"]]
    spec = get_spec("R050", "3.0")
    traces = []
    cards = fact_cards(t, str(PKG / "03_公开开发集/inputs"), spec, traces)
    mid = t["materials"][0]["material_id"]
    base = {"annotation_id": "mx-1", "audit_unit_id": t["audit_unit_id"],
            "material_id": mid, "page_index": 1,
            "value_type": "string_or_null", "normalization": "unicode_nfkc_strip",
            "bbox_format": "normalized_xyxy"}
    r1 = annotate_target(dict(base, target="输出第T1行P279列单元状态：有记录输出“有记录”，无记录输出“无记录”。bbox圈该格。"),
                         t, spec, cards)
    ok("mx_present", r1["value"] == "有记录" and r1["status"] == "value" and
       r1["label"] == "pass" and r1["bbox"] is not None,
       json.dumps(r1, ensure_ascii=False))
    r2 = annotate_target(dict(base, annotation_id="mx-2",
                              target="输出第T2行P470列单元状态：有记录输出“有记录”，无记录输出“无记录”。bbox圈该格。"),
                         t, spec, cards)
    ok("mx_absent", r2["value"] == "无记录" and r2["status"] == "value" and r2["label"] == "pass",
       json.dumps(r2, ensure_ascii=False))

    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()


def test_m4_annotate():
    main()
