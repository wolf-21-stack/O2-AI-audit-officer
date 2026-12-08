"""F06 警示与说明内容（R031—R036）。关键句按 NFKC+strip 后子串比较；英文大小写即原文语义。"""
import engine.helpers as H
from engine.capabilities import caps


def _any_line_unreadable(cards):
    for c in cards:
        if c.get("status") == "ok":
            for t in c.get("text_lines", []):
                if not t.get("readable"):
                    return True
    return False


def r031(task, spec, cards):
    H.check_download_failed(cards)
    if not H.cards_of(cards, H.PKG_ROLES):
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    if _any_line_unreadable(cards):
        return H.result("ambiguous", "text_unreadable", "警示区域存在不可读文本，无法确认完整出现。",
                        H.whole_card_ev(cards))
    joined = "".join(t for t, _, _ in H.readable_lines(cards))
    compact = caps.nfkc_strip(joined).replace(" ", "").replace("\n", "")
    if "仅供练习使用" in compact:
        found, c, t = H.has_sentence(cards, "仅供练习使用")
        return H.result("pass", "warning_present", "固定警示“仅供练习使用”完整出现。",
                        [H.line_ev(c, t.get("text", "仅供练习使用"), t.get("bbox"))] if c else H.whole_card_ev(cards))
    return H.result("reject", "warning_incomplete",
                    "未完整出现“仅供练习使用”六汉字（允许换行，不允许缺字、同音替换或只写练习用）。",
                    H.whole_card_ev(cards))


def r032(task, spec, cards):
    H.check_download_failed(cards)
    if not H.cards_of(cards, H.PKG_ROLES):
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    if _any_line_unreadable(cards):
        return H.result("ambiguous", "text_unreadable", "限制性文案区域存在不可读文本。", H.whole_card_ev(cards))
    a, ca, ta = H.has_sentence(cards, "仅供室内使用")
    b, cb, tb = H.has_sentence(cards, "适合室外长期放置")
    if a and b:
        return H.result("reject", "contradictory_clauses",
                        "同一包装同时出现“仅供室内使用”与“适合室外长期放置”，不以字号定优先级。",
                        [H.line_ev(ca, ta.get("text", ""), ta.get("bbox")),
                         H.line_ev(cb, tb.get("text", ""), tb.get("bbox"))])
    return H.result("pass", "no_contradiction", "未出现自相矛盾的限制性文案。",
                    H.whole_card_ev(cards))


def r033(task, spec, cards):
    H.check_download_failed(cards)
    if not H.cards_of(cards, H.PKG_ROLES):
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    if _any_line_unreadable(cards):
        return H.result("ambiguous", "text_unreadable", "组装说明存在不可读文本。", H.whole_card_ev(cards))
    steps = ["1 连接底座", "2 固定主体", "3 检查连接"]
    positions = []
    for s in steps:
        found, c, t = H.has_sentence(cards, s)
        if not found:
            return H.result("reject", "step_missing", f"组装说明缺少步骤“{s}”。", H.whole_card_ev(cards))
        text_all = [(i, text) for i, (text, _, _) in enumerate(H.readable_lines(cards))]
        idx = [i for i, text in text_all if s in text]
        if len(idx) != 1:
            if len(idx) == 0:
                return H.result("reject", "step_missing", f"步骤“{s}”缺失。", H.whole_card_ev(cards))
            return H.result("reject", "step_numbering_duplicated", f"步骤“{s}”重复编号。", H.whole_card_ev(cards))
        positions.append(idx[0])
    if positions != sorted(positions):
        return H.result("reject", "step_order_reversed", "组装步骤次序颠倒。", H.whole_card_ev(cards))
    return H.result("pass", "steps_in_order", "组装步骤按序完整出现。", H.whole_card_ev(cards))


