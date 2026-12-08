"""F01 实拍证据完整性（R001—R006）、F04 标签位置与载体（R019—R024）、
F05 图形与视觉关系（R025—R030）。

视觉事实来自事实卡 view/shapes/labels.carrier/connected 与任务元数据
（material_context、opening_cut_lines、designated_regions），不从 ID/装饰推断。
"""
import re

import engine.helpers as H
from engine.capabilities import caps


def _pkg_views(cards):
    """[(view, card)] 包装实拍图视图。"""
    return [((c.get("view") or {}), c) for c in H.cards_of(cards, H.PKG_ROLES)]


def r001(task, spec, cards):
    H.check_download_failed(cards)
    has_pkg = H.scenario(task).get("has_outer_package")
    if has_pkg is False:
        return H.not_applicable("商品无外包装，本条不适用。")
    if has_pkg is None:
        return H.result("ambiguous", "has_outer_package_unknown",
                        "任务未申报是否有外包装。", [], "unknown")
    views = _pkg_views(cards)
    if not views:
        return H.result("reject", "main_view_missing", "未提交包装实拍图。", [])
    for v, c in views:
        b = (v or {}).get("boundaries") or {}
        if b and all(b.get(k) is True for k in ("top", "bottom", "left", "right")):
            return H.result("pass", "boundaries_visible", "提交的实拍图可见包装主面四个边界。",
                            [H.line_ev(c, "包装主视图（四个边界可见）")])
        if b and any(b.get(k) is False for k in ("top", "bottom", "left", "right")):
            return H.result("reject", "boundary_cropped", "实拍图明确裁去主面边界。",
                            [H.line_ev(c, "包装主视图（边界被裁去）")])
    return H.result("ambiguous", "boundary_uncertain", "遮挡导致不能确认主面边界。",
                    H.whole_card_ev(cards))


def r002(task, spec, cards):
    H.check_download_failed(cards)
    required = H.md(task).get("required_faces")
    if not required:
        return H.result("ambiguous", "required_faces_missing", "任务未申报 required_faces。",
                        [], "unknown")
    shown = set()
    for v, c in _pkg_views(cards):
        for f in (v or {}).get("faces_shown") or []:
            shown.add(caps.nfkc_strip(str(f)))
    missing = [f for f in required if caps.nfkc_strip(str(f)) not in shown]
    if missing:
        return H.result("reject", "declared_face_missing",
                        "明确缺少申报检查面的实拍图：" + "、".join(missing) + "。",
                        H.whole_card_ev(cards))
    return H.result("pass", "declared_faces_covered", "申报检查面均有实拍图覆盖。",
                    H.whole_card_ev(cards))


def r003(task, spec, cards):
    H.check_download_failed(cards)
    n = H.md(task).get("expected_page_count")
    if not n:
        return H.result("ambiguous", "expected_page_count_missing", "任务未给出证明文件总页数。",
                        [], "unknown")
    pages = sorted({c.get("page_index", 1) for c in H.cards_of(cards, H.CERT_ROLES)})
    if not pages:
        return H.result("reject", "cert_pages_missing", "未提交证明文件页。", [])
    unreadable_img = [c for c in H.cards_of(cards, H.CERT_ROLES)
                      if c.get("status") == "unreadable_image"]
    if unreadable_img:
        return H.result("ambiguous", "page_number_unreadable", "证明文件页码不可读。", H.whole_card_ev(cards))
    missing = [p for p in range(1, int(n) + 1) if p not in pages]
    if missing:
        return H.result("reject", "cert_page_missing",
                        f"证明文件缺页：{missing}（应提交第 1 至 {n} 页且页码可核对）。",
                        H.whole_card_ev(cards))
    over = [p for p in pages if p > int(n)]
    if over:
        return H.result("reject", "page_out_of_range", f"页码超出范围：{over}。", H.whole_card_ev(cards))
    return H.result("pass", "pages_complete", f"第 1 至 {n} 页齐全且页码可核对。", H.whole_card_ev(cards))


