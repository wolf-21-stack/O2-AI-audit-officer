"""F09 跨材料关系核验（R049—R054）。"""
import re

import engine.helpers as H
from engine.capabilities import caps


def _number_from(cards, roles, first_page_only=False):
    st, v, f, c = H.find_field(cards, "材料编号", roles)
    return st, v, f, c


def r049(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_material_number")
    st_p, v_p, f_p, c_p = _number_from(cards, H.PKG_ROLES)
    st_c, v_c, f_c, c_c = _number_from(cards, H.CERT_ROLES)
    if declared is None or st_p != "ok" or st_c != "ok":
        if st_p == "unreadable" or st_c == "unreadable":
            return H.result("ambiguous", "number_unreadable", "包装或证明的材料编号不可读。",
                            H.whole_card_ev(cards))
        missing = []
        if declared is None:
            missing.append("商品申报")
        if st_p == "found_missing":
            missing.append("包装")
        if st_c == "found_missing":
            missing.append("证明首页")
        if st_p == "no_material" or st_c == "no_material":
            return H.result("ambiguous", "source_missing", "缺少可比对的材料来源。", [], "unknown")
        return H.result("reject", "number_missing", "材料编号缺失：" + "、".join(missing) + "。",
                        H.whole_card_ev(cards))
    vals = [caps.nfkc_strip(str(declared)), v_p, v_c]
    if len(set(vals)) == 1:
        return H.result("pass", "three_way_consistent", "包装、证明首页与申报三方材料编号一致。",
                        [H.field_ev(f_p, c_p), H.field_ev(f_c, c_c)])
    if len(set(vals)) == 2:
        return H.result("reject", "not_three_way_consistent",
                        f"三方材料编号不一致（申报 {declared}；包装 {v_p}；证明 {v_c}），仅两方一致不满足。",
                        [H.field_ev(f_p, c_p), H.field_ev(f_c, c_c)])
    return H.result("reject", "all_different", f"三方材料编号互不一致（{vals}）。",
                    [H.field_ev(f_p, c_p), H.field_ev(f_c, c_c)])


def _is_mask(value):
    """遮挡占位（{MASK}/{ MASK}/＊＊）不是可判定的配对值。"""
    s = caps.nfkc_strip(value).replace(" ", "")
    return bool(s) and "{" in s and "MASK" in s.upper()


def _parse_component_records(cards):
    """从证明材料解析组件配对记录 (component_id, model_or_None)。支持明示列表与矩阵。

    合格感知器对同一张图的结构可以不同：配对行（a → EDU-753）可能在 text_lines，
    也可能被结构化进 labels.fields（不可读时 value=null）。两处都消费，按
    (component_id) 去重（先到先得，text_lines 先于 fields）；{MASK} 占位一律按
    "不可读"处理，绝不当作配对型号——否则不可读项丢失会被判成决定性错配。
    """
    out, seen = [], set()

    def add(cid, model, bbox):
        cid = caps.nfkc_strip(cid)
        if not cid or cid in seen:
            return
        seen.add(cid)
        out.append((cid, model, bbox))

    for c in cards:
        if c.get("status") != "ok" or c.get("role") not in H.CERT_ROLES:
            continue
        mx = c.get("matrix")
        if mx:
            for cell in mx.get("cells", []):
                if cell.get("state") == "present":
                    add(mx["rows"][cell["r"]], caps.nfkc_strip(mx["cols"][cell["c"]]), cell.get("bbox"))
                elif cell.get("state") == "unreadable":
                    add(mx["rows"][cell["r"]], None, cell.get("bbox"))
            continue
        for t in c.get("text_lines", []):
            text = caps.nfkc_strip(t.get("text", ""))
            if not t.get("readable"):
                m = re.match(r"^(\S+)\s*→", text)
                if m:
                    add(m.group(1), None, t.get("bbox"))
                continue
            m = re.match(r"^(\S+)\s*→\s*(\S+)$", text)
            if m:
                val = caps.nfkc_strip(m.group(2))
                add(m.group(1), None if _is_mask(val) else val, t.get("bbox"))
        for lb in c.get("labels", []):
            for f in lb.get("fields", []):
                val = f.get("value")
                ok = f.get("readable") is True and val is not None and not _is_mask(val)
                add(f.get("name", ""), caps.nfkc_strip(val) if ok else None, f.get("bbox"))
    return out


def r050(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_components")
    if not declared:
        return H.result("ambiguous", "declared_components_missing", "申报组件清单缺失。", [], "unknown")
    records = _parse_component_records(cards)
    if not records:
        return H.result("ambiguous", "component_table_missing", "证明文件未见组件表（明示列表或矩阵）。",
                        [], "unknown")
    by_cid = {}
    for cid, model, bbox in records:
        by_cid.setdefault(cid, []).append((model, bbox))
    violations, unknowns = [], []
    for d in declared:
        cid = caps.nfkc_strip(str(d.get("component_id")))
        model = caps.nfkc_strip(str(d.get("model")))
        entries = by_cid.get(cid)
        if not entries:
            violations.append(f"组件 {cid} 缺失")
            continue
        matched = False
        has_unknown = False
        for m, _ in entries:
            if m is None:
                has_unknown = True
            elif caps.model_equal(m, model):
                matched = True
            else:
                # 已知错配是决定性违规（不因其他未知推 ambiguous）
                violations.append(f"组件 {cid} 配对 {m} 与申报 {model} 不符")
        if not matched and not has_unknown:
            violations.append(f"组件 {cid} 配对型号与申报 {model} 不符")
        if not matched and has_unknown:
            unknowns.append(f"组件 {cid} 的型号不可读，不能补全")
    if violations:
        return H.result("reject", "pairing_mismatch", "组件配对与申报不符：" +
                        "；".join(dict.fromkeys(violations)) + "（集合相同但对应到不同组件 ID 仍不符合）。",
                        H.whole_card_ev(cards))
    if unknowns:
        return H.result("ambiguous", "pairing_unknown", "；".join(dict.fromkeys(unknowns)) +
                        "，不能补全。", H.whole_card_ev(cards))
    return H.result("pass", "pairing_match", "组件表配对与申报清单逐项一致。", H.whole_card_ev(cards))


def r051(task, spec, cards):
    H.check_download_failed(cards)
    st, v, f, c = H.find_field(cards, "批次号", H.PKG_ROLES)
    if st == "no_material":
        return H.result("ambiguous", "no_material", "未提交包装材料。", [], "unknown")
    if st == "found_missing":
        return H.result("reject", "batch_missing", "包装没有数字批次号。", H.whole_card_ev(cards))
    if st == "unreadable":
        return H.result("ambiguous", "batch_unreadable", "批次号不可读。",
                        [H.field_ev(f, c)] if f else [])
    b = caps.nfkc_strip(v)
    if not re.fullmatch(r"\d+", b):
        return H.result("reject", "batch_not_nonneg_int",
                        f"批次号 {b} 不是非负整数（前导零不影响数值比较）。", [H.field_ev(f, c)])
    batch = int(b)
    # 从证明材料找数字闭区间
    interval = None
    for cc in H.cards_of(cards, H.CERT_ROLES):
        for t in cc.get("text_lines", []):
            text = caps.nfkc_strip(t.get("text", ""))
            m = re.search(r"(\d+)\s*[-–—至]\s*(\d+)", text)
            if m and ("区间" in text or "批次" in text or "范围" in text):
                interval = (int(m.group(1)), int(m.group(2)), cc, t)
                break
        if interval:
            break
    if interval is None:
        # 兜底：证书上任意 N-N 模式字段
        for lb, cc in H.labels_of(cards, H.CERT_ROLES):
            for ff in lb.get("fields", []):
                if not ff.get("readable"):
                    continue
                m = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", caps.nfkc_strip(ff.get("value", "")))
                if m:
                    interval = (int(m.group(1)), int(m.group(2)), cc, ff)
                    break
            if interval:
                break
    if interval is None:
        return H.result("ambiguous", "allow_interval_missing", "证明未给出数字闭区间，无法核验。",
                        [], "unknown")
    lo, hi, cc, t = interval
    if not (lo <= batch <= hi):
        t_text = t.get("text", "") if isinstance(t, dict) else str(t)
        t_bbox = t.get("bbox") if isinstance(t, dict) else None
        return H.result("reject", "batch_out_of_range",
                        f"批次号 {batch} 不在证明允许闭区间 [{lo}, {hi}] 内。",
                        [H.field_ev(f, c), H.line_ev(cc, t_text or f"允许闭区间 {lo}—{hi}", t_bbox)])
    return H.result("pass", "batch_in_range", f"批次号 {batch} 位于允许闭区间 [{lo}, {hi}] 内。",
                    [H.field_ev(f, c)])


def r052(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_model")
    if declared is None:
        return H.result("ambiguous", "declared_model_missing", "申报型号缺失。", [], "unknown")
    st, v_pkg, f_pkg, c_pkg = H.find_field(cards, "规格", H.PKG_ROLES)
    if st == "unreadable":
        return H.result("ambiguous", "package_spec_unreadable", "包装规格不可读。",
                        [H.field_ev(f_pkg, c_pkg)] if f_pkg else [])
    if st != "ok":
        return H.result("ambiguous", "package_spec_missing", "包装未见规格字段。", [], "unknown")
    # 证明中 declared_model 对应的规格
    spec_val = None
    ev = None
    for lb, cc in H.labels_of(cards, H.CERT_ROLES):
        for ff in lb.get("fields", []):
            if not ff.get("readable"):
                continue
            name = caps.nfkc_strip(ff.get("name", ""))
            if caps.model_equal(declared, name.split("规格")[0].strip()) or \
                    (declared in name and "规格" in name):
                spec_val = caps.nfkc_strip(ff.get("value", ""))
                ev = H.field_ev(ff, cc)
                break
        if spec_val:
            break
    if spec_val is None:
        # 从证明文本行找 "型号：规格" 或 "型号 规格"
        for cc in H.cards_of(cards, H.CERT_ROLES):
            for t in cc.get("text_lines", []):
                if not t.get("readable"):
                    continue
                text = caps.nfkc_strip(t.get("text", ""))
                m = re.match(rf"{re.escape(caps.nfkc_strip(declared))}\s*[:：]\s*(\S+)", text)
                if m:
                    spec_val = m.group(1)
                    ev = H.line_ev(cc, text, t.get("bbox"))
                    break
            if spec_val:
                break
    if spec_val is None:
        return H.result("reject", "model_spec_missing",
                        f"证明文件未见 {declared} 对应的规格，不得借用同文件另一型号的规格。",
                        H.whole_card_ev(cards))
    if not caps.text_equal(spec_val, v_pkg):
        return H.result("reject", "spec_mismatch",
                        f"申报型号 {declared} 对应规格 {spec_val} 与包装规格 {v_pkg} 不一致。",
                        [H.field_ev(f_pkg, c_pkg)] + ([ev] if ev else []))
    return H.result("pass", "spec_match", f"{declared} 对应规格与包装规格一致（{v_pkg}）。",
                    [H.field_ev(f_pkg, c_pkg)] + ([ev] if ev else []))


def r053(task, spec, cards):
    H.check_download_failed(cards)
    pkg_cards = H.cards_of(cards, H.PKG_ROLES)
    cert_cards = H.cards_of(cards, H.CERT_ROLES)
    if not pkg_cards or not cert_cards:
        return H.result("ambiguous", "sources_missing", "未同时提交包装实拍图与证明附图。", [], "unknown")
    st_m, v_m, f_m, c_m = H.find_field(cards, "主型号", H.PKG_ROLES)
    if st_m != "ok":
        st_m, v_m, f_m, c_m = H.find_field(cards, "型号", H.PKG_ROLES)
    st_n, v_n, f_n, c_n = H.find_field(cards, "材料编号", H.PKG_ROLES)
    if st_m == "unreadable" or st_n == "unreadable":
        return H.result("ambiguous", "pkg_anchor_unreadable", "包装锚点字段不可读。", H.whole_card_ev(cards))
    if st_m != "ok" or st_n != "ok":
        return H.result("ambiguous", "pkg_anchor_missing", "包装未见主型号或材料编号。", [], "unknown")
    cert_text = [caps.nfkc_strip(t.get("text", "")) for cc in cert_cards
                 for t in cc.get("text_lines", []) if t.get("readable")]
    joined = "\n".join(cert_text)
    model_in = any(v_m in line for line in cert_text)
    number_in = any(v_n in line for line in cert_text)
    if model_in and number_in:
        return H.result("pass", "anchors_match",
                        f"包装主型号 {v_m} 与材料编号 {v_n} 同时出现在证明附图可见字段中。",
                        [H.field_ev(f_m, c_m), H.field_ev(f_n, c_n)])
    return H.result("reject", "anchors_not_match",
                    "包装主型号与材料编号未同时与证明附图匹配（只有图案、颜色或版式相似不满足要求）。",
                    [H.field_ev(f_m, c_m), H.field_ev(f_n, c_n)])


def r054(task, spec, cards):
    H.check_download_failed(cards)
    certs = H.labels_of(cards, H.CERT_ROLES, include_voided=False)
    if len(certs) < 2:
        return H.not_applicable("未提交两份未作废同号证明文件，本条不触发。")
    groups = {}
    for lb, c in certs:
        num_f = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "材料编号")]
        contact_f = [f for f in lb.get("fields", [])
                     if "联系方" in f.get("name", "") or "联系人" in f.get("name", "")]
        if not num_f or not num_f[0].get("readable"):
            continue
        num = caps.nfkc_strip(num_f[0].get("value"))
        contact = None
        if contact_f and contact_f[0].get("readable"):
            contact = caps.nfkc_strip(contact_f[0].get("value"))
        groups.setdefault(num, set()).add(contact)
    for num, contacts in groups.items():
        real = {x for x in contacts if x is not None}
        if len(real) > 1:
            return H.result("ambiguous", "same_number_diff_contact",
                            f"材料编号 {num} 的两份未作废证明文件联系方名称不同（{sorted(real)}），"
                            "视为冲突，不自行选择最新上传文件。",
                            H.whole_card_ev(cards))
    return H.result("pass", "no_contact_conflict", "未作废同号证明文件联系方一致或无冲突。",
                    H.whole_card_ev(cards))
