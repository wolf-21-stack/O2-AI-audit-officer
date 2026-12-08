"""F03 字段完整性与格式（R013—R018）。"""
import re

import engine.helpers as H
from engine.capabilities import caps


def _fmt_check(cards, field_name, format_ok, format_desc, quote):
    """格式族通用：字段清晰但格式不符→reject；不可读→ambiguous；缺失→reject。"""
    st, v, f, c = H.find_field(cards, field_name)
    if st == "no_material":
        return H.result("ambiguous", "no_material", "未提交可核验材料。", [], "unknown")
    if st == "found_missing":
        return H.result("reject", f"{field_name}_missing",
                        f"完整清晰范围内没有{field_name}字段。", H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", f"{field_name}_unreadable", f"{field_name}不可读。",
                        [H.field_ev(f, c)] if f else [])
    if not format_ok(v):
        return H.result("reject", f"{field_name}_format",
                        f"{field_name} {v} {format_desc}", [H.field_ev(f, c, quote)])
    return H.result("pass", f"{field_name}_format_ok", f"{field_name}格式符合要求。",
                    [H.field_ev(f, c, quote)])


def r013(task, spec, cards):
    H.check_download_failed(cards)
    return _fmt_check(cards, "材料编号", caps.qlab_format_ok,
                      "不符合 QLAB- 后接恰好 6 位数字的形式（前缀大写、前导零保留）。",
                      "材料编号须为大写 QLAB- 后接恰好 6 位数字")


def r014(task, spec, cards):
    """批次号：YYYYMMDD 真实公历日期 + 半角连字符 + 3 位流水号。"""

    def ok(v):
        m = re.fullmatch(r"(\d{8})-(\d{3})", caps.nfkc_strip(v))
        if not m:
            return False
        d = m.group(1)
        return caps.parse_date(f"{d[:4]}-{d[4:6]}-{d[6:]}") is not None

    H.check_download_failed(cards)
    return _fmt_check(cards, "批次号", ok, "不是真实公历日期或结构错误（YYYYMMDD-NNN）。",
                      "批次号须为真实公历日期 YYYYMMDD、一个半角连字符、3 位数字流水号")


def r015(task, spec, cards):
    """件数：不带小数点的正整数后接"件"。"""

    def ok(v):
        return bool(re.fullmatch(r"[1-9]\d*件", caps.nfkc_strip(v)))

    H.check_download_failed(cards)
    return _fmt_check(cards, "件数", ok,
                      "不是不带小数点的正整数后接件（0/负数/小数/一套均不满足）。",
                      "件数字段须为不带小数点的正整数，后接件")


def r016(task, spec, cards):
    """支持地址：https:// 开头且非空主机名。"""

    def ok(v):
        v = caps.nfkc_strip(v)
        if not v.startswith("https://"):
            return False
        return bool(re.match(r"https://[^\s/]+", v))

    H.check_download_failed(cards)
    return _fmt_check(cards, "支持地址", ok, "不以 https:// 开头或主机名为空。",
                      "支持地址须以 https:// 开头并具有非空主机名")


def r017(task, spec, cards):
    """启用日/截止日同时给出、合法且有序。"""
    H.check_download_failed(cards)
    labels = H.labels_of(cards)
    start = H.fields_named(labels, "启用日")
    end = H.fields_named(labels, "截止日")
    if not start and not end:
        return H.result("reject", "date_fields_missing",
                        "完整清晰标签上没有启用日和截止日字段。", H.whole_card_ev(cards))
    if not start or not end:
        return H.result("reject", "date_one_end_missing",
                        "只给出了一端日期，不满足要求。", H.whole_card_ev(cards))
    s_f, s_c = start[0]
    e_f, e_c = end[0]
    if not s_f.get("readable") or not e_f.get("readable"):
        return H.result("ambiguous", "date_unreadable", "日期不可读。",
                        [H.field_ev(s_f, s_c), H.field_ev(e_f, e_c)])
    s_d = caps.parse_date(s_f.get("value"))
    e_d = caps.parse_date(e_f.get("value"))
    if s_d is None or e_d is None:
        bad = s_f if s_d is None else e_f
        bad_c = s_c if s_d is None else e_c
        return H.result("reject", "date_invalid", "存在非法日期。", [H.field_ev(bad, bad_c)])
    if s_d > e_d:
        return H.result("reject", "date_order", "启用日晚于截止日。",
                        [H.field_ev(s_f, s_c), H.field_ev(e_f, e_c)])
    return H.result("pass", "date_ordered", "启用日与截止日合法且有序。",
                    [H.field_ev(s_f, s_c), H.field_ev(e_f, e_c)])


def r018(task, spec, cards):
    """双语版包装：产品名称与 Product Name 两非空字段成对。"""
    H.check_download_failed(cards)
    if not caps.text_equal(H.md(task).get("language_mode", ""), "双语"):
        return H.not_applicable("任务未声明双语版包装，本条不触发。")
    labels = H.labels_of(cards)
    cn = H.fields_named(labels, "产品名称")
    en = H.fields_named(labels, "Product Name")
    for name, fs in (("产品名称", cn), ("Product Name", en)):
        if not fs:
            return H.result("reject", f"field_missing_{name}",
                            f"双语包装缺少非空的{name}字段。", H.whole_card_ev(cards))
        if not fs[0][0].get("readable") or not caps.nfkc_strip(fs[0][0].get("value", "")):
            if not fs[0][0].get("readable"):
                return H.result("ambiguous", f"field_unreadable_{name}", f"{name}不可读。",
                                [H.field_ev(*fs[0])])
            return H.result("reject", f"field_empty_{name}", f"{name}为空。",
                            [H.field_ev(*fs[0])])
    return H.result("pass", "bilingual_pair_ok", "双语字段成对且非空。",
                    [H.field_ev(*cn[0]), H.field_ev(*en[0])])
