"""B001 复合规则裁决（F000 族）。

规则结构（B001 3.0/3.1，阈值参数化）：
  前言 适用性：市场Q ∧ 类别桌面灯 ∧ 供电可充电（合取；已知假短路；缺→unknown/ambiguous）
  §1 包装标签须有"型号"（总则型号归一化匹配申报）与"材料编号"（QLAB-+6位数字）
  §2 两字段同一标签；包装最长边≥阈值→标签须在外包装；<阈值→可用固定附签但须同框显示连接
  §3 证明文件四字段；编号与包装/合格附签一致；覆盖型号含申报型号（无通配符）
  §4 日期合法、起始≤截止、审核日在闭区间内；不可读日期→证据不足(ambiguous)
  §5 冲突条款（最优先）：同一包装多份未作废标签编号不同 / 未作废同号证明有效期不同→ambiguous；
      清晰"作废"条目不作有效证据
  §6 裁决顺序：冲突→已证实不满足(reject)→影响结论的未知(ambiguous)→全满足(pass)

边界口径（来自逐例讲解与规则口径补充）：
- 跨源编号不一致（包装≠证明）是 §3 违规→reject，不是 §5 冲突
- 字段缺失须"完整清晰的规定检查范围"确认；不可读(MASK)≠缺失
- 附签连接关系不确定→ambiguous；单独附签照不能确认符合
- 审核日=截止日→仍在有效期内（闭区间）
"""
from engine.applicability import eval_applicability
from engine.capabilities import caps
from engine.evaluator import EngineError

TAG = "tag"
PKG_ROLES = ("package_photos", "tag_photos")


def _labels(cards):
    """全部包装/附签卡的非作废标签，(label, card) 列表。"""
    out = []
    for c in cards:
        if c.get("status") != "ok" or c.get("role") not in PKG_ROLES:
            continue
        for lb in c.get("labels", []):
            if not lb.get("voided"):
                out.append((lb, c))
    return out


def _certs(cards):
    """全部证明文件卡的合并非作废条目，(label, card) 列表。

    同一张证书被合法感知器划成多个盒子（如编号框+效期框）时，逐盒检查会
    误报"缺少必需字段"。每卡字段合并为一个虚拟标签后再参与 §3/§5 判定；
    作废标签仍整体排除（作废语义不被合并稀释）。
    """
    out = []
    for c in cards:
        if c.get("status") != "ok" or c.get("role") != "certificate_pages":
            continue
        keep = [lb for lb in c.get("labels", []) if not lb.get("voided")]
        if not keep:
            continue
        if len(keep) == 1:
            out.append((keep[0], c))
            continue
        base = dict(keep[0])
        base["fields"] = [f for lb in keep for f in lb.get("fields", [])]
        base["bbox"] = next((lb.get("bbox") for lb in keep if lb.get("bbox")), None)
        out.append((base, c))
    return out


def _fields(label, name):
    return [f for f in label.get("fields", []) if caps.text_equal(f.get("name", ""), name)]


def _readable_value(label, name):
    """返回 (状态, 值, 字段)：found_missing | unreadable | ok。"""
    fs = _fields(label, name)
    if not fs:
        return "found_missing", None, None
    r = [f for f in fs if f.get("readable")]
    if r:
        return "ok", caps.nfkc_strip(r[0].get("value")), r[0]
    return "unreadable", None, fs[0]


def _ev(field, card, quote=None):
    fact = field.get("line") or f"{field.get('name')}:{field.get('value')}"
    if not caps.nfkc_strip(fact):
        fact = f"{field.get('name')}：(不可读)"
    e = {"material_id": card["material_id"], "page_index": card.get("page_index", 1), "fact": fact}
    if field.get("bbox"):
        e["bbox"] = list(field["bbox"])
    if quote:
        e["rule_quote"] = quote
    return e


def _all_fields(labels, name):
    return [f for lb, c in labels for f in lb.get("fields", [])
            if caps.text_equal(f.get("name", ""), name)]


