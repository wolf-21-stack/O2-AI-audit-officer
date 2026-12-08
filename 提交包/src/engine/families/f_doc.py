"""F08 证明文件结构与时效（R043—R048）。"""
import engine.helpers as H
from engine.capabilities import caps


def _certs(cards):
    return H.labels_of(cards, H.CERT_ROLES)


def _first_cert(cards):
    """证明首页（page_index 最小的证明卡），字段跨该卡全部非作废标签合并。

    合法感知器可能把一张证书划成多个盒子（编号框+效期框），只取 labels[0]
    会误报字段缺失；合并为虚拟标签后检索语义不变。
    """
    cert_cards = H.cards_of(cards, H.CERT_ROLES)
    if not cert_cards:
        return None, None
    first = min(cert_cards, key=lambda c: c.get("page_index", 1))
    labels = [lb for lb in first.get("labels", []) if not lb.get("voided")] or first.get("labels", [])
    if not labels:
        return None, first
    if len(labels) == 1:
        return labels[0], first
    merged = dict(labels[0])
    merged["fields"] = [f for lb in labels for f in lb.get("fields", [])]
    merged["bbox"] = next((lb.get("bbox") for lb in labels if lb.get("bbox")), None)
    return merged, first


def r043(task, spec, cards):
    H.check_download_failed(cards)
    lb, c = _first_cert(cards)
    if lb is None:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件首页。", [], "unknown")
    fs = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "材料编号")]
    if not fs:
        return H.result("reject", "cert_number_missing",
                        "证明首页没有非空材料编号字段（不能用文件名、二维码或页脚流水号替代）。",
                        [H.line_ev(c, "证明首页（整页引用）")])
    f = fs[0]
    if not f.get("readable") or not caps.nfkc_strip(f.get("value", "")):
        if not f.get("readable"):
            return H.result("ambiguous", "cert_number_unreadable", "证明首页材料编号不可读。",
                            [H.field_ev(f, c)])
        return H.result("reject", "cert_number_empty", "证明首页材料编号为空。", [H.field_ev(f, c)])
    return H.result("pass", "cert_number_present", "证明首页材料编号非空。", [H.field_ev(f, c)])


def _validity(lb, c):
    """返回 (status, start, end, evs)；status ∈ ok/invalid/unreadable/missing。"""
    s = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "有效起始日")]
    e = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "有效截止日")]
    if not s or not e:
        return "missing", None, None, []
    sf, ef = s[0], e[0]
    if not sf.get("readable") or not ef.get("readable"):
        return "unreadable", None, None, [H.field_ev(sf, c), H.field_ev(ef, c)]
    sd, ed = caps.parse_date(sf.get("value")), caps.parse_date(ef.get("value"))
    if sd is None or ed is None:
        bad = sf if sd is None else ef
        return "invalid", None, None, [H.field_ev(bad, c)]
    if sd > ed:
        return "invalid", None, None, [H.field_ev(sf, c), H.field_ev(ef, c)]
    return "ok", sd, ed, [H.field_ev(sf, c), H.field_ev(ef, c)]


def r044(task, spec, cards):
    H.check_download_failed(cards)
    lb, c = _first_cert(cards)
    if lb is None:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件。", [], "unknown")
    st, sd, ed, evs = _validity(lb, c)
    if st == "missing":
        return H.result("reject", "validity_dates_missing", "证明文件缺少有效起始日或有效截止日。",
                        [H.line_ev(c, "证明文件（整页引用）")])
    if st == "unreadable":
        return H.result("ambiguous", "validity_dates_unreadable", "有效期日期不可读。", evs)
    if st == "invalid":
        return H.result("reject", "validity_dates_invalid", "有效期日期非法或无序。", evs)
    r = caps.parse_date(task.get("review_date", ""))
    if r is None:
        return H.result("ambiguous", "review_date_invalid", "审核基准日期非法。", [], "unknown")
    if not (sd <= r <= ed):
        return H.result("reject", "review_out_of_validity",
                        f"审核基准日期 {r} 不在有效期 [{sd}, {ed}] 内（到期日当天仍满足）。",
                        evs)
    return H.result("pass", "validity_covers_review", "审核基准日期位于有效期内（含起止日）。", evs)


