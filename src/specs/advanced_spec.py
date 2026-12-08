"""R001—R060 表驱动 spec 注册。

每条：engine（族模块）+ check（检查函数）+ params + applicability。
规则原文由 build 时从 rules.jsonl 注入（rule_text/source_sha256）；
SOP 镜像同源字段（applicability/facts_to_check/decision_order/label_conditions/clarifications）。
"""
from specs import register

# (rule_id, engine, check, params, applicability)
TABLE = [
    ("R001", "f_visual", "r001", {}, {"mode": "conditions",
     "conditions": [{"field": "scenario.has_outer_package", "value": "true"}]}),
    ("R002", "f_visual", "r002", {}, {"mode": "all"}),
    ("R003", "f_visual", "r003", {}, {"mode": "all"}),
    ("R004", "f_visual", "r004", {}, {"mode": "all"}),
    ("R005", "f_visual", "r005", {}, {"mode": "all"}),
    ("R006", "f_visual", "r006", {}, {"mode": "all"}),
    ("R007", "f_identity", "r007", {}, {"mode": "all"}),
    ("R008", "f_identity", "r008", {}, {"mode": "all"}),
    ("R009", "f_identity", "r009", {}, {"mode": "all"}),
    ("R010", "f_identity", "r010", {}, {"mode": "all"}),
    ("R011", "f_identity", "r011", {}, {"mode": "all"}),
    ("R012", "f_identity", "r012", {}, {"mode": "all"}),
    ("R013", "f_format", "r013", {}, {"mode": "all"}),
    ("R014", "f_format", "r014", {}, {"mode": "all"}),
    ("R015", "f_format", "r015", {}, {"mode": "all"}),
    ("R016", "f_format", "r016", {}, {"mode": "all"}),
    ("R017", "f_format", "r017", {}, {"mode": "all"}),
    ("R018", "f_format", "r018", {}, {"mode": "conditions",
     "conditions": [{"field": "language_mode", "value": "双语"}]}),
    ("R019", "f_visual", "r019", {}, {"mode": "all"}),
    ("R020", "f_visual", "r020", {}, {"mode": "all"}),
    ("R021", "f_visual", "r021", {}, {"mode": "all"}),
    ("R022", "f_visual", "r022", {"threshold_mm": 80}, {"mode": "all"}),
    ("R023", "f_visual", "r023", {}, {"mode": "all"}),
    ("R024", "f_visual", "r024", {}, {"mode": "all"}),
    ("R025", "f_visual", "r025", {}, {"mode": "all"}),
    ("R026", "f_visual", "r026", {}, {"mode": "all"}),
    ("R027", "f_visual", "r027", {}, {"mode": "all"}),
    ("R028", "f_visual", "r028", {}, {"mode": "all"}),
    ("R029", "f_visual", "r029", {}, {"mode": "all"}),
    ("R030", "f_visual", "r030", {}, {"mode": "all"}),
    ("R031", "f_content", "r031", {}, {"mode": "all"}),
    ("R032", "f_content", "r032", {}, {"mode": "all"}),
    ("R033", "f_content", "r033", {}, {"mode": "all"}),
    ("R034", "f_content", "r034", {}, {"mode": "all"}),
    ("R035", "f_content", "r035", {}, {"mode": "all"}),
    ("R036", "f_content", "r036", {}, {"mode": "all"}),
    ("R037", "f_numeric", "r037", {}, {"mode": "all"}),
    ("R038", "f_numeric", "r038", {}, {"mode": "all"}),
    ("R039", "f_numeric", "r039", {}, {"mode": "all"}),
    ("R040", "f_numeric", "r040", {}, {"mode": "all"}),
    ("R041", "f_numeric", "r041", {}, {"mode": "all"}),
    ("R042", "f_numeric", "r042", {}, {"mode": "all"}),
    ("R043", "f_doc", "r043", {}, {"mode": "all"}),
    ("R044", "f_doc", "r044", {}, {"mode": "all"}),
    ("R045", "f_doc", "r045", {}, {"mode": "all"}),
    ("R046", "f_doc", "r046", {}, {"mode": "all"}),
    ("R047", "f_doc", "r047", {}, {"mode": "all"}),
    ("R048", "f_doc", "r048", {}, {"mode": "all"}),
    ("R049", "f_cross", "r049", {}, {"mode": "all"}),
    ("R050", "f_cross", "r050", {}, {"mode": "all"}),
    ("R051", "f_cross", "r051", {}, {"mode": "all"}),
    ("R052", "f_cross", "r052", {}, {"mode": "all"}),
    ("R053", "f_cross", "r053", {}, {"mode": "all"}),
    ("R054", "f_cross", "r054", {}, {"mode": "all"}),
    ("R055", "f_edge", "r055", {}, {"mode": "all"}),
    ("R056", "f_edge", "r056", {}, {"mode": "all"}),
    ("R057", "f_edge", "r057", {}, {"mode": "all"}),
    ("R058", "f_edge", "r058", {}, {"mode": "all"}),
    ("R059", "f_edge", "r059", {}, {"mode": "all"}),
    ("R060", "f_edge", "r060", {}, {"mode": "all"}),
]

DECISION_ORDER = ["适用性", "已证实不满足(reject)", "影响结论的未知(ambiguous)", "全部满足(pass)"]
NORMALIZATION = ["总则NFKC+strip", "型号归一化(忽略大小写/半角空格/连字符，O≠0、I≠1)",
                 "仅原文明示单位换算(g/kg=1000,cm/mm=10,L/mL=1000)，数值精确比较无容差",
                 "日期YYYY-MM-DD真实公历，闭区间含起止日"]


def _spec(rule_id, engine, check, params, applicability):
    return {
        "engine": engine,
        "check": check,
        "params": params,
        "applicability": applicability,
        "facts_to_check": [
            {"source": "package_photos|tag_photos", "fields": "*", "extras":
             ["label_boundary", "carrier", "tag_connection", "voided_mark", "shapes", "view"]},
            {"source": "certificate_pages", "fields": "*", "extras": ["voided_mark", "matrix"]},
        ],
        "normalization": NORMALIZATION,
        "decision_order": DECISION_ORDER,
        "label_conditions": {
            "pass": ["全部适用要求满足", "明确不适用(rule_not_applicable)"],
            "reject": ["完整清晰范围内字段缺失或不一致", "格式/结构/数值/日期不符", "位置或载体不符合"],
            "ambiguous": ["适用条件未知", "必要信息不可读", "无法确认的结构或关系", "规则明示的冲突条款"],
        },
        "clarifications": [
            {"point": "缺失与不可读", "resolution": "仅完整清晰规定检查范围确认不存在才判缺失(reject)；不可读按证据不足(ambiguous)"},
            {"point": "未提交与下载失败", "resolution": "未提交按规则明示处理；下载失败为 error 不是 ambiguous"},
        ],
        "deps": ["engine/policy", "cap.text@1.0.0", "cap.date@1.0.0", "cap.evidence@1.0.0",
                 f"engine.{engine}"],
    }


for rule_id, engine, check, params, applicability in TABLE:
    s = _spec(rule_id, engine, check, params, applicability)
    s["sop"] = {
        "applicability": applicability,
        "facts_to_check": s["facts_to_check"],
        "normalization": s["normalization"],
        "decision_order": s["decision_order"],
        "label_conditions": s["label_conditions"],
        "clarifications": s["clarifications"],
    }
    register(rule_id, "3.0")(s)