def r004(task, spec, cards):
    H.check_download_failed(cards)
    tag_labels = H.labels_of(cards, ("tag_photos",))
    if not tag_labels:
        pkg_tag = [(lb, c) for lb, c in H.labels_of(cards, H.PKG_ROLES)
                   if lb.get("carrier") == "tag"]
        tag_labels = pkg_tag
    if not tag_labels:
        return H.not_applicable("未使用附签承载审核字段，本条不触发。")
    for lb, c in tag_labels:
        if lb.get("connected") is True:
            return H.result("pass", "tag_connection_captured",
                            "至少一张实拍图同时显示附签、连接件与相连的包装。",
                            [H.line_ev(c, "附签与包装连接关系同框")])
    return H.result("reject", "tag_detached",
                    "只提交脱离载体的附签照片，未同时显示附签、连接件与相连的商品或包装。",
                    [H.line_ev(tag_labels[0][1], "附签照片（未见连接关系）")])


def r005(task, spec, cards):
    """R005：待核验字段在主视图被可见遮挡物覆盖时须有同字段无遮挡补充视图。

    主视图 = target 字段被遮挡（unreadable）的那张包装图（规则触发前提），
    其余包装图为补图候选。身份桥 = 主图与补图共享可读的关联键（材料编号）：
    键一致 → pass；键明确不同 → reject；任一侧键不可读、无法建立同一性 →
    ambiguous（补图是否同一字段不能确认）。全部图 target 可读 → 规则未触发 pass。
    """
    H.check_download_failed(cards)
    target = H.md(task).get("target_field") or "型号"
    key = "材料编号"
    pkg = H.cards_of(cards, H.PKG_ROLES)
    if not pkg:
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")

    def field_state(card, name):
        return H.find_field([card], name)

    occluded = [c for c in pkg if field_state(c, target)[0] == "unreadable"]
    if not occluded:
        missing = all(field_state(c, target)[0] == "found_missing" for c in pkg)
        ok_any = any(field_state(c, target)[0] == "ok" for c in pkg)
        if missing and not ok_any:
            return H.result("reject", "target_field_missing",
                            f"完整清晰范围内没有{target}字段。", H.whole_card_ev(pkg))
        if ok_any:
            return H.result("pass", "no_occlusion_on_target",
                            f"待核验字段 {target} 未被遮挡，无需补图。",
                            [H.field_ev(f, c) for st, v, f, c in
                             (field_state(c, target) for c in pkg) if st == "ok"][:1])
        return H.result("ambiguous", "target_state_uncertain",
                        f"待核验字段 {target} 状态不能确认。", H.whole_card_ev(pkg))

    verdicts = []
    for main in occluded:
        supplements = [c for c in pkg if c is not main]
        if not supplements:
            st, v, f, c = field_state(main, target)
            verdicts.append(H.result("reject", "occlusion_without_supplement",
                                     f"待核验字段 {target} 在主视图被可见遮挡物覆盖且未补图。",
                                     [H.field_ev(f, c)] if f else [H.line_ev(main, "主视图（字段被遮挡）")]))
            continue
        st_k, v_k, f_k, c_k = field_state(main, key)
        if st_k != "ok":
            verdicts.append(H.result("ambiguous", "main_key_unreadable",
                                     f"主视图关联键 {key} 不可读，无法核对补图是否同一标签。",
                                     H.whole_card_ev(cards)))
            continue
        for s in supplements:
            st_s, v_s, f_s, c_s = field_state(s, target)
            st_sk, v_sk, f_sk, c_sk = field_state(s, key)
            if st_sk == "ok" and not caps.code_equal(v_sk, v_k):
                verdicts.append(H.result("reject", "supplement_other_tag",
                                         f"补图{key} {v_sk} 与主视图 {v_k} 不同，补图明确属于其他标签。",
                                         [H.field_ev(f_sk, c_sk)]))
            elif st_s == "ok" and st_sk == "ok":
                verdicts.append(H.result("pass", "occlusion_supplemented",
                                         f"同一字段 {target}（{key} {v_sk}）已提供无遮挡补充视图。",
                                         [H.field_ev(f_s, c_s), H.field_ev(f_sk, c_sk)]))
            else:
                verdicts.append(H.result("ambiguous", "supplement_identity_uncertain",
                                         "补图是否同一字段不能确认（关联键不全）。",
                                         H.whole_card_ev(cards)))
            break
    # 优先级：reject > ambiguous > pass（同号冲突优先级语义与总则一致）
    for code in ("reject", "ambiguous", "pass"):
        for v in verdicts:
            if v["label"] == code:
                return v
    return verdicts[0]


