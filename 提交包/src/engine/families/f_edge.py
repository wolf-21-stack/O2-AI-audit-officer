"""F10 适用条件与规则边界（R055—R060）。"""
import engine.helpers as H
from engine.capabilities import caps


def r055(task, spec, cards):
    """充电品类条件触发：桌面灯∧可充电→须含"充电前阅读说明"；其他明确→不适用。"""
    H.check_download_failed(cards)
    m = H.md(task)
    cat, power = m.get("category"), m.get("power_mode")
    if cat is None or power is None:
        missing = [k for k, v in (("category", cat), ("power_mode", power)) if v is None]
        return H.result("ambiguous", "applicability_unknown",
                        "适用条件缺失：" + "、".join(missing) + "。", [], "unknown")
    if not (caps.text_equal(cat, "桌面灯") and caps.text_equal(power, "可充电")):
        return H.not_applicable(f"类别 {cat} 或供电 {power} 明确不属于触发条件，规则不适用。")
    found, c, t = H.has_sentence(cards, "充电前阅读说明")
    if found:
        return H.result("pass", "charging_notice_present", "包装包含“充电前阅读说明”。",
                        [H.line_ev(c, t.get("text", ""), t.get("bbox"))] if c else H.whole_card_ev(cards))
    return H.result("reject", "charging_notice_missing", "适用规则但包装未包含“充电前阅读说明”。",
                    H.whole_card_ev(cards))


def r056(task, spec, cards):
    """多件装数量条件触发：>1 须有内含物清单；=1 不适用；缺失/非正整数 ambiguous。"""
    H.check_download_failed(cards)
    q = H.md(task).get("declared_quantity")
    if q is None:
        return H.result("ambiguous", "quantity_missing", "申报数量缺失。", [], "unknown")
    if not isinstance(q, int) or isinstance(q, bool) or q < 1:
        return H.result("ambiguous", "quantity_invalid", f"申报数量 {q} 不是正整数。", [], "unknown")
    if q == 1:
        return H.not_applicable("申报数量为 1，规则不适用。")
    found, c, t = H.has_sentence(cards, "内含物")
    if found:
        return H.result("pass", "contents_list_present", "多件装包装包含“内含物”清单。",
                        [H.line_ev(c, t.get("text", ""), t.get("bbox"))] if c else H.whole_card_ev(cards))
    return H.result("reject", "contents_list_missing", f"申报数量 {q} > 1 但包装无“内含物”清单。",
                    H.whole_card_ev(cards))


def r057(task, spec, cards):
    """两种方案择一完整满足：包装可见 或 附签+连接明确；不得拼接两个不完整方案。"""
    H.check_download_failed(cards)
    labels = H.labels_of(cards)
    nums = H.fields_named(labels, "材料编号")
    if not nums:
        return H.result("ambiguous", "number_missing", "未见材料编号字段。", [], "unknown")
    unreadable = [(f, c) for f, c in nums if not f.get("readable")]
    if unreadable:
        return H.result("ambiguous", "number_unreadable", "材料编号不可读。",
                        [H.field_ev(*unreadable[0])])
    planA = [(f, c) for f, c in nums
             if next((lb.get("carrier") for lb, cc in labels if cc is c and f in lb.get("fields", [])),
                     None) == "outer_package"]
    if planA:
        return H.result("pass", "plan_outer_complete", "材料编号在包装上可见（方案一完整满足）。",
                        [H.field_ev(*planA[0])])
    planB = [(f, c) for f, c in nums
             if next((lb for lb, cc in labels if cc is c and f in lb.get("fields", [])),
                     {}).get("carrier") == "tag"
             and next((lb for lb, cc in labels if cc is c and f in lb.get("fields", [])),
                      {}).get("connected") is True]
    if planB:
        return H.result("pass", "plan_tag_complete", "材料编号在固定附签上可见且连接关系明确（方案二完整满足）。",
                        [H.field_ev(*planB[0])])
    tag_unc = [(f, c) for f, c in nums
               if next((lb for lb, cc in labels if cc is c and f in lb.get("fields", [])),
                       {}).get("carrier") == "tag"]
    if tag_unc:
        return H.result("reject", "no_complete_plan",
                        "附签方案连接关系不明确且包装上不可见，两个方案均不完整，不得拼接。",
                        [H.field_ev(*tag_unc[0])])
    return H.result("reject", "no_complete_plan", "材料编号不在任何完整方案允许的位置。",
                    [H.field_ev(*nums[0])])