def r045(task, spec, cards):
    H.check_download_failed(cards)
    declared = H.md(task).get("declared_model")
    if declared is None:
        return H.result("ambiguous", "declared_model_missing", "申报型号缺失。", [], "unknown")
    lb, c = _first_cert(cards)
    if lb is None:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件。", [], "unknown")
    fs = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "覆盖型号")]
    if not fs:
        return H.result("reject", "coverage_missing", "证明文件没有覆盖型号字段。", [H.line_ev(c, "证明文件")])
    f = fs[0]
    if not f.get("readable"):
        return H.result("ambiguous", "coverage_unreadable", "覆盖型号不可读。", [H.field_ev(f, c)])
    v = caps.nfkc_strip(f.get("value", ""))
    models = [x.strip() for x in v.replace("，", ",").replace(";", ",").split(",") if x.strip()]
    if not models:
        return H.result("reject", "coverage_empty", "覆盖型号为空。", [H.field_ev(f, c)])
    if any(("*" in m or "全部型号" in m or "系列" in m) for m in models):
        return H.result("reject", "coverage_not_explicit",
                        "覆盖型号含通配符、系列名或全部型号，不满足逐项列出要求。", [H.field_ev(f, c)])
    if not any(caps.model_equal(m, declared) for m in models):
        return H.result("reject", "coverage_missing_declared",
                        f"覆盖型号 {v} 未包含申报型号 {declared}。", [H.field_ev(f, c)])
    return H.result("pass", "coverage_explicit", f"覆盖型号逐项列出且包含申报型号 {declared}。",
                    [H.field_ev(f, c)])


def r046(task, spec, cards):
    H.check_download_failed(cards)
    certs = _certs(cards)
    if not certs:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件。", [], "unknown")
    for lb, c in certs:
        if lb.get("voided"):
            return H.result("reject", "voided_cert", "证明文件出现清晰作废标记，不论有效期是否覆盖均判不符合。",
                            H.whole_card_ev(cards))
        if lb.get("voided_uncertain"):
            return H.result("ambiguous", "void_mark_uncertain", "无法确认是否为作废标记。",
                            H.whole_card_ev(cards))
    return H.result("pass", "no_void_mark", "证明文件未见作废标记。", H.whole_card_ev(cards))


def r047(task, spec, cards):
    H.check_download_failed(cards)
    required = H.md(task).get("required_document_version")
    if not required:
        return H.result("ambiguous", "required_version_missing", "未提供要求文件版本。", [], "unknown")
    lb, c = _first_cert(cards)
    if lb is None:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件。", [], "unknown")
    fs = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "版本")]
    if not fs:
        return H.result("reject", "version_field_missing", "证明文件没有版本字段。", [H.line_ev(c, "证明文件")])
    f = fs[0]
    if not f.get("readable"):
        return H.result("ambiguous", "version_unreadable", "证明文件版本不可读。", [H.field_ev(f, c)])
    v = caps.nfkc_strip(f.get("value", ""))
    if not caps.text_equal(v, caps.nfkc_strip(str(required))):
        return H.result("reject", "version_mismatch",
                        f"证明文件版本 {v} 与要求版本 {required} 不一致，版本高低不自动代表可替代。",
                        [H.field_ev(f, c)])
    return H.result("pass", "version_match", f"证明文件版本与要求一致（{v}）。", [H.field_ev(f, c)])


def r048(task, spec, cards):
    H.check_download_failed(cards)
    lb, c = _first_cert(cards)
    if lb is None:
        return H.result("ambiguous", "certificate_missing", "未提交证明文件。", [], "unknown")
    wd = H.md(task).get("withdrawal_date")
    issue_f = [f for f in lb.get("fields", []) if caps.text_equal(f.get("name", ""), "签发日")]
    issue = caps.parse_date(issue_f[0].get("value")) if issue_f and issue_f[0].get("readable") else None
    if wd:
        w = caps.parse_date(wd)
        if w is None:
            return H.result("ambiguous", "withdrawal_date_invalid", f"撤回日期 {wd} 非法。", [], "unknown")
        if issue is not None and w < issue:
            return H.result("ambiguous", "withdrawal_before_issue",
                            "撤回日合法但早于签发日，规则定义的时间矛盾，判 ambiguous。",
                            [H.field_ev(issue_f[0], c)] if issue_f else H.whole_card_ev(cards))
        r = caps.parse_date(task.get("review_date", ""))
        if r is None:
            return H.result("ambiguous", "review_date_invalid", "审核基准日期非法。", [], "unknown")
        if r >= w:
            return H.result("reject", "withdrawn", f"审核基准日期在撤回日 {w} 当天及之后，判不符合。",
                            H.whole_card_ev(cards))
    # 早于撤回日（或未提供撤回日）→ 按有效期判断
    st, sd, ed, evs = _validity(lb, c)
    if st == "missing":
        return H.result("reject", "validity_dates_missing", "证明文件缺少有效起始日或有效截止日。",
                        [H.line_ev(c, "证明文件")])
    if st == "unreadable":
        return H.result("ambiguous", "validity_dates_unreadable", "有效期日期不可读。", evs)
    if st == "invalid":
        return H.result("reject", "validity_dates_invalid", "有效期日期非法或无序。", evs)
    r = caps.parse_date(task.get("review_date", ""))
    if r is None:
        return H.result("ambiguous", "review_date_invalid", "审核基准日期非法。", [], "unknown")
    if not (sd <= r <= ed):
        return H.result("reject", "review_out_of_validity",
                        f"审核基准日期不在有效期 [{sd}, {ed}] 内。", evs)
    return H.result("pass", "valid_before_withdrawal", "审核基准日期早于撤回日且在有效期内。", evs)
