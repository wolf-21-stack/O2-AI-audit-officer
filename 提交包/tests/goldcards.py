"""gold → 事实卡构造器（测试基座）。

从官方开发集 gold 的 visible_facts 构造符合 docs/fact_card.md v1 的卡。
用于：引擎逻辑测试（不依赖模型）+ 感知对齐评测的期望值。

规则：
- 字段行 "字段名：值" → fields；readable=false → value=null
- 载体：B001 附签案例（case_name 含"附签"）→ tag+connected=True；其余包装图 → outer_package
- 证明文件 → carrier=document
- R050 矩阵/形状元素：由感知子任务扩展（矩阵教学索引.json 提供格子状态）
"""
import json
from pathlib import Path

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
DEV = PKG / "03_公开开发集"


def load_rows(p):
    return [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]


def _field_from_text(text, bbox, readable):
    if "：" in text:
        name, _, value = text.partition("：")
    elif ":" in text:
        name, _, value = text.partition(":")
    else:
        name, value = text, ""
    return {"name": name, "value": value if readable else None,
            "line": text, "bbox": bbox, "readable": bool(readable)}


def build_cards(task, gold_row):
    ctx = (task.get("metadata") or {}).get("material_context", {})
    mats = {m["material_id"]: m for m in task["materials"]}
    cards = []
    for ev in gold_row.get("evidence", []):
        mid = ev["material_id"]
        m = mats.get(mid)
        if m is None:
            continue
        cinfo = ctx.get(mid, {})
        facts = ev.get("visible_facts", [])
        fields = [_field_from_text(f["text"], f.get("bbox"), f.get("readable", True)) for f in facts]
        role = m["role"]
        if role == "certificate_pages":
            carrier = "document"
            connected = None
        elif "附签" in gold_row.get("case_name", ""):
            carrier = "tag"
            connected = True
        else:
            carrier = "outer_package"
            connected = None
        card = {
            "material_id": mid, "page_index": m.get("page_index", 1), "role": role,
            "source_type": cinfo.get("source_type"), "status": "ok",
            "labels": [{"bbox": None, "carrier": carrier, "connected": connected,
                        "voided": False, "fields": fields}],
            "text_lines": [{"text": f["text"], "bbox": f.get("bbox"),
                            "readable": bool(f.get("readable", True)), "noise": False}
                           for f in facts],
            "shapes": [], "matrix": None,
            "view": {"is_standard_front_view": cinfo.get("is_standard_front_view"),
                     "face_id": cinfo.get("face_id"), "faces_shown": None,
                     "boundaries": None},
        }
        cards.append(card)
    return cards


def b001_units():
    """(task, gold) 对，全部 B001 开发单元。"""
    tasks = {t["audit_unit_id"]: t for t in load_rows(DEV / "inputs/audit_inputs.jsonl")}
    for g in load_rows(DEV / "references/audit_gold.jsonl"):
        if g["rule_id"] == "B001":
            yield tasks[g["audit_unit_id"]], g


def all_units():
    tasks = {t["audit_unit_id"]: t for t in load_rows(DEV / "inputs/audit_inputs.jsonl")}
    for g in load_rows(DEV / "references/audit_gold.jsonl"):
        yield tasks[g["audit_unit_id"]], g


if __name__ == "__main__":
    n = sum(1 for _ in all_units())
    print(f"{n} units available")
