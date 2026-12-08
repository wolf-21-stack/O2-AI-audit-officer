"""B001 双版本结构化 spec（3.0 / 3.1）。

spec = 数据：适用性表达式、检查步骤引用的共享能力、版本参数（阈值）、证据要求、
原文引用、SOP 结构化表达。引擎（engine/families/b001.py）执行的就是这份 spec 的
engine+params；SOP 由 build 时从本 spec 生成（B-SOP：三者一致同源）。
"""
from specs import register

SOURCE_QUOTES = [
    {"section": "前言", "quote": "在练习市场 Q，申报类别为“桌面灯”且供电方式为“可充电”的单件商品，"
                                 "应按以下要求提交包装实拍图和一份关联证明文件。"
                                 "适用性无法确定时，判为 ambiguous 并列出缺失条件，不得依据图片猜测。"},
    {"section": "§1", "quote": "包装上应清晰展示一个“型号”字段和一个“材料编号”字段。"
                               "型号经总则规定的型号归一化后，应与商品申报型号一致。"
                               "材料编号应采用 QLAB- 后接 6 位十进制数字的形式，前缀必须大写；"
                               "不得缺位、多位或使用相似字母代替数字。"},
    {"section": "§2", "quote": "上述两个字段应出现在同一张标签上。包装最长边不小于 {thr} 毫米时，"
                               "标签应印制或粘贴在外包装上。包装最长边小于 {thr} 毫米时，"
                               "可使用固定在包装上的附签；实拍图必须同时显示附签与该包装的连接关系。"
                               "不能仅凭单独附签照片确认符合。包装尺寸只读取申报值，不从照片测量。"},
    {"section": "§3", "quote": "证明文件应具有“材料编号”“覆盖型号”“有效起始日”“有效截止日”四个字段。"
                               "材料编号应与包装或符合第 2 项要求的附签上的编号一致。"
                               "覆盖型号可以列出多个完整型号，必须包含申报型号；"
                               "不接受通配符、系列简称或外观相似替代。"},
    {"section": "§4", "quote": "有效起始日不得晚于有效截止日，审核基准日期应位于该有效期间内，包含起止日。"
                               "缺失日期、非法日期或已经明确超出有效期间，均属于不符合要求；"
                               "已提交文件中的日期因图像质量无法读清时，按证据不足处理。"},
    {"section": "§5", "quote": "同一包装的多份未作废标签存在不同的“材料编号”值，"
                               "或两份未标注作废的同号证明文件有效期不同，视为材料冲突，判为 ambiguous。"
                               "清楚标注“作废”的旧标签或旧文件不作为有效证据。"},
    {"section": "§6", "quote": "确认规则适用后，先检查第 5 项定义的冲突；这些冲突优先判为 ambiguous，"
                               "不从冲突材料中任意选择一份。不存在此类冲突时，全部适用要求满足则判为 pass；"
                               "完整、清晰的规定检查范围内确认字段缺失、位置不符合、型号或编号不一致、"
                               "有效期不满足要求时判为 reject。适用性未知、必要信息读不清或"
                               "包装与附签连接关系不确定时，按总则处理。"},
]


