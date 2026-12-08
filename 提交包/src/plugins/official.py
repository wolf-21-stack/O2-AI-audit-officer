"""正式评估插件（M7）：结论质量与证据核验。

两个插件与官方最小样例同构，签名 evaluate(inputs, outputs, references, context)，
按 1.3.1 插件输出契约返回 plugin_id/plugin_version/input_schema_version/metrics/
diagnostics/errors 六字段报告：

- quality.conclusion：基于 src/quality.py:metric（与组织方评分器同源的公开口径）
  输出全部核心指标与逐单元 outcome 诊断。references 为空列表时所有指标置
  null 并在 errors 中给出原因——0/0 未定义，不得填 0 或 1；references 非法
  （与 inputs 不匹配、重复等）同样置 null 并报 evaluation_input_invalid。
- quality.evidence：两层核验并分开报告——
  * 引用结构核验：材料存在、页码一致、bbox 合法、fact 非空、去重、必证
    视觉证据（复用 contracts.prediction_errors / contracts.bbox_ok /
    contracts.visual_evidence_required，结论以契约问题码为准）；
  * 内容支持初判：fact 与该材料"任务可见文本"（references 公开标签里的
    visible_facts）做逐字锚定；可见文本不可得时置 grounded=null，绝不因
    材料存在就置 true，也不对视觉真值做断言。

约定：四参只读（plugin_runner 在独立进程中检测变异）；metrics 取值为有限
数值或 null；本模块不读写任何磁盘文件，不接触隐藏真值，references 仅在
评测进程内使用。注册表 MANIFEST 供调用方按 plugin_id 装配与禁用插件。
"""
import json

from contracts import (
    ContractError,
    bbox_ok,
    input_errors,
    integer,
    nonempty,
    prediction_errors,
    visual_evidence_required,
)
from quality import metric

PLUGIN_VERSION = "1.0.0"
INPUT_SCHEMA_VERSION = "1.3.1"
PLUGIN_ID_CONCLUSION = "quality.conclusion"
PLUGIN_ID_EVIDENCE = "quality.evidence"

# 结论插件暴露的全部指标（与 quality.metric 返回键一一对应；比率为有限数值或 null）
CONCLUSION_METRIC_KEYS = (
    "all", "correct", "label_only_correct", "applicability_correct",
    "binary_correct", "binary_truth",
    "pass", "reject", "ambiguous", "error", "invalid", "missing",
    "extraneous", "unidentified_invalid_records",
    "accuracy", "label_only_accuracy", "applicability_accuracy",
    "machine_review_rate", "machine_accuracy", "correct_decisive_coverage", "quality",
)

# 证据插件指标（全部为有限整数）
EVIDENCE_METRIC_KEYS = (
    "evaluated_output_count", "valid_evidence_unit_count", "units_missing_evidence",
    "units_with_invalid_reference", "invalid_reference_count", "invalid_bbox_count",
    "blank_fact_count", "duplicate_evidence_count", "evidence_item_count",
    "required_visual_evidence_units",
    "grounded_true_count", "grounded_false_count", "grounded_unknown_count",
)

MANIFEST = (
    {
        "plugin_id": PLUGIN_ID_CONCLUSION,
        "plugin_version": PLUGIN_VERSION,
        "input_schema_version": INPUT_SCHEMA_VERSION,
        "entrypoint": "plugins.official:conclusion",
        "summary": "结论质量：官方口径全指标 + 逐单元 outcome 诊断",
    },
    {
        "plugin_id": PLUGIN_ID_EVIDENCE,
        "plugin_version": PLUGIN_VERSION,
        "input_schema_version": INPUT_SCHEMA_VERSION,
        "entrypoint": "plugins.official:evidence",
        "summary": "证据核验：引用结构 + 内容支持初判（grounded 不可得置 null）",
    },
)


def _report(plugin_id, metrics, diagnostics, errors):
    return {
        "plugin_id": plugin_id,
        "plugin_version": PLUGIN_VERSION,
        "input_schema_version": INPUT_SCHEMA_VERSION,
        "metrics": metrics,
        "diagnostics": diagnostics,
        "errors": errors,
    }


def _records(value):
    return value if isinstance(value, list) else []


