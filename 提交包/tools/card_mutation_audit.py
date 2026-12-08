"""感知卡结构变异审计：引擎对「另一个合格感知器」的结构差异是否稳健。

背景（真实事故）：gold 卡 64/64 全对，但 vlm 卡让 R050「一项不可读」从 ambiguous
翻成 reject——gold 卡把配对行放 text_lines，vlm 卡放 labels.fields，引擎只吃前者。
本工具对 64 开发单元的 gold 卡施加「语义保持、结构不同」的变异（合格感知器看同一张
图完全可能输出的形式），任何结论翻转 = 引擎脆弱点。

变异族（均为合法感知差异，非契约违规）：
  fields_only   字段行从 text_lines 移除（信息保留在 labels.fields）
  mask_text     不可读值的 {MASK} 占位作为"可读文本行"出现（VLM 常见行为）
  noise_flip    noise 标志全部翻转（噪声判定是感知自由度）
  bbox_null     全部 bbox 置 null（契约允许"定位不了给 null"）
  split_labels  多字段标签拆成单字段标签（边界可辨认时的合法再划分）
  tri_null      connected/is_standard_front_view/boundaries → null（不确定=null）
  combo         fields_only + bbox_null + tri_null 组合

用法：
  python tools/card_mutation_audit.py            # 全量 64 单元，写报告
  python tools/card_mutation_audit.py --subset 8 # 子集（测试用）
"""
import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import perceive  # noqa: E402
from engine.evaluator import evaluate  # noqa: E402
from iox import rows  # noqa: E402
from specs import get_spec  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")
FAMILIES = ("fields_only", "mask_text", "noise_flip", "bbox_null",
            "split_labels", "tri_null", "combo")


# --------------------------------------------------------------- 变异算子 ----

def _line_to_field_map(card):
    """字段行文本集合（用于识别哪些 text_lines 是字段行）。"""
    out = set()
    for lb in card.get("labels", []):
        for f in lb.get("fields", []):
            if f.get("line"):
                out.add(f["line"].strip())
    return out


def m_fields_only(cards):
    """字段行从 text_lines 迁入 labels.fields 后裁剪 text_lines（信息保持）。"""
    import re
    for c in cards:
        fields_present = set()
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                if f.get("line"):
                    fields_present.add(f["line"].strip())
        kept = []
        for t in c.get("text_lines", []):
            txt = t.get("text", "").strip()
            if t.get("noise") or txt in fields_present:
                kept.append(t)
                continue
            m = re.match(r"^(\S+)\s*→\s*(\S*)$", txt)
            if m and t.get("readable"):
                # 配对行迁入 fields（值空/不可读 → readable=false 契约）
                val = m.group(2) or None
                readable = val is not None
                for lb in c["labels"]:
                    lb.setdefault("fields", []).append(
                        {"name": m.group(1), "value": val, "line": txt,
                         "bbox": t.get("bbox"), "readable": readable})
                continue  # 从 text_lines 移除
            kept.append(t)
        c["text_lines"] = kept


def m_mask_text(cards):
    for c in cards:
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                if not f.get("readable") and f.get("name"):
                    line = f"{f['name']}：{{MASK}}"
                    f["line"] = line
                    c.setdefault("text_lines", []).append(
                        {"text": line, "bbox": f.get("bbox"), "readable": True, "noise": False})


def m_noise_flip(cards):
    for c in cards:
        for t in c.get("text_lines", []):
            t["noise"] = not t.get("noise", False)


def m_bbox_null(cards):
    for c in cards:
        for lb in c.get("labels", []):
            lb["bbox"] = None
            for f in lb.get("fields", []):
                f["bbox"] = None
        for t in c.get("text_lines", []):
            t["bbox"] = None
        for s in c.get("shapes", []):
            s["bbox"] = None
        mx = c.get("matrix")
        if mx:
            for cell in mx.get("cells", []):
                cell["bbox"] = None


def m_split_labels(cards):
    for c in cards:
        new_labels = []
        for lb in c.get("labels", []):
            fs = lb.get("fields", [])
            if len(fs) > 1:
                for f in fs:
                    new_labels.append({**lb, "bbox": None, "boundary_uncertain": False,
                                       "fields": [f]})
            else:
                new_labels.append(lb)
        c["labels"] = new_labels


