"""F02 商品身份与型号（R007—R012）。"""
import engine.helpers as H
from engine.capabilities import caps


def r007(task, spec, cards):
    """包装型号与申报匹配：缺失/不一致 reject；读不清 ambiguous。"""
    H.check_download_failed(cards)
    st, v, f, c = H.find_field(cards, "型号")
    if st == "no_material":
        return H.result("ambiguous", "no_package_material", "未提交包装材料，无法核验型号。",
                        [], "unknown")
    if st == "found_missing":
        return H.result("reject", "model_field_missing",
                        "完整清晰的包装规定检查范围内没有型号字段。", H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "model_unreadable", "型号区域读不清，不能用申报型号补不可读事实。",
                        [H.field_ev(f, c)] if f else [])
    declared = H.md(task).get("declared_model")
    if declared is None:
        return H.result("ambiguous", "declared_model_missing", "申报型号缺失，无法比较。",
                        [], "unknown")
    if not caps.model_equal(v, declared):
        return H.result("reject", "model_mismatch",
                        f"包装型号 {v} 与申报型号 {declared} 不一致（总则型号归一化比较）。",
                        [H.field_ev(f, c)])
    return H.result("pass", "model_match", f"包装型号与申报型号 {declared} 一致。", [H.field_ev(f, c)])


def r008(task, spec, cards):
    """套装型号覆盖：组件型号集合(去重)须等于 declared_component_models。"""
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_component_models")
    if not declared:
        return H.result("ambiguous", "declared_components_missing",
                        "申报组件型号清单缺失，无法核验。", [], "unknown")
    declared_models = []
    for d in declared:
        m = (d or {}).get("model") if isinstance(d, dict) else d
        if m is None:
            return H.result("ambiguous", "declared_components_missing",
                            "申报组件型号缺失，无法核验。", [], "unknown")
        declared_models.append(caps.model_normalize(m))
    labels = H.labels_of(cards)
    listed = []
    for lb, c in labels:
        for f in lb.get("fields", []):
            if f.get("readable") and any(caps.text_equal(f.get("name", ""), n)
                                        for n in ("组件型号", "组件型号列表")):
                listed.append((f, c))
    if not listed:
        fs = H.fields_named(labels, "组件型号")
        if not fs:
            return H.result("reject", "component_list_missing",
                            "完整清晰的外包装上没有组件型号清单。", H.whole_card_ev(cards))
        return H.result("ambiguous", "component_list_unreadable", "组件型号清单不可读。",
                        [H.field_ev(fs[0][0], fs[0][1])])
    values = []
    for f, c in listed:
        for part in str(f.get("value", "")).replace("，", ",").replace("、", ",").split(","):
            p = caps.nfkc_strip(part)
            if p:
                values.append(caps.model_normalize(p))
    if len(values) < len(declared_models):
        return H.result("ambiguous", "component_list_incomplete",
                        "组件型号列表不完整可见，不能确认是否缺少型号。", [H.field_ev(listed[0][0], listed[0][1])])
    if sorted(values) != sorted(declared_models):
        return H.result("reject", "component_set_mismatch",
                        f"组件型号集合与申报不符（包装 {values}；申报 {declared_models}）。",
                        [H.field_ev(listed[0][0], listed[0][1])])
    return H.result("pass", "component_set_match", "组件型号集合与申报一致。",
                    [H.field_ev(listed[0][0], listed[0][1])])


def r009(task, spec, cards):
    """序列号唯一性：独立销售多件商品，每件可读序列号互不相同。"""
    H.check_download_failed(cards)
    if not H.scenario(task).get("independent_sale"):
        return H.not_applicable("任务未申报独立销售，本条不适用。")
    labels = H.labels_of(cards)
    sers = H.fields_named(labels, "序列号")
    if not sers:
        return H.result("reject", "serial_missing",
                        "完整清晰材料范围内没有可读序列号。", H.whole_card_ev(cards))
    readable = [caps.nfkc_strip(f.get("value")) for f, _ in sers if f.get("readable")]
    unreadable = [(f, c) for f, c in sers if not f.get("readable")]
    if unreadable:
        return H.result("ambiguous", "serial_unreadable", "存在因图像质量无法确认的序列号。",
                        [H.field_ev(*unreadable[0])])
    if len(readable) < 2:
        return H.result("ambiguous", "serial_count_insufficient",
                        "可见序列号不足两件，无法确认多件商品各有序列号。", H.whole_card_ev(cards))
    if len(set(readable)) != len(readable):
        return H.result("reject", "serial_duplicate", "存在重复的序列号。", H.whole_card_ev(cards))
    return H.result("pass", "serial_unique", "各序列号可读且互不相同。", H.whole_card_ev(cards))