def conclusion(inputs, outputs, references, context):
    """结论质量评估：A/U/Q 全指标 + 逐单元诊断；空/非法 references 全 null 并给原因。"""
    refs = _records(references)
    if not refs:
        return _report(
            PLUGIN_ID_CONCLUSION,
            {key: None for key in CONCLUSION_METRIC_KEYS},
            [],
            [{
                "code": "empty_reference_set",
                "detail": "references 为空列表：accuracy/machine_review_rate/machine_accuracy 等"
                          "均为 0/0 未定义，全部指标置 null（不填 0 或 1）",
            }],
        )
    try:
        m = metric(refs, _records(outputs), inputs)
    except ContractError as exc:
        return _report(
            PLUGIN_ID_CONCLUSION,
            {key: None for key in CONCLUSION_METRIC_KEYS},
            [],
            [{"code": "evaluation_input_invalid", "detail": str(exc)}],
        )
    diagnostics = _conclusion_diagnostics(m, refs, _records(outputs))
    return _report(
        PLUGIN_ID_CONCLUSION,
        {key: m[key] for key in CONCLUSION_METRIC_KEYS},
        diagnostics,
        [],
    )


def _conclusion_diagnostics(m, refs, outputs):
    """逐单元 outcome：单元、结论、问题码、真值/预测标签与执行状态，可回查。"""
    by_uid = {}
    for row in outputs:
        if isinstance(row, dict) and isinstance(row.get("audit_unit_id"), str):
            by_uid.setdefault(row["audit_unit_id"], []).append(row)
    ref_labels = {
        ref["audit_unit_id"]: ref.get("label")
        for ref in refs
        if isinstance(ref, dict) and isinstance(ref.get("audit_unit_id"), str)
    }
    diagnostics = []
    for uid in sorted(m["outcomes"]):
        rows = by_uid.get(uid) or [{}]
        head = rows[0] if isinstance(rows[0], dict) else {}
        diagnostics.append({
            "audit_unit_id": uid,
            "outcome": m["outcomes"][uid],
            "issues": m["issues"].get(uid, []),
            "reference_label": ref_labels.get(uid),
            "predicted_label": head.get("label"),
            "predicted_applicability": head.get("applicability"),
            "execution_status": head.get("execution_status"),
            "error_code": head.get("error_code"),
        })
    return diagnostics


def evidence(inputs, outputs, references, context):
    """证据核验：引用结构（契约口径）与内容支持初判分开报告。"""
    tasks = {}
    for task in _records(inputs):
        if isinstance(task, dict) and isinstance(task.get("audit_unit_id"), str):
            tasks[task["audit_unit_id"]] = task
    texts = _visible_texts(references)
    counters = dict.fromkeys(EVIDENCE_METRIC_KEYS, 0)
    diagnostics = []
    for row in _records(outputs):
        diagnostics.append(_evidence_row(row, tasks, texts, counters))
    return _report(PLUGIN_ID_EVIDENCE, counters, diagnostics, [])


def _visible_texts(references):
    """从公开 references 提取 (audit_unit_id, material_id, page_index) -> 可见文本列表。

    仅当某材料页存在非空可见文本时才建立键；键缺失即"任务可见文本不可得"，
    对应证据项的 grounded 必须置 null（不硬填 true/false）。
    """
    buckets = {}
    for ref in _records(references):
        if not isinstance(ref, dict) or not isinstance(ref.get("audit_unit_id"), str):
            continue
        uid = ref["audit_unit_id"]
        entries = ref.get("evidence")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            facts = entry.get("visible_facts")
            if not isinstance(facts, list):
                continue
            bucket = buckets.setdefault(
                (uid, entry.get("material_id"), entry.get("page_index")), [])
            for fact in facts:
                if (isinstance(fact, dict) and isinstance(fact.get("text"), str)
                        and fact["text"].strip()):
                    bucket.append(fact["text"])
    return {key: value for key, value in buckets.items() if value}


def _unit_diag(uid, issues, required, missing, reference_ok, items):
    return {
        "audit_unit_id": uid,
        "structure_issues": issues,
        "required_visual_evidence": required,
        "missing_required_evidence": missing,
        "reference_ok": reference_ok,
        "content_grounded": None,
        "evidence_items": items,
    }


