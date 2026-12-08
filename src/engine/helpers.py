"""进阶规则共享辅助：卡片字段检索、三态分诊、统一结果构造。

所有 F01—F10 族检查函数签名一致：fn(task, spec, cards) -> result dict。
三态铁律：缺失(完整清晰范围内确认)≠不可读(unreadable→ambiguous)≠未提交≠下载失败(error)。
"""
from engine.capabilities import caps
from engine.evaluator import EngineError

PKG_ROLES = ("package_photos", "tag_photos")
CERT_ROLES = ("certificate_pages",)
PRODUCT_ROLES = ("product_photos", "product_images", "product_body")


def md(task):
    return task.get("metadata", {}) or {}


def scenario(task):
    return md(task).get("scenario", {}) or {}


def check_download_failed(cards):
    for c in cards:
        if c.get("status") == "download_failed":
            raise EngineError("download_failed", f"材料 {c['material_id']} 下载失败")


def cards_of(cards, roles):
    return [c for c in cards if c.get("role") in roles and c.get("status") == "ok"]


def labels_of(cards, roles=PKG_ROLES, include_voided=False):
    """[(label, card)]；默认排除作废标签。"""
    out = []
    for c in cards_of(cards, roles):
        for lb in c.get("labels", []):
            if include_voided or not lb.get("voided"):
                out.append((lb, c))
    return out


def fields_named(labels, name):
    """[(field, card)]：字段名 NFKC 相等。"""
    return [(f, c) for lb, c in labels for f in lb.get("fields", [])
            if caps.text_equal(f.get("name", ""), name)]


def find_field(cards, name, roles=PKG_ROLES):
    """跨卡检索单个字段。返回 (status, value, field, card)：
    status ∈ ok / unreadable / found_missing / no_material。"""
    labels = labels_of(cards, roles)
    fs = fields_named(labels, name)
    if not fs:
        if not cards_of(cards, roles):
            return "no_material", None, None, None
        return "found_missing", None, None, None
    r = [(f, c) for f, c in fs if f.get("readable")]
    if r:
        f, c = r[0]
        return "ok", caps.nfkc_strip(f.get("value")), f, c
    f, c = fs[0]
    return "unreadable", None, f, c


def readable_lines(cards, roles=None):
    """可检索文本全语料：text_lines（含噪声行）+ labels.fields 的可读行。

    关键句检索必须对感知器的分类自由度稳健：装饰行被误标 noise、或陈述句
    被结构化进 fields，都不能让真实存在的关键句"消失"。装饰行（运输记录/
    档案号等随机数字）不含规则关键句，纳入语料无假阳性风险。
    """
    out = []
    for c in cards:
        if c.get("status") != "ok":
            continue
        if roles and c.get("role") not in roles:
            continue
        for t in c.get("text_lines", []):
            if t.get("readable"):
                out.append((caps.nfkc_strip(t.get("text", "")), c, t))
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                if f.get("readable") and f.get("line"):
                    out.append((caps.nfkc_strip(f["line"]), c, f))
    return out


def has_sentence(cards, sentence, roles=None):
    """关键句存在性（双方 NFKC+strip 后子串比较；英文大小写即原文精确语义）。
    返回 (found, match_card, line_obj)。"""
    target = caps.nfkc_strip(sentence)
    for text, c, t in readable_lines(cards, roles):
        if target in text:
            return True, c, t
    return False, None, None


def line_ev(card, fact_text, bbox=None, quote=None):
    e = {"material_id": card["material_id"], "page_index": card.get("page_index", 1),
         "fact": fact_text}
    if bbox:
        e["bbox"] = list(bbox)
    if quote:
        e["rule_quote"] = quote
    return e


def field_ev(field, card, quote=None):
    fact = field.get("line") or f"{field.get('name')}:{field.get('value')}"
    if not caps.nfkc_strip(fact):
        fact = f"{field.get('name')}：(不可读)"
    e = {"material_id": card["material_id"], "page_index": card.get("page_index", 1),
         "fact": fact}
    if field.get("bbox"):
        e["bbox"] = list(field["bbox"])
    if quote:
        e["rule_quote"] = quote
    return e


def whole_card_ev(cards, note="材料整体引用（整页引用并说明定位限制）"):
    for c in cards:
        if c.get("status") == "ok":
            return [{"material_id": c["material_id"], "page_index": c.get("page_index", 1),
                     "fact": note}]
    return []


def result(label, code, reason, evidence, applicability="applicable"):
    return {"label": label, "applicability": applicability, "reason_code": code,
            "reason": reason, "evidence": (evidence or [])[:8]}


def not_applicable(reason="规则适用条件不成立，不施加约束。"):
    return result("pass", "rule_not_applicable", reason, [])


def parse_number_unit(value):
    """'0.75 kg'/'750 g'/'100mL' → (number, unit小写)；解析失败 None。"""
    import re
    m = re.search(r"([\d]+(?:\.\d+)?)\s*(kg|g|mm|cm|m|mL|L|ml)\b", caps.nfkc_strip(value), re.IGNORECASE)
    if not m:
        return None
    unit = m.group(2).lower()
    if unit == "ml":
        unit = "mL"
    elif unit == "l":
        unit = "L"
    return float(m.group(1)), unit