def r006(task, spec, cards):
    H.check_download_failed(cards)
    labels = H.labels_of(cards, include_voided=True)
    has_variable = any(caps.text_equal(f.get("name", ""), n)
                       for lb, _ in labels for f in lb.get("fields", [])
                       for n in ("批次号", "序列号"))
    if not has_variable:
        for c in cards:
            if c.get("status") == "ok":
                for t in c.get("text_lines", []):
                    if "批次" in t.get("text", "") or "序列" in t.get("text", ""):
                        has_variable = True
    if not has_variable:
        return H.not_applicable("材料未含批次号或序列号，本条不触发。")
    src_types = []
    for c in cards:
        if c.get("status") != "ok":
            continue
        for lb in c.get("labels", []):
            if any(caps.text_equal(f.get("name", ""), n) for f in lb.get("fields", [])
                   for n in ("批次号", "序列号")):
                src_types.append(c.get("source_type"))
    if not src_types:
        src_types = [c.get("source_type") for c in cards if c.get("status") == "ok"]
    if any(t is None for t in src_types):
        return H.result("ambiguous", "source_type_unknown", "文件来源类型未知。", H.whole_card_ev(cards))
    if all(t in ("design", "render") for t in src_types):
        return H.result("reject", "design_render_only",
                        "批次号/序列号只能由实拍图作为证据，材料仅包含设计稿或渲染图。",
                        H.whole_card_ev(cards))
    return H.result("pass", "photo_evidence_present", "批次号/序列号由实拍图作为证据。",
                    H.whole_card_ev(cards))


# ---------------- F04 ----------------

def r019(task, spec, cards):
    H.check_download_failed(cards)
    front_submitted = any((v or {}).get("face_id") == "front" or
                          "front" in ((v or {}).get("faces_shown") or [])
                          for v, c in _pkg_views(cards))
    if not front_submitted and not any((v or {}).get("face_id") for v, c in _pkg_views(cards)):
        return H.result("ambiguous", "front_view_missing", "正面视图未提交，按证据不足处理。",
                        [], "unknown")
    labels = H.labels_of(cards)
    main_f = H.fields_named(labels, "主型号") or H.fields_named(labels, "型号")
    if not main_f:
        return H.result("ambiguous", "main_model_missing", "未见主型号标签。", [], "unknown")
    f, c = main_f[0]
    view = c.get("view") or {}
    face = view.get("face_id") or (view.get("faces_shown") or [None])[0]
    if face == "front":
        return H.result("pass", "model_on_front", "主型号标签位于包装正面。", [H.field_ev(f, c)])
    if face in ("back", "side", "left", "right", "top", "bottom"):
        return H.result("reject", "model_not_on_front",
                        f"主型号标签仅出现在 {face} 面，不满足要求。", [H.field_ev(f, c)])
    return H.result("ambiguous", "model_face_uncertain", "无法确认主型号标签所在面。",
                    [H.field_ev(f, c)])


def r020(task, spec, cards):
    H.check_download_failed(cards)
    labels = H.labels_of(cards, include_voided=True)
    sers = [(f, c) for f, c in [(f, c) for lb, c in labels for f in lb.get("fields", [])
                                if caps.text_equal(f.get("name", ""), "序列号")]]
    if not sers:
        # 扩展到全部材料（含商品本体角色）
        sers = [(f, c) for c in H.cards_of(cards, None) for lb in c.get("labels", [])
                for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "序列号")]
    if not sers:
        return H.result("ambiguous", "serial_field_missing", "未见序列号字段。", [], "unknown")
    f, c = sers[0]
    role = c.get("role")
    if role in H.PRODUCT_ROLES:
        return H.result("pass", "serial_on_product", "序列号直接标记在商品本体上。", [H.field_ev(f, c)])
    if role in ("package_photos", "tag_photos", "manual_pages", "instruction_sheets"):
        return H.result("reject", "serial_not_on_product",
                        f"序列号位于{role}，未直接标记或固定在商品本体上。", [H.field_ev(f, c)])
    return H.result("ambiguous", "serial_location_uncertain", "无法确认序列号所在载体。",
                    [H.field_ev(f, c)])