def _evidence_row(row, tasks, texts, counters):
    counters["evaluated_output_count"] += 1
    if not isinstance(row, dict) or not isinstance(row.get("audit_unit_id"), str):
        return _unit_diag(None, ["prediction_not_object"], None, None, None, [])
    uid = row["audit_unit_id"]
    task = tasks.get(uid)
    if task is None:
        return _unit_diag(uid, ["output_task_not_in_input"], None, None, None, [])
    if input_errors(task):
        return _unit_diag(uid, ["input_task_invalid"], None, None, None, [])

    structure_issues = prediction_errors(row, task)
    applicability = row.get("applicability")
    required = (visual_evidence_required(task, applicability)
                if isinstance(applicability, str) else None)
    if required:
        counters["required_visual_evidence_units"] += 1

    items = []
    raw_items = row.get("evidence")
    if isinstance(raw_items, list):
        pages = {(m["material_id"], m["page_index"]) for m in task["materials"]}
        material_ids = {m["material_id"] for m in task["materials"]}
        seen = set()
        for raw in raw_items:
            items.append(_evidence_item(uid, raw, pages, material_ids, seen, texts, counters))

    grounded_flags = [item["grounded"] for item in items]
    if not grounded_flags or any(g is False for g in grounded_flags):
        content_grounded = False if grounded_flags else None
    elif all(g is True for g in grounded_flags):
        content_grounded = True
    else:
        content_grounded = None
    reference_ok = None
    if items:
        reference_ok = all(item["reference_ok"] is True for item in items)
    missing_required = "required_visual_evidence_missing" in structure_issues
    if not structure_issues:
        counters["valid_evidence_unit_count"] += 1
    if missing_required:
        counters["units_missing_evidence"] += 1
    if any(item["reference_ok"] is False for item in items):
        counters["units_with_invalid_reference"] += 1
    return {
        "audit_unit_id": uid,
        "structure_issues": structure_issues,
        "required_visual_evidence": required,
        "missing_required_evidence": missing_required,
        "reference_ok": reference_ok,
        "content_grounded": content_grounded,
        "evidence_items": items,
    }


def _evidence_item(uid, item, pages, material_ids, seen, texts, counters):
    """单个证据项：引用核验（材料/页码）、bbox/fact 结构核验、内容锚定初判。

    检查顺序与 contracts.prediction_errors 一致；材料不存在与页码不一致分别
    报 evidence_material_not_in_input / evidence_page_not_in_input（契约层合并为
    evidence_material_page_not_in_input，行级 structure_issues 保留契约码）。
    """
    counters["evidence_item_count"] += 1
    issues = []
    reference_ok = None
    bbox_ok_flag = None
    fact_text = None
    if (not isinstance(item, dict)
            or not {"material_id", "page_index", "fact"} <= set(item)
            or set(item) - {"material_id", "page_index", "fact", "bbox", "rule_quote"}):
        issues.append("invalid_evidence_fields")
    else:
        material_id = item["material_id"]
        page_index = item["page_index"]
        if not nonempty(material_id, 128) or not integer(page_index):
            issues.append("invalid_evidence_identifier_or_page")
        elif material_id not in material_ids:
            issues.append("evidence_material_not_in_input")
            reference_ok = False
        elif (material_id, page_index) not in pages:
            issues.append("evidence_page_not_in_input")
            reference_ok = False
        else:
            reference_ok = True
        if nonempty(item["fact"]):
            fact_text = item["fact"]
        else:
            issues.append("blank_evidence_fact")
        if "rule_quote" in item and not nonempty(item["rule_quote"]):
            issues.append("blank_rule_quote")
        if "bbox" in item:
            bbox_ok_flag = bbox_ok(item["bbox"])
            if not bbox_ok_flag:
                issues.append("invalid_bbox")
        encoded = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if encoded in seen:
            issues.append("duplicate_evidence")
        else:
            seen.add(encoded)
    if not (isinstance(item, dict) and nonempty(item.get("fact"))):
        counters["blank_fact_count"] += 1
    if reference_ok is False:
        counters["invalid_reference_count"] += 1
    if bbox_ok_flag is False:
        counters["invalid_bbox_count"] += 1
    if "duplicate_evidence" in issues:
        counters["duplicate_evidence_count"] += 1

    # 内容支持初判：仅当引用有效且 fact 非空才尝试锚定；可见文本不可得 → null
    grounded = None
    matched = None
    if reference_ok is True and fact_text is not None:
        visible = texts.get((uid, item["material_id"], item["page_index"]))
        if visible is None:
            grounded = None  # 该材料页的任务可见文本不可得：不硬填 true/false
        else:
            fact_norm = fact_text.strip()
            for text in visible:
                text_norm = text.strip()
                if fact_norm and text_norm and (fact_norm in text_norm or text_norm in fact_norm):
                    matched = text
                    break
            grounded = matched is not None
    if grounded is True:
        counters["grounded_true_count"] += 1
    elif grounded is False:
        counters["grounded_false_count"] += 1
    else:
        counters["grounded_unknown_count"] += 1

    return {
        "material_id": item.get("material_id") if isinstance(item, dict) else None,
        "page_index": item.get("page_index") if isinstance(item, dict) else None,
        "reference_ok": reference_ok,
        "bbox_ok": bbox_ok_flag,
        "issues": issues,
        "grounded": grounded,
        "matched_visible_text": matched,
    }