def r010(task, spec, cards):
    """主型号与兼容型号分离：declared_model 必须匹配"主型号"字段。"""
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_model")
    if declared is None:
        return H.result("ambiguous", "declared_model_missing", "申报型号缺失。", [], "unknown")
    labels = H.labels_of(cards)
    main_f = H.fields_named(labels, "主型号")
    comp_f = H.fields_named(labels, "兼容型号")
    if main_f:
        f, c = main_f[0]
        if not f.get("readable"):
            return H.result("ambiguous", "main_model_unreadable",
                            "主型号不可读，兼容型号不补全主型号。", [H.field_ev(f, c)])
        v = caps.nfkc_strip(f.get("value"))
        if not caps.model_equal(v, declared):
            return H.result("reject", "main_model_mismatch",
                            f"主型号 {v} 与申报 {declared} 不匹配。", [H.field_ev(f, c)])
        return H.result("pass", "main_model_match", "申报型号与主型号字段匹配。", [H.field_ev(f, c)])
    if comp_f:
        if any(caps.model_equal(caps.nfkc_strip(f.get("value")), declared) for f, _ in comp_f):
            return H.result("reject", "only_in_compatible",
                            "申报型号仅出现在兼容型号列表中，不满足要求。",
                            [H.field_ev(comp_f[0][0], comp_f[0][1])])
        return H.result("ambiguous", "main_model_missing",
                        "未见主型号字段，无法确认申报型号位置。", H.whole_card_ev(cards))
    return H.result("reject", "model_fields_missing",
                    "完整清晰包装上没有主型号与兼容型号字段。", H.whole_card_ev(cards))


def r011(task, spec, cards):
    """新旧型号映射：包装使用 old_model 时证明须写出 old→declared 一对一替代关系。"""
    H.check_download_failed(cards)
    old = H.md(task).get("old_model")
    declared = H.md(task).get("declared_model")
    if old is None or declared is None:
        return H.result("ambiguous", "old_model_metadata_missing",
                        "old_model 或申报型号缺失，无法核验映射。", [], "unknown")
    labels = H.labels_of(cards)
    uses_old = any(caps.model_equal(caps.nfkc_strip(f.get("value")), old)
                   for f, _ in H.fields_named(labels, "型号"))
    if not uses_old:
        return H.not_applicable("包装未使用 old_model，本条不触发。")
    cert_labels = H.labels_of(cards, H.CERT_ROLES)
    for lb, c in cert_labels:
        for f in lb.get("fields", []):
            if f.get("readable"):
                line = caps.nfkc_strip(f.get("line", "") or f.get("value", ""))
                if old in line and declared in line:
                    if any(k in line for k in ("替代", "取代", "替换", "→")):
                        return H.result("pass", "replacement_mapping_stated",
                                        f"证明文件明确写出 {old} 到 {declared} 的替代关系。",
                                        [H.field_ev(f, c)])
                    return H.result("reject", "no_replacement_relation",
                                    f"证明只同时列出 {old} 与 {declared}，未写明一对一替代关系。",
                                    [H.field_ev(f, c)])
    return H.result("ambiguous", "cert_mapping_unclear",
                    "无法确认证明文件是否写明替代关系。", H.whole_card_ev(cards))


def r012(task, spec, cards):
    """型号相似字符区分：0/1 按字符身份匹配，不接受 O/I 替代。"""
    H.check_download_failed(cards)
    st, v, f, c = H.find_field(cards, "型号")
    declared = H.md(task).get("declared_model")
    if st == "no_material":
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    if st == "found_missing":
        return H.result("reject", "model_field_missing", "完整清晰范围内没有型号字段。",
                        H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "model_unreadable", "图像无法区分相似字符或型号不可读。",
                        [H.field_ev(f, c)] if f else [])
    if declared is None:
        return H.result("ambiguous", "declared_model_missing", "申报型号缺失。", [], "unknown")
    if not caps.model_equal(v, declared):
        # 字符级提示：O/I 替代即不一致
        return H.result("reject", "character_identity_mismatch",
                        f"型号 {v} 与申报 {declared} 按字符身份不一致（不接受 O/I 替代数字）。",
                        [H.field_ev(f, c)])
    return H.result("pass", "character_identity_match", "型号字符身份与申报一致。", [H.field_ev(f, c)])