def r021(task, spec, cards):
    H.check_download_failed(cards)
    pkg_cards = H.cards_of(cards, H.PKG_ROLES)
    if not pkg_cards:
        return H.result("ambiguous", "no_package_material", "未提交包装材料。", [], "unknown")
    labels = H.labels_of(cards)
    same = [(lb, c) for lb, c in labels
            if H.fields_named([(lb, c)], "型号") and H.fields_named([(lb, c)], "材料编号")]
    if len(same) > 1:
        # 多个同标签候选：取第一个可判定的
        pass
    if same:
        lb, c = same[0]
        if lb.get("boundary_uncertain"):
            return H.result("ambiguous", "label_boundary_uncertain",
                            "无法确认型号与材料编号是否位于同一张具有可辨认边界的标签。",
                            H.whole_card_ev(cards))
        m = H.fields_named([(lb, c)], "型号")[0]
        n = H.fields_named([(lb, c)], "材料编号")[0]
        return H.result("pass", "same_label", "型号与材料编号位于同一张具有可辨认边界的标签。",
                        [H.field_ev(*m), H.field_ev(*n)])
    m_ok = H.fields_named(labels, "型号")
    n_ok = H.fields_named(labels, "材料编号")
    if m_ok and n_ok:
        return H.result("reject", "split_labels",
                        "型号与材料编号分散在两张标签上，即使同框也不满足要求。",
                        [H.field_ev(*m_ok[0]), H.field_ev(*n_ok[0])])
    if m_ok or n_ok:
        missing_name = "材料编号" if m_ok else "型号"
        return H.result("reject", f"{missing_name}_missing",
                        f"完整清晰标签上没有{missing_name}字段。",
                        [H.field_ev(*(m_ok or n_ok)[0])] if (m_ok or n_ok) else H.whole_card_ev(cards))
    return H.result("ambiguous", "fields_missing", "未见型号与材料编号字段。", [], "unknown")


def r022(task, spec, cards):
    H.check_download_failed(cards)
    edge = H.md(task).get("package_longest_edge_mm")
    if edge is None:
        return H.result("ambiguous", "package_size_unknown",
                        "包装最长边申报值缺失，不从照片估计。", [], "unknown")
    labels = H.labels_of(cards)
    nums = H.fields_named(labels, "材料编号")
    if not nums:
        return H.not_applicable("未见材料编号字段，本条不触发。")
    f, c = nums[0]
    lb = None
    for l, cc in labels:
        if f in l.get("fields", []):
            lb = l
            break
    carrier = (lb or {}).get("carrier")
    if edge >= 80:
        if carrier == "tag":
            return H.result("reject", "carrier_violation",
                            f"包装最长边 {edge}mm 大于或等于 80，材料编号须在外包装。",
                            [H.field_ev(f, c)])
        if carrier is None:
            return H.result("ambiguous", "carrier_uncertain", "无法确认材料编号载体位置。",
                            [H.field_ev(f, c)])
        return H.result("pass", "carrier_ok", f"{edge}mm ≥ 80，材料编号位于外包装。", [H.field_ev(f, c)])
    if carrier == "tag" and (lb or {}).get("connected") is False:
        return H.result("reject", "tag_not_fixed", "附签未固定在包装上。", [H.field_ev(f, c)])
    return H.result("pass", "carrier_ok", f"{edge}mm < 80，材料编号可位于固定附签或外包装。",
                    [H.field_ev(f, c)])


