"""适用性通用求值器：合取、已知假短路、缺失→unknown（总则 §1）。"""
from engine.capabilities.caps import text_equal


def eval_applicability(task, spec):
    """返回 (applicability, missing_fields)。条件模型由 spec 声明，不硬编码规则 ID。"""
    cond = spec.get("applicability", {"mode": "all"})
    if cond.get("mode", "conditions") == "all":
        return "applicable", []
    md = task.get("metadata", {}) or {}
    missing = []
    for c in cond.get("conditions", []):
        v = md.get(c["field"])
        if v is None:
            missing.append(c["field"])
            continue
        if not text_equal(v, c["value"]):
            return "not_applicable", []  # 已知假短路：不因其他条件未知而改变
    if missing:
        return "unknown", missing
    return "applicable", []
