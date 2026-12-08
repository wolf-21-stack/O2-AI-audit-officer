"""F07 参数与数值关系（R037—R042）。仅允许原文换算：1L=1000mL、g/kg、cm/mm。"""
import datetime
import re

import engine.helpers as H
from engine.capabilities import caps


def _weight_g(value):
    pu = H.parse_number_unit(value)
    if not pu:
        return None
    n, u = pu
    if u not in ("g", "kg"):
        return None
    return n * (1000.0 if u == "kg" else 1.0)


def r037(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_capacity_ml")
    if declared is None:
        return H.result("ambiguous", "declared_capacity_missing", "申报容量缺失。", [], "unknown")
    st, v, f, c = H.find_field(cards, "容量", H.PKG_ROLES)
    if st == "found_missing":
        return H.result("reject", "capacity_field_missing", "完整清晰包装上没有容量字段。",
                        H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "capacity_unreadable", "容量不可读。",
                        [H.field_ev(f, c)] if f else [])
    pu = H.parse_number_unit(v or "")
    if not pu or pu[1] not in ("mL", "L"):
        return H.result("reject", "capacity_unit_unsupported",
                        f"容量 {v} 使用了不允许的单位或无法解析。", [H.field_ev(f, c)])
    n, u = pu
    ml = n * (1000.0 if u == "L" else 1.0)
    if abs(ml - float(declared)) > 1e-9:
        return H.result("reject", "capacity_mismatch",
                        f"包装容量 {v} 与申报 {declared} mL 不一致，不允许额外误差。",
                        [H.field_ev(f, c)])
    return H.result("pass", "capacity_match", f"容量与申报 {declared} mL 一致。", [H.field_ev(f, c)])


def r038(task, spec, cards):
    H.check_download_failed(cards)
    st_n, v_n, f_n, c_n = H.find_field(cards, "净重", H.PKG_ROLES)
    st_g, v_g, f_g, c_g = H.find_field(cards, "总重", H.PKG_ROLES)
    if st_n == "unreadable" or st_g == "unreadable":
        return H.result("ambiguous", "weight_unreadable", "净重或总重不可读。", H.whole_card_ev(cards))
    if st_n == "found_missing" or st_g == "found_missing":
        if st_n == "no_material" or st_g == "no_material":
            return H.result("ambiguous", "no_material", "未提交包装材料。", [], "unknown")
        return H.not_applicable("包装未同时给出净重与总重，本条不触发。")
    wg_n, wg_g = _weight_g(v_n), _weight_g(v_g)
    if wg_n is None or wg_g is None:
        return H.result("reject", "weight_unit_unsupported",
                        "净重或总重使用了不允许的单位（仅允许 g 与 kg）。",
                        [H.field_ev(f_n, c_n), H.field_ev(f_g, c_g)])
    if wg_n <= 0 or wg_g <= 0:
        return H.result("reject", "weight_not_positive", "净重与总重均须为正数。",
                        [H.field_ev(f_n, c_n), H.field_ev(f_g, c_g)])
    if wg_n > wg_g:
        return H.result("reject", "net_exceeds_gross", "净重大于总重。",
                        [H.field_ev(f_n, c_n), H.field_ev(f_g, c_g)])
    return H.result("pass", "weights_ordered", "净重与总重为正且净重不大于总重。",
                    [H.field_ev(f_n, c_n), H.field_ev(f_g, c_g)])


def r039(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_height_cm")
    if declared is None:
        return H.result("ambiguous", "declared_height_missing", "申报高度缺失。", [], "unknown")
    st, v, f, c = H.find_field(cards, "可调高度", H.PKG_ROLES)
    if st == "found_missing":
        return H.result("reject", "range_field_missing", "完整清晰包装上没有可调高度区间。",
                        H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "range_unreadable", "可调高度区间不可读。",
                        [H.field_ev(f, c)] if f else [])
    m = re.search(r"(\d+(?:\.\d+)?)\s*(cm|mm)?\s*[-–—至]\s*(\d+(?:\.\d+)?)\s*(cm|mm)?",
                  caps.nfkc_strip(v or ""))
    if not m:
        return H.result("reject", "range_structure", f"可调高度区间 {v} 结构无法解析。",
                        [H.field_ev(f, c)])
    lo = float(m.group(1)) * (0.1 if (m.group(2) or "") == "mm" else 1.0)
    hi = float(m.group(3)) * (0.1 if (m.group(4) or "") == "mm" else 1.0)
    d = float(declared)
    if not (lo <= d <= hi):
        return H.result("reject", "range_not_covering",
                        f"可调高度区间 [{lo}, {hi}] cm 不包含申报值 {d} cm（端点允许相等）。",
                        [H.field_ev(f, c)])
    return H.result("pass", "range_covering", f"可调高度区间包含申报值 {d} cm。", [H.field_ev(f, c)])


def r040(task, spec, cards):
    H.check_download_failed(cards)
    labels = H.labels_of(cards)
    percents = []
    for lb, c in labels:
        for f in lb.get("fields", []):
            if not f.get("readable"):
                if "百分比" in f.get("name", "") or "%" in str(f.get("name", "")):
                    return H.result("ambiguous", "percent_unreadable", "填充物百分比不可读。",
                                    [H.field_ev(f, c)])
                continue
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", caps.nfkc_strip(f.get("value", "") or f.get("line", "")))
            if m and ("百分比" in f.get("name", "") or "%" in str(f.get("value", ""))):
                percents.append((float(m.group(1)), f, c))
    if len(percents) < 3:
        if len(percents) == 0:
            return H.not_applicable("材料未声明填充物百分比，本条不触发。")
        return H.result("reject", "percent_missing",
                        f"三类填充物百分比仅给出 {len(percents)} 类，缺失值不得当作零。",
                        [H.field_ev(*percents[0][1:])] if percents else H.whole_card_ev(cards))
    vals = [p[0] for p in percents]
    if any(v < 0 or v > 100 for v in vals):
        return H.result("reject", "percent_out_of_range", "存在不在 0 至 100 之间的百分比。",
                        [H.field_ev(*percents[0][1:])])
    if abs(sum(vals) - 100.0) > 1e-9:
        return H.result("reject", "percent_sum", f"百分比合计 {sum(vals)}%，不恰好为 100%。",
                        [H.field_ev(*percents[0][1:])])
    return H.result("pass", "percent_sum_ok", "三类百分比均在 0—100 且合计恰好 100%。",
                    [H.field_ev(*percents[0][1:])])


def r041(task, spec, cards):
    H.check_download_failed(cards)
    fronts = [c for c in H.cards_of(cards, H.PKG_ROLES)
              if (c.get("view") or {}).get("face_id") == "front"] or \
             H.cards_of(cards, H.PKG_ROLES)[:1]
    backs = [c for c in H.cards_of(cards, H.PKG_ROLES)
             if (c.get("view") or {}).get("face_id") == "back"]
    if not backs and len(H.cards_of(cards, H.PKG_ROLES)) >= 2:
        backs = H.cards_of(cards, H.PKG_ROLES)[1:]
    if len(H.cards_of(cards, H.PKG_ROLES)) < 2:
        return H.result("ambiguous", "faces_missing", "未同时提交正面与背面材料。", [], "unknown")
    vals = []
    for face_cards in (fronts, backs):
        got = None
        for c in face_cards:
            st, v, f, _ = H.find_field([c], "标称重量")
            if st == "unreadable":
                return H.result("ambiguous", "weight_side_unreadable", "一侧标称重量不可读。",
                                [H.field_ev(f, c)] if f else H.whole_card_ev(cards))
            if st == "ok":
                got = (v, f, c)
        if got is None:
            return H.result("reject", "weight_side_missing", "一面缺少标称重量字段。",
                            H.whole_card_ev(cards))
        vals.append(got)
    (v1, f1, c1), (v2, f2, c2) = vals
    g1, g2 = _weight_g(v1), _weight_g(v2)
    if g1 is None or g2 is None or g1 <= 0 or g2 <= 0:
        return H.result("reject", "weight_invalid",
                        "标称重量无法换算为克或非正数（仅允许 g/kg 按 1000 倍换算）。",
                        [H.field_ev(f1, c1), H.field_ev(f2, c2)])
    diff = abs(g1 - g2)
    tol = 0.01 * max(g1, g2)
    if diff > tol + 1e-9:
        return H.result("reject", "weight_tolerance_exceeded",
                        f"两面重量差 {diff:.4f} g 超过较大值 {max(g1, g2):g} g 的 1%（恰好 1% 允许）。",
                        [H.field_ev(f1, c1), H.field_ev(f2, c2)])
    return H.result("pass", "weight_tolerance_ok", "两面标称重量换算后相差不超过 1%。",
                    [H.field_ev(f1, c1), H.field_ev(f2, c2)])


def r042(task, spec, cards):
    H.check_download_failed(cards)
    prod = H.md(task).get("production_date")
    if not prod:
        return H.result("ambiguous", "production_date_missing", "生产日期缺失。", [], "unknown")
    p = caps.parse_date(prod)
    if p is None:
        return H.result("ambiguous", "production_date_invalid", f"生产日期 {prod} 非法。", [], "unknown")
    r = caps.parse_date(task.get("review_date", ""))
    if r is None:
        return H.result("ambiguous", "review_date_invalid", "审核基准日期非法。", [], "unknown")
    upper = p + datetime.timedelta(days=30)
    if r < p or r > upper:
        return H.result("reject", "outside_30day_window",
                        f"审核基准日期不在生产日 {p} 至 {upper}（含）30 自然日窗口内。",
                        H.whole_card_ev(cards))
    return H.result("pass", "within_30day_window",
                    f"审核基准日期位于生产日后 30 天内（{p} 至 {upper}）。", H.whole_card_ev(cards))
