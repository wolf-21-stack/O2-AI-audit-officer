"""共享能力库（带版本，A-REUSE-01）。

每个能力独立版本号，build 依赖图引用 cap.*，能力变更 → 受影响规则重编。
"""


# ---- cap.text v1 —— 文本归一化（总则 §3） ----
CAP_TEXT_VERSION = "1.0.0"


def nfkc_strip(s):
    import unicodedata
    return unicodedata.normalize("NFKC", str(s)).strip()


def text_equal(a, b):
    return nfkc_strip(a) == nfkc_strip(b)


def model_normalize(s):
    """型号归一化：NFKC+strip 后忽略拉丁大小写、半角空格、半角连字符；O/0、I/1 不等价。"""
    s = nfkc_strip(s)
    return "".join(c for c in s if c not in " -").upper()


def model_equal(a, b):
    return model_normalize(a) == model_normalize(b)


def code_equal(a, b):
    """编号比较：仅 NFKC+strip，内部字符必须一致。"""
    return nfkc_strip(a) == nfkc_strip(b)


# ---- cap.number v1 —— 编号/数值格式 ----
CAP_NUMBER_VERSION = "1.0.0"


def qlab_format_ok(value):
    """材料编号：QLAB- 后恰好 6 位十进制数字，前缀大写。"""
    import re
    return bool(re.fullmatch(r"QLAB-\d{6}", nfkc_strip(value)))


# ---- cap.date v1 —— 日期合法性与闭区间 ----
CAP_DATE_VERSION = "1.0.0"


def parse_date(s):
    """YYYY-MM-DD → date；非法公历日期返回 None。"""
    import datetime
    import re
    s = nfkc_strip(s)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def in_closed_interval(day, start, end):
    """有效期含起止日。day/start/end 为 date；None 视为不可判。"""
    if day is None or start is None or end is None:
        return None
    return start <= day <= end


# ---- cap.evidence v1 —— 统一证据对象 ----
CAP_EVIDENCE_VERSION = "1.0.0"


def ev(material_id, page_index, fact, bbox=None, rule_quote=None):
    e = {"material_id": material_id, "page_index": page_index, "fact": fact}
    if bbox is not None:
        e["bbox"] = list(bbox)
    if rule_quote is not None:
        e["rule_quote"] = rule_quote
    return e


# ---- cap.unit v1 —— 单位算子（独立于规则 ID） ----
CAP_UNIT_VERSION = "1.0.0"

UNIT_FACTORS = {"g": 1.0, "kg": 1000.0, "mm": 1.0, "cm": 10.0, "mL": 1.0, "L": 1000.0}


def to_base(value, unit):
    return float(value) * UNIT_FACTORS[unit]