def r034(task, spec, cards):
    H.check_download_failed(cards)
    if not H.scenario(task).get("declared_state") == "can_disassemble_in_storage" and \
            not caps.text_equal(str(H.scenario(task).get("declared_state", "")), "can_disassemble_in_storage"):
        return H.not_applicable("任务未申报收纳状态可拆卸，本条不触发。")
    if _any_line_unreadable(cards):
        return H.result("ambiguous", "text_unreadable", "例外场景说明存在不可读文本。", H.whole_card_ev(cards))
    a, _, _ = H.has_sentence(cards, "使用时不可拆卸")
    b, _, _ = H.has_sentence(cards, "收纳时可拆卸")
    if a and b:
        return H.result("pass", "exception_notes_complete", "使用与收纳两条件说明齐全。", H.whole_card_ev(cards))
    swapped_a, _, _ = H.has_sentence(cards, "使用时可拆卸")
    swapped_b, _, _ = H.has_sentence(cards, "收纳时不可拆卸")
    if swapped_a or swapped_b:
        return H.result("reject", "exception_notes_swapped", "两条件互换，不符合要求。", H.whole_card_ev(cards))
    return H.result("reject", "exception_notes_missing", "缺少任一条件的说明。", H.whole_card_ev(cards))


def r035(task, spec, cards):
    H.check_download_failed(cards)
    mode = H.md(task).get("language_mode")
    if not mode or not caps.nfkc_strip(mode):
        return H.result("ambiguous", "language_mode_missing", "语言声明缺失。", [], "unknown")
    mode = caps.nfkc_strip(mode)
    if _any_line_unreadable(cards):
        return H.result("ambiguous", "text_unreadable", "关键句区域存在不可读文本。", H.whole_card_ev(cards))
    need = []
    if caps.text_equal(mode, "中文"):
        need = ["保持干燥"]
    elif caps.text_equal(mode, "英文"):
        need = ["Keep dry"]
    elif caps.text_equal(mode, "双语"):
        need = ["保持干燥", "Keep dry"]
    else:
        return H.result("ambiguous", "language_mode_unknown", f"语言声明 {mode} 不在已知口径内。", [], "unknown")
    missing = []
    for s in need:
        found, c, t = H.has_sentence(cards, s)
        if not found:
            missing.append(s)
    if missing:
        return H.result("reject", "required_sentence_missing",
                        f"语言声明为{mode}，缺少关键句：" + "、".join(f"“{s}”" for s in missing)
                        + "（英文大小写按原文精确比较）。",
                        H.whole_card_ev(cards))
    found, c, t = H.has_sentence(cards, need[-1])
    ev = [H.line_ev(c, t.get("text", ""), t.get("bbox"))] if c else H.whole_card_ev(cards)
    return H.result("pass", "required_sentences_present", f"{mode}模式关键句齐全。", ev)


def r036(task, spec, cards):
    H.check_download_failed(cards)
    if not H.cards_of(cards, H.PKG_ROLES):
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    # 被遮挡导致否定词无法辨认 → ambiguous；仅显示请倒置/倒置 → reject
    for c in cards:
        if c.get("status") != "ok":
            continue
        for t in c.get("text_lines", []):
            if not t.get("readable") and "倒置" in caps.nfkc_strip(t.get("text", "")):
                return H.result("ambiguous", "negation_occluded",
                                "否定词被遮挡导致无法辨认。", [H.line_ev(c, t.get("text", ""), t.get("bbox"))])
    full, cf, tf = H.has_sentence(cards, "请勿倒置")
    if full:
        return H.result("pass", "negation_preserved", "“请勿倒置”完整保留。",
                        [H.line_ev(cf, tf.get("text", ""), tf.get("bbox"))] if cf else H.whole_card_ev(cards))
    partial, cp, tp = H.has_sentence(cards, "请倒置")
    bare, cb, tb = H.has_sentence(cards, "倒置")
    if partial or bare:
        return H.result("reject", "negation_missing",
                        "明确缺少否定词（仅显示请倒置或倒置）。",
                        [H.line_ev(cp or cb, (tp or tb).get("text", ""), (tp or tb).get("bbox"))]
                        if (cp or cb) else H.whole_card_ev(cards))
    return H.not_applicable("包装未出现倒置相关文案，本条不触发。")