def r023(task, spec, cards):
    H.check_download_failed(cards)
    cuts = H.md(task).get("opening_cut_lines") or []
    if not cuts:
        return H.not_applicable("任务未标明开封切线，本条不触发。")
    labels = H.labels_of(cards)
    targets = [(lb, c) for lb, c in labels
               if H.fields_named([(lb, c)], "型号") and H.fields_named([(lb, c)], "材料编号")]
    if not targets:
        return H.result("ambiguous", "target_label_missing", "未见同时承载型号与材料编号的标签。",
                        [], "unknown")
    lb, c = targets[0]
    crossed, unverifiable = [], []
    for cut in cuts:
        seg = cut if isinstance(cut, dict) else {}
        pts = seg.get("points") or seg.get("endpoints") or []
        if seg.get("material_id") and seg["material_id"] != c.get("material_id"):
            continue
        for name in ("型号", "材料编号"):
            fs = H.fields_named([(lb, c)], name)
            if not fs or not fs[0][0].get("bbox") or len(pts) < 2:
                unverifiable.append(name)
                continue
            if _segment_crosses_bbox(pts, fs[0][0]["bbox"]):
                crossed.append(name)
    if crossed:
        return H.result("reject", "cut_line_crosses_field",
                        "开封切线穿过了字段：" + "、".join(sorted(set(crossed))) + "（只穿空白边缘可接受）。",
                        H.whole_card_ev(cards))
    if unverifiable:
        return H.result("ambiguous", "cut_relation_unverifiable",
                        "无法核对切线与字段区域的相交关系。", H.whole_card_ev(cards))
    return H.result("pass", "no_cut_on_fields", "切线未穿过型号与材料编号字段。", H.whole_card_ev(cards))


def _segment_crosses_bbox(pts, bbox):
    """线段与轴对齐矩形相交（粗几何：线段两端点连线穿过矩形内部）。"""
    (x1, y1), (x2, y2) = pts[0], pts[1]
    bx1, by1, bx2, by2 = bbox
    # 采样线段中点集，任一落入矩形内部即视为穿过
    for i in range(21):
        t = i / 20
        x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        if bx1 < x < bx2 and by1 < y < by2:
            return True
    return False


def r024(task, spec, cards):
    H.check_download_failed(cards)
    views = _pkg_views(cards)
    standard = [(v, c) for v, c in views if (v or {}).get("is_standard_front_view") is True]
    if not standard:
        if views and all((v or {}).get("is_standard_front_view") is False for v, c in views):
            return H.result("ambiguous", "not_standard_view", "非标准正视图不足以判定比例。",
                            H.whole_card_ev(cards))
        return H.result("ambiguous", "standard_view_missing", "未见指定标准正视图。", [], "unknown")
    v, c = standard[0]
    logos = [s for s in c.get("shapes", []) if s.get("kind") in ("logo", "practice_mark", "mark")]
    if not logos:
        return H.not_applicable("未见练习标志，本条不触发。")
    b = logos[0].get("bbox")
    if not b:
        return H.result("ambiguous", "logo_position_unverifiable", "无法确定标志中心点位置。",
                        H.whole_card_ev(cards))
    cy = (b[1] + b[3]) / 2
    if cy <= 0.5 + 1e-9:
        return H.result("pass", "logo_upper_half", "练习标志中心点位于展示面上半区（水平中线允许）。",
                        [H.line_ev(c, "练习标志位于上半区", b)])
    return H.result("reject", "logo_not_upper_half", "练习标志中心点不在展示面上半区。",
                    [H.line_ev(c, "练习标志位于下半区", b)])


# ---------------- F05 ----------------

def _shapes(cards, roles=H.PKG_ROLES):
    return [(s, c) for c in H.cards_of(cards, roles) for s in c.get("shapes", [])]