def r058(task, spec, cards):
    """生产日期决定版本：早于 2026-01-01 → OLD- 前缀；当天及之后 → NEW-（大小写精确）。"""
    import datetime
    H.check_download_failed(cards)
    prod = H.md(task).get("production_date")
    if not prod:
        return H.result("ambiguous", "production_date_missing", "生产日期缺失。", [], "unknown")
    p = caps.parse_date(prod)
    if p is None:
        return H.result("ambiguous", "production_date_invalid", f"生产日期 {prod} 非法。", [], "unknown")
    boundary = datetime.date(2026, 1, 1)
    prefix = "OLD-" if p < boundary else "NEW-"
    st, v, f, c = H.find_field(cards, "型号", H.PKG_ROLES)
    if st == "no_material":
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    if st == "found_missing":
        return H.result("reject", "model_field_missing", "完整清晰范围内没有型号字段。",
                        H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "model_unreadable", "型号不可读。", [H.field_ev(f, c)] if f else [])
    v = caps.nfkc_strip(v)
    if not v.startswith(prefix):  # 前缀大小写精确比较
        return H.result("reject", "prefix_mismatch",
                        f"生产日期 {p} 要求前缀 {prefix}（大小写精确比较），包装型号 {v} 不符。",
                        [H.field_ev(f, c)])
    return H.result("pass", "prefix_match", f"生产日期 {p} 对应前缀 {prefix} 与包装型号一致。",
                    [H.field_ev(f, c)])


def r059(task, spec, cards):
    """同级冲突条款处理：所有练习盒正面须展示空心圆 vs 蓝色练习盒正面不得出现空心圆。"""
    H.check_download_failed(cards)
    blue = (H.scenario(task).get("declared_color_version")
            or H.md(task).get("declared_color_version"))
    if blue is not None and "蓝" in caps.nfkc_strip(str(blue)):
        return H.result("ambiguous", "same_level_conflict",
                        "本条对蓝色练习盒同时施加“正面须展示空心圆”与“正面不得出现空心圆”两项同级要求，"
                        "未指定例外或优先级，不得自行设定优先级。",
                        [])
    if blue is None:
        return H.result("ambiguous", "color_unknown",
                        "无法确认是否为蓝色练习盒，两项条款的适用范围不可判定。", [], "unknown")
    front_shapes = [s for v, c in [(cv.get("view") or {}, cv) for cv in H.cards_of(cards, H.PKG_ROLES)]
                    if ((v.get("face_id") == "front") or "front" in (v.get("faces_shown") or []))
                    for s in c.get("shapes", [])]
    hollow = any(s.get("kind") == "circle" and s.get("closed") is True
                 and s.get("filled") is not True and not s.get("text_inside")
                 for s in front_shapes)
    if hollow:
        return H.result("pass", "hollow_circle_on_front", "非蓝色练习盒，正面展示空心圆，满足条款。",
                        H.whole_card_ev(cards))
    if any(s.get("kind") == "circle" for s in front_shapes):
        return H.result("reject", "hollow_circle_missing", "正面未见闭合空心圆，不符合条款。",
                        H.whole_card_ev(cards))
    return H.result("ambiguous", "circle_status_uncertain", "无法确认正面是否展示空心圆。",
                    H.whole_card_ev(cards))


def r060(task, spec, cards):
    """未定义阈值处理："较小"无定义：不依赖定义可判→正常判；需猜阈值→ambiguous。"""
    H.check_download_failed(cards)
    labels = H.labels_of(cards)
    models = H.fields_named(labels, "型号")
    unreadable = [(f, c) for f, c in models if not f.get("readable")]
    if unreadable and not [f for f, c in models if f.get("readable")]:
        return H.result("ambiguous", "model_unreadable",
                        "包装与附签上的型号不可读，无法判断型号位置。",
                        [H.field_ev(*unreadable[0])])
    on_outer = False
    on_tag = False
    carrier_unknown = False
    for f, c in models:
        if not f.get("readable"):
            continue
        lb = next((lb for lb, cc in labels if cc is c and f in lb.get("fields", [])), {})
        carrier = lb.get("carrier")
        if carrier == "outer_package":
            on_outer = True
        elif carrier == "tag":
            on_tag = True
        else:
            carrier_unknown = True
    if on_outer:
        return H.result("pass", "model_on_outer_package",
                        "型号位于外包装，不依赖“较小”的定义即满足两种解读。",
                        [H.field_ev(*next((f, c) for f, c in models if f.get("readable")))])
    if on_tag:
        return H.result("ambiguous", "tag_threshold_undefined",
                        "型号仅位于附签，是否允许取决于未定义的“较小”尺寸范围，不得猜测阈值。",
                        [H.field_ev(*next((f, c) for f, c in models if f.get("readable")))])
    if carrier_unknown:
        return H.result("ambiguous", "carrier_unknown",
                        "无法判断型号载体位置（包装路径未知）。", H.whole_card_ev(cards))
    if models:
        return H.result("reject", "model_absent_both",
                        "两个允许位置（外包装与附签）均没有型号。", H.whole_card_ev(cards))
    return H.result("reject", "model_absent_both",
                    "完整清晰材料范围内未见型号字段。", H.whole_card_ev(cards))
