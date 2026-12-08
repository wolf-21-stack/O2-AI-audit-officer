"""标注目标填充：目标指令 + 事实卡 → 8 字段标注记录（annotation.schema 1.3.1）。

- label = 指定规则在该单元全部材料下的完整审核结论（复用引擎 evaluate，与 infer 同源同判）。
- status：value=可读且合法；unreadable=不可读（value 必须 null）；invalid_value=可读但
  违反明确格式——仅当引擎拒判证据引用了本字段行时才判（他字段违规不沾染本目标）。
- 矩阵单元目标：value 用目标要求的有记录/无记录文字，格不可读 → null+unreadable。
- bbox 为字段行/对象或其遮挡区域 normalized_xyxy；页码与标识由目标原样回传。
"""

_FIELD_VOCAB = ("主型号", "兼容型号", "型号", "材料编号", "产品编号", "生产日期",
                "有效期至", "有效期", "批次号", "规格")


class AnnotateError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def _nfkc(s):
    import unicodedata
    return unicodedata.normalize("NFKC", str(s)).strip()


def _pick_field_name(target_text, cards):
    """目标句中的字段名：卡内实际字段名优先（封闭世界），再退通用词表（长者优先）。"""
    cands = set()
    for c in cards:
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                n = _nfkc(f.get("name", ""))
                if n and n in target_text:
                    cands.add(n)
    if not cands:
        for n in _FIELD_VOCAB:
            if n in target_text:
                cands.add(n)
    return max(cands, key=len) if cands else None


def _locate_field(cards, material_id, name):
    """指定材料卡内按字段名 NFKC 相等定位；返回 (field, label_bbox)。"""
    from engine.capabilities import caps
    for c in cards:
        if c.get("material_id") != material_id or c.get("status") != "ok":
            continue
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                if caps.text_equal(f.get("name", ""), name):
                    return f, lb.get("bbox")
    return None, None


def _invalid_by_evidence(result, field):
    """引擎拒判证据中存在与本字段行同文的引用 → 本字段违规成立。"""
    from engine.capabilities import caps
    fact = field.get("line") or f"{field.get('name')}：{field.get('value')}"
    target = _nfkc(fact)
    if not target:
        return False
    for e in result.get("evidence", []):
        if _nfkc(e.get("fact", "")) == target:
            return True
    return False


def _matrix_request(target_text):
    """矩阵单元目标：返回 (行标签, 列标签, 有记录词, 无记录词) 或 None。"""
    import re
    row = re.search(r"第\s*([A-Za-z0-9.\-]+)\s*行", target_text) or \
        re.search(r"(?:行|row)\s*[:：]\s*([A-Za-z0-9.\-]+)", target_text, re.IGNORECASE)
    col = re.search(r"([A-Za-z0-9.\-]+)\s*(?:列|栏)", target_text) or \
        re.search(r"(?:列|栏|col(?:umn)?)\s*[:：]\s*([A-Za-z0-9.\-]+)", target_text, re.IGNORECASE)
    if not row or not col:
        # 明确是矩阵格目标却解析不出行列 → 报错；否则视为字段行目标
        if "矩阵" in target_text or "单元" in target_text or "该格" in target_text:
            raise AnnotateError("matrix_target_unparsable", target_text[:80])
        return None
    quoted = re.findall(r"[“\"']([^”\"']+)[”\"']", target_text)
    yes_w = next((q for q in quoted if "无" not in q), None)
    no_w = next((q for q in quoted if "无" in q or "空" in q), None)
    return row.group(1), col.group(1), yes_w or "有记录", no_w or "无记录"


def annotate_target(target, task, spec, cards):
    from engine.evaluator import evaluate

    mid = target["material_id"]
    ttext = target.get("target", "") or ""
    with_field_name = "包含字段名" in ttext or "含字段名" in ttext

    # label：整单元审核结论（与 infer 完全同源的裁决路径）
    result = evaluate(task, spec, cards)
    label = result["label"]

    record = {"annotation_id": target["annotation_id"],
              "audit_unit_id": target["audit_unit_id"],
              "material_id": mid,
              "page_index": int(target.get("page_index", 1))}

    mx = _matrix_request(ttext)
    if mx is not None:
        row, col, yes_w, no_w = mx
        card = next((c for c in cards if c.get("material_id") == mid), None)
        m = (card or {}).get("matrix")
        if not m:
            raise AnnotateError("matrix_absent", f"材料 {mid} 无矩阵")
        try:
            ri, ci = m["rows"].index(row), m["cols"].index(col)
        except ValueError:
            raise AnnotateError("matrix_cell_not_found", f"{row}×{col}")
        cell = next((c for c in m["cells"] if c["r"] == ri and c["c"] == ci), None)
        st = (cell or {}).get("state")
        if st == "unreadable":
            record.update(value=None, status="unreadable", label=label, bbox=cell["bbox"])
        else:
            record.update(value=(yes_w if st == "present" else no_w), status="value",
                          label=label, bbox=cell["bbox"])
        return record

    name = _pick_field_name(ttext, cards)
    if not name:
        raise AnnotateError("field_target_unparsable", ttext[:80])
    field, label_bbox = _locate_field(cards, mid, name)
    if field is None:
        # 封闭范围内确认不存在：诚实不可读（不伪造值），框到标签区域
        raise AnnotateError("field_absent", f"材料 {mid} 卡内无字段[{name}]")
    bbox = field.get("bbox") or label_bbox
    if not field.get("readable"):
        record.update(value=None, status="unreadable", label=label,
                      bbox=bbox or [0.0, 0.0, 1.0, 1.0])
        return record
    # invalid_value 仅当单元拒判且证据引用本字段行；他字段违规或单元通过时不沾染
    if result.get("label") == "reject" and _invalid_by_evidence(result, field):
        status = "invalid_value"
    else:
        status = "value"
    value = _nfkc(field.get("line")) if with_field_name else _nfkc(field.get("value"))
    record.update(value=value, status=status, label=label, bbox=bbox)
    return record