def r025(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.scenario(task).get("declared_mark_type") or H.md(task).get("declared_mark_type")
    if not declared:
        return H.result("ambiguous", "mark_declaration_missing", "未申报是否使用圆标。", [], "unknown")
    if not caps.text_equal(str(declared), "圆标"):
        return H.not_applicable(f"申报标志类型为 {declared}，非圆标，本条不触发。")
    circles = [(s, c) for s, c in _shapes(cards) if s.get("kind") == "circle"]
    if not circles:
        return H.result("reject", "hollow_circle_missing", "申报使用圆标但包装未展示闭合空心圆。",
                        H.whole_card_ev(cards))
    for s, c in circles:
        if s.get("occluded"):
            return H.result("ambiguous", "circle_occluded", "遮挡导致无法确认空心圆结构。",
                            H.whole_card_ev(cards))
        if s.get("closed") is not True:
            return H.result("reject", "circle_not_closed", "圆弧明显未闭合，不符合。", H.whole_card_ev(cards))
        if s.get("filled") is True:
            return H.result("reject", "circle_solid", "圆为实心，不符合。", H.whole_card_ev(cards))
        if s.get("text_inside"):
            return H.result("reject", "circle_text_inside", "圆内含文字，不符合。", H.whole_card_ev(cards))
        return H.result("pass", "hollow_circle_ok", "展示一个闭合空心圆且圆内无文字。",
                        [H.line_ev(c, "闭合空心圆标志", s.get("bbox"))])
    return H.result("ambiguous", "circle_uncertain", "无法确认空心圆结构。", H.whole_card_ev(cards))


def r026(task, spec, cards):
    H.check_download_failed(cards)
    shapes = _shapes(cards)
    triangles = [(s, c) for s, c in shapes if s.get("kind") == "triangle"]
    if not triangles:
        tri_like = [(s, c) for s, c in shapes if s.get("kind") in ("tri_point", "tri_point_mark", "三角点标")]
        triangles = tri_like
    dots = [(s, c) for s, c in shapes
            if s.get("kind") in ("dot",) and (s.get("filled") is None or s.get("filled") is True)]
    if not triangles and not dots:
        return H.result("reject", "mark_missing", "未见三角点标结构。", H.whole_card_ev(cards))
    if not triangles:
        return H.result("reject", "frame_missing", "缺少闭合三角形边框。", H.whole_card_ev(cards))
    tri, tri_c = triangles[0]
    if tri.get("closed") is False:
        return H.result("reject", "frame_not_closed", "三角形边框未闭合。", H.whole_card_ev(cards))
    if not dots:
        return H.result("reject", "dot_missing", "框内缺少实心点。", H.whole_card_ev(cards))
    if len(dots) != 1:
        return H.result("reject", "dot_count", "框内不是一个点（存在多个点）。", H.whole_card_ev(cards))
    dot, dot_c = dots[0]
    tb = tri.get("bbox")
    db = dot.get("bbox")
    if tb and db:
        dcx, dcy = (db[0] + db[2]) / 2, (db[1] + db[3]) / 2
        if not (tb[0] < dcx < tb[2] and tb[1] < dcy < tb[3]):
            return H.result("reject", "dot_outside_frame", "点在框外。", H.whole_card_ev(cards))
    else:
        return H.result("ambiguous", "dot_position_uncertain", "无法确认点与边框的位置关系。",
                        H.whole_card_ev(cards))
    return H.result("pass", "tri_dot_ok", "三角点标结构完整：闭合边框且框内恰一个实心点。",
                    [H.line_ev(tri_c, "三角点标（闭合边框+框内一个实心点）", tb)])


def r027(task, spec, cards):
    H.check_download_failed(cards)
    shapes = _shapes(cards)
    circles = [(s, c) for s, c in shapes if s.get("kind") == "circle"]
    squares = [(s, c) for s, c in shapes if s.get("kind") == "square"]
    if not circles or not squares:
        return H.result("reject", "pair_missing", "指定正视图中未同时出现圆标与方标。",
                        H.whole_card_ev(cards))
    cb, sb = circles[0][0].get("bbox"), squares[0][0].get("bbox")
    if not cb or not sb:
        return H.result("ambiguous", "positions_unverifiable", "无法确定圆标与方标中心位置。",
                        H.whole_card_ev(cards))
    ccx, scx = (cb[0] + cb[2]) / 2, (sb[0] + sb[2]) / 2
    ccy, scy = (cb[1] + cb[3]) / 2, (sb[1] + sb[3]) / 2
    if abs(ccx - scx) < 1e-9 and abs(ccy - scy) >= 1e-9:
        return H.result("reject", "vertical_alignment", "上下排列但横坐标相同，不符合。",
                        H.whole_card_ev(cards))
    if ccx < scx:
        return H.result("pass", "circle_left_of_square", "圆标中心位于方标中心左侧。",
                        [H.line_ev(circles[0][1], "圆标与方标位置", cb)])
    return H.result("reject", "circle_not_left", "圆标中心不在方标中心左侧。", H.whole_card_ev(cards))


def r028(task, spec, cards):
    H.check_download_failed(cards)
    declared = (H.scenario(task).get("declared_color_version")
                or H.md(task).get("declared_color_version"))
    if not declared:
        return H.result("ambiguous", "color_version_missing", "未申报颜色版本。", [], "unknown")
    declared = caps.nfkc_strip(str(declared))
    if caps.nfkc_strip(H.md(task).get("image_color_mode", "")) == "grayscale":
        return H.result("ambiguous", "grayscale_image", "黑白照片无法判断颜色。", [], "unknown")
    color = "blue" if "蓝" in declared else ("yellow" if "黄" in declared else None)
    if color is None:
        return H.result("ambiguous", "color_version_unknown", f"颜色版本 {declared} 不在已知口径。", [], "unknown")
    dots = [s for s, c in _shapes(cards) if s.get("kind") == "dot"]
    if not any(s.get("color") == color for s in dots):
        has_uncertain = any(s.get("color") is None for s in dots) or not dots
        if has_uncertain:
            return H.result("ambiguous", "dot_color_uncertain", "无法确认标识区是否包含要求的颜色圆点。",
                            H.whole_card_ev(cards))
        return H.result("reject", "dot_color_mismatch", f"标识区未见{color}色圆点。",
                        H.whole_card_ev(cards))
    s = next(s for s in dots if s.get("color") == color)
    c = next(c for s2, c in _shapes(cards) if s2 is s)
    return H.result("pass", "dot_color_match", f"标识区包含{color}色圆点。", [H.line_ev(c, f"{color}色圆点", s.get("bbox"))])


def r029(task, spec, cards):
    H.check_download_failed(cards)
    front_views = [(v, c) for v, c in _pkg_views(cards)
                   if (v or {}).get("is_standard_front_view") is True
                   or "front" in ((v or {}).get("faces_shown") or [])]
    if not front_views:
        return H.result("ambiguous", "front_not_fully_shown", "主面未完整展示，不能认定数量满足。",
                        [], "unknown")
    stars = [s for v, c in front_views for s in c.get("shapes", [])
             if s.get("kind") == "star" and s.get("filled") is not False]
    n = len(stars)
    if n == 3:
        return H.result("pass", "star_count_ok", "正面恰好出现三个未作废的实心星形。",
                        H.whole_card_ev(cards))
    return H.result("reject", "star_count", f"正面实心星形数量为 {n}，不是恰好三个。",
                    H.whole_card_ev(cards))


def r030(task, spec, cards):
    H.check_download_failed(cards)
    standard = [(v, c) for v, c in _pkg_views(cards) if (v or {}).get("is_standard_front_view") is True]
    if not standard:
        return H.result("ambiguous", "not_standard_view", "非标准正视图或透视遮挡影响测量。",
                        [], "unknown")
    v, c = standard[0]
    logos = [s for s in c.get("shapes", []) if s.get("kind") in ("logo", "practice_mark", "mark")]
    model_fields = H.fields_named(H.labels_of([c]), "型号")
    if not logos or not model_fields:
        return H.result("ambiguous", "height_unmeasurable", "无法取得标志或型号文字的测量区域。",
                        [], "unknown")
    lb = logos[0].get("bbox")
    fb = model_fields[0][0].get("bbox")
    if not lb or not fb:
        return H.result("ambiguous", "height_unmeasurable", "标志或文字区域不可测量。", [], "unknown")
    logo_h = lb[3] - lb[1]
    char_h = (fb[3] - fb[1]) / max(1, len(caps.nfkc_strip(model_fields[0][0].get("value", ""))))
    if logo_h >= 1.5 * char_h - 1e-9:
        return H.result("pass", "height_ok", "练习标志高度不小于型号文字字符高度的 1.5 倍（恰好允许）。",
                        [H.line_ev(c, "标志与型号文字高度", lb)])
    return H.result("reject", "height_insufficient", "练习标志高度不足型号文字字符高度的 1.5 倍。",
                    [H.line_ev(c, "标志与型号文字高度", lb)])