def m_tri_null(cards):
    for c in cards:
        for lb in c.get("labels", []):
            lb["connected"] = None
            lb["voided_uncertain"] = False
        v = c.get("view")
        if isinstance(v, dict):
            v["is_standard_front_view"] = None if v.get("is_standard_front_view") is not True else True
            if isinstance(v.get("boundaries"), dict):
                v["boundaries"] = {k: None for k in v["boundaries"]}


MUTATIONS = {"fields_only": m_fields_only, "mask_text": m_mask_text,
             "noise_flip": m_noise_flip, "bbox_null": m_bbox_null,
             "split_labels": m_split_labels, "tri_null": m_tri_null,
             "combo": lambda cs: (m_fields_only(cs), m_bbox_null(cs), m_tri_null(cs))}


# ------------------------------------------------------------------ 主流程 ----

def load_units():
    perceive.set_policy({"model": None})  # gold 后端
    tasks = {t["audit_unit_id"]: t for t in rows(PKG / "inputs/audit_inputs.jsonl")}
    golds = [g for g in rows(PKG / "references/audit_gold.jsonl")]
    units = []
    for g in golds:
        t = tasks.get(g["audit_unit_id"])
        spec = get_spec(t["rule_id"], t["rule_version"])
        if spec is None:
            continue
        traces = []
        cards = perceive.fact_cards(t, str(PKG / "inputs"), spec, traces)
        base = evaluate(t, spec, copy.deepcopy(cards))
        units.append({"task": t, "spec": spec, "cards": cards,
                      "gold": g, "base_label": base["label"],
                      "base_code": base["reason_code"]})
    return units


def run_audit(subset=None):
    units = load_units()
    if subset:
        units = units[:subset]
    flips = []
    for u in units:
        for fam in FAMILIES:
            mutated = copy.deepcopy(u["cards"])
            MUTATIONS[fam](mutated)
            try:
                r = evaluate(u["task"], u["spec"], mutated)
            except Exception as e:
                flips.append({"rule": u["gold"]["rule_id"], "case": u["gold"].get("case_name"),
                              "family": fam, "want": u["base_label"], "got": "CRASH",
                              "detail": f"{type(e).__name__}: {str(e)[:120]}"})
                continue
            if r["label"] != u["base_label"]:
                flips.append({"rule": u["gold"]["rule_id"], "case": u["gold"].get("case_name"),
                              "family": fam, "want": u["base_label"], "got": r["label"],
                              "want_code": u["base_code"], "got_code": r["reason_code"],
                              "detail": (r.get("reason") or "")[:140]})
    return units, flips


def main():
    subset = None
    if "--subset" in sys.argv:
        subset = int(sys.argv[sys.argv.index("--subset") + 1])
    units, flips = run_audit(subset)
    n_runs = len(units) * len(FAMILIES)
    print(f"审计 {len(units)} 单元 × {len(FAMILIES)} 变异族 = {n_runs} 次引擎裁决")
    by_rule = {}
    for f in flips:
        by_rule.setdefault(f["rule"], []).append(f)
    for rule, items in sorted(by_rule.items()):
        print(f"\n[{rule}] {len(items)} 处翻转")
        for f in items[:6]:
            print(f"  {f['family']}: {f['want']}→{f['got']}  case={f['case']}  {f.get('detail','')}")
    if not flips:
        print("\n全部变异下结论稳定——引擎对合法感知器结构差异稳健。")

    report = {"units": len(units), "mutation_runs": n_runs, "flip_count": len(flips),
              "flips": flips}
    out = ROOT / "tools" / "mutation_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 感知卡变异审计报告", "",
          f"- 单元：{len(units)}　变异族：{len(FAMILIES)}　总裁决：{n_runs}",
          f"- 结论翻转：**{len(flips)}**", ""]
    for rule, items in sorted(by_rule.items()):
        md.append(f"## {rule}（{len(items)}）")
        for f in items:
            md.append(f"- `{f['family']}` {f['want']}→{f['got']}（{f.get('want_code','')}→"
                      f"{f.get('got_code','')}）case={f['case']} — {f.get('detail','')}")
        md.append("")
    if not flips:
        md.append("全部变异下结论稳定。")
    (ROOT / "tools" / "mutation_report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\n报告已写 tools/mutation_report.md / .json")


if __name__ == "__main__":
    main()