def _spec(version, thr, change_note=None):
    quotes = [dict(q, quote=q["quote"].replace("{thr}", str(thr))) for q in SOURCE_QUOTES]
    s = {
        "title": "可充电桌面灯包装型号与关联证明文件核验",
        "engine": "b001",
        "params": {"carrier_threshold_mm": thr},
        "applicability": {"mode": "conditions", "conditions": [
            {"field": "market", "value": "Q"},
            {"field": "category", "value": "桌面灯"},
            {"field": "power_mode", "value": "可充电"},
        ]},
        "required_metadata": ["market", "category", "power_mode", "declared_model",
                              "package_longest_edge_mm"],
        "facts_to_check": [
            {"source": "package_photos|tag_photos", "fields": ["型号", "材料编号"],
             "extras": ["label_boundary", "carrier", "tag_connection", "voided_mark"]},
            {"source": "certificate_pages", "fields": ["材料编号", "覆盖型号", "有效起始日", "有效截止日"],
             "extras": ["voided_mark"]},
        ],
        "evidence_requirements": {
            "visual_evidence": "completed 且适用需至少一条真实材料引用；无法细定位时整页引用并说明",
            "fact_nonempty": True,
            "bbox_normalized_ordered": True,
        },
        "normalization": ["总则NFKC+strip", "型号归一化(忽略大小写/半角空格/连字符，O≠0、I≠1)",
                          "编号仅NFKC+strip", "日期YYYY-MM-DD真实公历，闭区间含起止日"],
        "decision_order": ["适用性", "§5材料冲突(ambiguous)", "已证实不满足(reject)",
                           "影响结论的未知(ambiguous)", "全部满足(pass)"],
        "label_conditions": {
            "pass": ["全部适用要求满足", "明确不适用(rule_not_applicable)"],
            "reject": ["完整清晰范围内字段缺失", "载体位置不符合", "型号或编号不一致",
                       "编号格式不符", "有效期不满足/非法日期"],
            "ambiguous": ["适用性未知", "必要信息不可读", "附签连接关系不确定", "§5材料冲突"],
        },
        "clarifications": [
            {"point": "跨源编号不同", "resolution": "包装与证明文件编号不一致属 §3 违规判 reject，"
                                                    "不属于 §5 同包装冲突"},
            {"point": "不可读 vs 缺失", "resolution": "不可读按证据不足 ambiguous；仅完整清晰范围内确认不存在才判缺失 reject"},
            {"point": "尺寸来源", "resolution": "包装尺寸只读申报值 package_longest_edge_mm，不从照片测量"},
        ],
        "source_quotes": quotes,
        "sop": {},  # 由下方镜像同源数据（三者一致：SOP=spec=执行）
        "build_policy": {
            "atomic_capabilities": [
                "cap.text@1.0.0(NFKC/型号/编号归一化)", "cap.number@1.0.0(QLAB格式)",
                "cap.date@1.0.0(公历合法性/闭区间)", "cap.evidence@1.0.0(统一证据对象)",
                "engine.b001(复合规则族执行器)",
            ],
            "reuse_decisions": "归一化/日期/证据对象复用 cap.*，不按规则ID硬编码",
            "data_requirements": "任务元数据+材料图；材料图仅用于感知，不用于适用性",
            "model_and_tool_config": "感知后端由 build 产物 policy.model 决定；裁决不使用模型",
            "evaluation_plugins": ["quality.conclusion", "quality.evidence"],
            "quality_gates": {"dev_b001_units": "20/20 联合正确", "protocol_violation": "0"},
            "resource_budget": "无硬预算；latency 单调时钟；cost_units 自报可 null",
            "promotion_conditions": "迭代 gate 全满足才激活 candidate",
            "rollback_conditions": "gate 未过或人工回滚→恢复活动指针至原产物 hash",
        },
        "deps": ["engine/policy", "cap.text@1.0.0", "cap.number@1.0.0",
                 "cap.date@1.0.0", "cap.evidence@1.0.0", "engine.b001"],
    }
    if change_note:
        s["change_note"] = change_note
        s["impact_analysis"] = {"changed": ["carrier_threshold_mm"],
                                "unchanged": [q["section"] for q in quotes if q["section"] != "§2"]}
    # SOP 镜像同源数据：B-SOP 验收的"原文引用/结构化表达/运行依赖一致"由同一对象保证
    s["sop"] = {
        "applicability": s["applicability"],
        "facts_to_check": s["facts_to_check"],
        "evidence_requirements": s["evidence_requirements"],
        "normalization": s["normalization"],
        "decision_order": s["decision_order"],
        "label_conditions": s["label_conditions"],
        "clarifications": s["clarifications"],
    }
    return s


register("B001", "3.0")(_spec("3.0", 100))
register("B001", "3.1")(_spec("3.1", 80,
    change_note="第 2 项小包装分界由 100 毫米改为 80 毫米，其余不变；两个版本首次同时提供，"
                "用于版本影响分析与回归演示。"))