def _valid_package_number(labels):
    for lb, c in labels:
        st, v, _ = _readable_value(lb, "材料编号")
        if st == "ok" and caps.qlab_format_ok(v):
            return v
    for lb, c in labels:
        st, v, _ = _readable_value(lb, "材料编号")
        if st == "ok":
            return v
    return None


def evaluate(task, spec, cards):
    md = task.get("metadata", {}) or {}
    thr = spec["params"]["carrier_threshold_mm"]
    declared_model = md.get("declared_model")
    edge = md.get("package_longest_edge_mm")
    review = caps.parse_date(task.get("review_date", ""))

    # ---- 0. 材料故障：下载失败 → 引擎级 error（不是 ambiguous） ----
    for c in cards:
        if c.get("status") == "download_failed":
            raise EngineError("download_failed", f"材料 {c['material_id']} 下载失败")

    # ---- 1. 适用性 ----
    app, missing = eval_applicability(task, spec)
    if app == "not_applicable":
        return {"label": "pass", "applicability": "not_applicable",
                "reason_code": "rule_not_applicable",
                "reason": "申报类别或供电方式明确不属于本规则适用范围，规则不施加约束。",
                "evidence": []}
    if app == "unknown":
        return {"label": "ambiguous", "applicability": "unknown",
                "reason_code": "applicability_unknown",
                "reason": "适用条件缺失：" + "、".join(missing) + "；不得依据图片猜测适用性。",
                "evidence": []}

    labels = _labels(cards)
    certs = _certs(cards)
    pkg_cards = [c for c in cards if c.get("role") in PKG_ROLES and c.get("status") == "ok"]
    cert_cards = [c for c in cards if c.get("role") == "certificate_pages" and c.get("status") == "ok"]

    violations, unknowns = [], []

    def V(code, reason, evidence):
        violations.append((code, reason, evidence))

    def U(code, reason, evidence):
        unknowns.append((code, reason, evidence))

    # ---- 2. §5 冲突条款（最高优先级）----
    pkg_nums = set()
    for lb, c in labels:
        st, v, _ = _readable_value(lb, "材料编号")
        if st == "ok":
            pkg_nums.add(v)
    if len(pkg_nums) > 1:
        evs = [_ev(f, c, "§5") for lb, c in labels for f in _fields(lb, "材料编号") if f.get("readable")]
        return _result("ambiguous", "material_conflict",
                       "同一包装的多份未作废标签存在不同的材料编号，视为材料冲突，不从冲突材料中任意选择一份。",
                       evs[:4])
    cert_periods = {}
    for lb, c in certs:
        st, v, _ = _readable_value(lb, "材料编号")
        st_s, v_s, _ = _readable_value(lb, "有效起始日")
        st_e, v_e, _ = _readable_value(lb, "有效截止日")
        if st == "ok" and st_s == "ok" and st_e == "ok":
            cert_periods.setdefault(v, set()).add((v_s, v_e))
    for v, periods in cert_periods.items():
        if len(periods) > 1:
            evs = [_ev(f, c, "§5") for lb, c in certs for f in lb.get("fields", []) if f.get("readable")]
            return _result("ambiguous", "material_conflict",
                           f"两份未作废的同号证明文件（材料编号 {v}）有效期不同，视为材料冲突。",
                           evs[:4])

    # ---- 3. 未提交关键材料（前言明示应提交）----
    if not pkg_cards and not any(c.get("status") == "download_failed" for c in cards):
        V("package_photo_missing", "规则要求提交包装实拍图，未提交包装或附签材料。", [])
    if not cert_cards and not any(c.get("status") == "download_failed" for c in cards):
        V("certificate_missing", "规则要求提交一份关联证明文件，未提交证明材料。", [])

    # ---- 4. §1/§2 字段与载体 ----
    same_label = None
    for lb, c in labels:
        if _fields(lb, "型号") and _fields(lb, "材料编号"):
            same_label = (lb, c)
            break
    if same_label is None and pkg_cards:
        m_fields = _all_fields(labels, "型号")
        n_fields = _all_fields(labels, "材料编号")
        m_readable = [f for f in m_fields if f.get("readable")]
        n_readable = [f for f in n_fields if f.get("readable")]
        if not m_fields and not n_fields:
            V("model_field_missing", "完整清晰的标签规定检查范围内没有型号字段。", [])
        elif not m_fields:
            n_ev = ([_ev(n_readable[0], _card_of(labels, n_readable[0]), "§1")] if n_readable else [])
            V("model_field_missing", "完整清晰的标签规定检查范围内没有型号字段。",
              n_ev or _fallback_evidence(cards))
        elif not n_fields:
            V("number_field_missing", "完整清晰的标签规定检查范围内没有材料编号字段。", [])
        elif m_readable and n_readable:
            V("fields_not_same_label", "型号与材料编号出现在不同的标签上，未处于同一张标签。",
              [_ev(m_readable[0], _card_of(labels, m_readable[0]), "§2"),
               _ev(n_readable[0], _card_of(labels, n_readable[0]), "§2")])
        else:
            U("same_label_uncertain", "无法确认型号与材料编号是否位于同一标签。",
              _fallback_evidence(cards))

    if same_label is not None:
        lb, c = same_label
        st_m, v_m, f_m = _readable_value(lb, "型号")
        st_n, v_n, f_n = _readable_value(lb, "材料编号")
        if st_m == "unreadable":
            U("model_unreadable", "包装标签型号区域不可读，不能用申报型号补图像中不可读的事实。",
              [_ev(f_m, c, "§1")])
        elif st_m == "ok" and declared_model is not None and not caps.model_equal(v_m, declared_model):
            V("model_mismatch",
              f"包装型号 {v_m} 与申报型号 {declared_model} 不一致（按总则型号归一化比较）。",
              [_ev(f_m, c, "§1")])
        if st_n == "unreadable":
            U("number_unreadable", "材料编号区域不可读，不得猜测。", [_ev(f_n, c, "§1")])
        elif st_n == "ok" and not caps.qlab_format_ok(v_n):
            V("number_format", f"材料编号 {v_n} 不符合 QLAB- 后接 6 位十进制数字的形式。",
              [_ev(f_n, c, "§1")])
        # 载体（§2 第二句）：尺寸只读申报值
        if edge is None:
            U("package_size_unknown", "包装最长边申报值缺失，无法判定标签载体要求。", [])
        else:
            carrier = lb.get("carrier")
            if edge >= thr:
                if carrier == TAG:
                    V("carrier_violation",
                      f"包装最长边 {edge}mm 不小于 {thr}mm，标签应印制或粘贴在外包装上，不得仅用附签。",
                      [_ev(f_m or f_n, c, "§2")] if (f_m or f_n) else [])
                elif carrier is None:
                    U("carrier_uncertain", "无法确认标签载体是否为外包装。", [])
            else:
                if carrier == TAG and lb.get("connected") is not True:
                    U("tag_connection_unconfirmed",
                      "使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。",
                      [_ev(f_m or f_n, c, "§2")] if (f_m or f_n) else [])

    # ---- 5. §3/§4 证明文件 ----
    for lb, c in certs:
        st_num, v_num, f_num = _readable_value(lb, "材料编号")
        st_cov, v_cov, f_cov = _readable_value(lb, "覆盖型号")
        st_s, v_s, f_s = _readable_value(lb, "有效起始日")
        st_e, v_e, f_e = _readable_value(lb, "有效截止日")
        for name, st in (("材料编号", st_num), ("覆盖型号", st_cov),
                         ("有效起始日", st_s), ("有效截止日", st_e)):
            if st == "found_missing":
                V("cert_field_missing", f"证明文件缺少必需字段：{name}。",
                  ([_ev(f_num, c, "§3")] if f_num else []))
        if st_num == "unreadable":
            U("cert_number_unreadable", "证明文件材料编号不可读。", [_ev(f_num, c, "§3")])
        elif st_num == "ok":
            pkg_num = _valid_package_number(labels)
            if pkg_num is not None and not caps.code_equal(v_num, pkg_num):
                V("cross_source_mismatch",
                  f"证明文件材料编号 {v_num} 与包装标签编号 {pkg_num} 不一致。",
                  [_ev(f_num, c, "§3")])
        if st_cov == "unreadable":
            U("coverage_unreadable", "证明文件覆盖型号不可读。", [_ev(f_cov, c, "§3")])
        elif st_cov == "ok":
            models = [x.strip() for x in str(v_cov).replace("，", ",").replace(";", ",").split(",")
                      if x.strip()]
            if not models:
                V("coverage_empty", "覆盖型号为空。", [_ev(f_cov, c, "§3")])
            elif declared_model is not None and not any(caps.model_equal(m, declared_model) for m in models):
                V("coverage_mismatch",
                  f"覆盖型号 {v_cov} 未包含申报型号 {declared_model}，不接受通配符、系列简称或外观相似替代。",
                  [_ev(f_cov, c, "§3")])
        dates = {}
        for name, st, v, f in (("有效起始日", st_s, v_s, f_s), ("有效截止日", st_e, v_e, f_e)):
            if st == "unreadable":
                U("date_unreadable", f"证明文件{name}因图像质量无法读清，按证据不足处理。",
                  [_ev(f, c, "§4")])
            elif st == "ok":
                d = caps.parse_date(v)
                if d is None:
                    V("date_invalid", f"{name} {v} 不是合法公历日期。", [_ev(f, c, "§4")])
                else:
                    dates[name] = d
        if "有效起始日" in dates and "有效截止日" in dates:
            if dates["有效起始日"] > dates["有效截止日"]:
                V("date_order", "有效起始日晚于有效截止日。",
                  [_ev(f_s, c, "§4"), _ev(f_e, c, "§4")])
            elif review is not None and not (dates["有效起始日"] <= review <= dates["有效截止日"]):
                V("out_of_validity",
                  f"审核基准日期 {review.isoformat()} 不在有效期间内"
                  f"（{dates['有效起始日']} 至 {dates['有效截止日']}）。",
                  [_ev(f_s, c, "§4"), _ev(f_e, c, "§4")])

    # ---- 6. 裁决优先级：冲突(已返)→已证实不满足→影响结论的未知→全满足 ----
    if violations:
        code, reason, evs = violations[0]
        return _result("reject", code, reason, evs or _fallback_evidence(cards))
    if unknowns:
        code, reason, evs = unknowns[0]
        return _result("ambiguous", code, reason, evs or _fallback_evidence(cards))
    return _result("pass", "all_requirements_satisfied", "全部适用要求满足。",
                   _pass_evidence(labels, certs))


def _card_of(labels, field):
    for lb, c in labels:
        if field in lb.get("fields", []):
            return c
    raise KeyError("field not in labels")


def _result(label, code, reason, evidence):
    return {"label": label, "applicability": "applicable", "reason_code": code,
            "reason": reason, "evidence": evidence[:8]}


def _fallback_evidence(cards):
    for c in cards:
        if c.get("status") == "ok":
            return [{"material_id": c["material_id"], "page_index": c.get("page_index", 1),
                     "fact": "材料整体引用（无法给出更细区域定位，整页引用并说明定位限制）"}]
    return []


def _pass_evidence(labels, certs):
    out = []
    for lb, c in labels:
        for f in lb.get("fields", []):
            if f.get("readable") and caps.text_equal(f.get("name", ""), "型号"):
                out.append(_ev(f, c, "§1"))
            if f.get("readable") and caps.text_equal(f.get("name", ""), "材料编号"):
                out.append(_ev(f, c, "§1"))
    for lb, c in certs:
        for f in lb.get("fields", []):
            if f.get("readable"):
                out.append(_ev(f, c, "§3"))
    return out
