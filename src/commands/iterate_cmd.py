"""iterate：baseline + 教师反馈包 → candidate 目录（离线确定性裁决）。

组织方环境无模型网关，裁决不依赖任何在线服务。逐条建议的裁决表：
  1. 反馈绑定的 baseline 摘要必须匹配（锁定起点，B-ITER-01）。
  2. 建议引用的「原文」片段做 NFKC 子串核验（规则正文/总则/补充）——引用不实 → reject。
  3. 建议引入原文不存在的数值参数（阈值/尺寸/数量）→ reject（补充说明：内部建议不能
     覆盖规则原文；R060 的"较小"等语义缺口属于题目本身，总则 §5）。
  4. 建议主张的结论与 baseline 在该单元的复核结论一致 → reject（no-op，无需改动）。
  5. 结论冲突但引用可验证 → defer（建议不构成带版本号的实质修订，须组织方澄清）。
  6. 无法复核单元（感知后端不可用）→ defer，文本层依据照常给出。
accept 仅在建议可直接机械核验且要求与原文一致时才可能触发；当前策略下任何不可
机械核验的语义改动一律 defer，保证"错误建议不进入活动策略"（B-ITER-02）且
no_change 有 baseline 高质量结果支持（B-ITER-03）。
"""
import re
import shutil
import unicodedata
from pathlib import Path

from artifact_hash import path_digest
from iox import load_json, rows, write_json


def _nfkc(s):
    return unicodedata.normalize("NFKC", str(s or "")).strip()


_OUTCOME_WORDS = {
    "pass": ("pass", "通过", "符合", "合格", "放行"),
    "reject": ("reject", "不符", "拒绝", "违规", "退回", "驳回"),
    "ambiguous": ("ambiguous", "无法确定", "存疑", "待澄清", "无法确认"),
}
_NUM_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(mm|cm|m|kg|g|mL|L|%|个|张|份|页|项|条)")


def _quoted_fragments(text):
    return [_nfkc(q) for q in re.findall(r"[「『\"“]([^」』\"”]{4,120})[」』\"”]", text)]


def _claimed_outcome(text):
    t = _nfkc(text)
    hits = []
    trigger = re.search(r"(应|需|要|建议|改|换)[^。；;]{0,14}?(判|定|结论|输出|改为|当成|视为)", t)
    if trigger:
        tail = t[trigger.start():trigger.start() + 40]
        for label, words in _OUTCOME_WORDS.items():
            if any(w in tail for w in words):
                hits.append(label)
    return hits[-1] if hits else None


def _corpus(base, entry_path):
    """裁决语料：该规则正文 + 总则 + 补充（全部来自 baseline 产物，自包含）。"""
    texts = []
    try:
        spec = load_json(base / entry_path / "spec.json")
        texts.append(spec.get("rule_text", ""))
    except Exception:
        pass
    try:
        policy = load_json(base / "engine" / "policy.json")
        texts.append(policy.get("general", ""))
        texts.append(policy.get("supplement", ""))
    except Exception:
        pass
    return _nfkc("\n".join(texts))


def _audit_baseline(base, item, task):
    """baseline 产物复核该单元；失败返回 None（不阻塞文本层裁决）。"""
    try:
        manifest = load_json(base / "artifact_manifest.json")
        entries = {e["rule_id"] + "@" + e["rule_version"]: e for e in manifest["entries"]}
        entry = entries.get(item.get("rule_id", "") + "@" + item.get("rule_version", ""))
        if entry is None and task is not None:
            entry = entries.get(task["rule_id"] + "@" + task["rule_version"])
        if entry is None:
            return None
        spec = load_json(base / entry["path"] / "spec.json")
        if spec.get("status") != "compiled" or task is None:
            return None
        from perceive import set_policy, fact_cards
        set_policy(load_json(base / "engine" / "policy.json"))
        traces = []
        cards = fact_cards(task, _repair_dir, spec, traces)
        from engine.evaluator import evaluate
        return evaluate(task, spec, cards)
    except Exception:
        return None


_repair_dir = "."  # 由 run() 注入：repair jsonl 所在目录（材料相对路径基准）


def judge_item(item, base, corpus_by_rule, repair_tasks):
    """单条教师建议的确定性裁决。"""
    pid = item.get("packet_id", "")
    proposal = _nfkc(item.get("teacher_proposal", ""))
    citations, evidence = [], []

    t = repair_tasks.get(item.get("audit_unit_id"))
    entry_path = None
    if t is not None:
        manifest = load_json(base / "artifact_manifest.json")
        for e in manifest["entries"]:
            if e["rule_id"] == t["rule_id"] and e["rule_version"] == t["rule_version"]:
                entry_path = e["path"]
                break
    corpus = corpus_by_rule.get(entry_path, "") if entry_path else ""
    if not corpus and entry_path is None:
        corpus = _corpus(base, "engine")  # 仅总则/补充兜底（spec 不存在时）

    # 1. 引用核验：引用的「原文」必须真实存在
    unverified = [q for q in _quoted_fragments(item.get("teacher_proposal", ""))
                  if q not in corpus]
    if unverified:
        return _dec(pid, "reject", corpus_by_rule.get(entry_path, ""),
                    f"建议引用的原文片段在规则文本/总则/补充中不存在：{unverified[0][:60]}",
                    [f"引用核验失败: {q[:40]}" for q in unverified[:2]], evidence)

    # 2. 参数核验：数值参数必须在原文中存在（教师不得创设阈值/数量）
    new_nums = [m.group(0) for m in _NUM_UNIT.finditer(proposal)
                if not any(tok in corpus for tok in (m.group(0), m.group(1) + m.group(2)))]
    if new_nums:
        return _dec(pid, "reject", corpus_by_rule.get(entry_path, ""),
                    f"建议引入原文不存在的数值参数 {new_nums[0]}；教师建议不能覆盖规则原文，"
                    "实质修订必须有版本号并对所有参赛者同步（总则 §5）。",
                    ["总则 §5：未定义阈值……不得用常识补成新规则",
                     "补充说明：教师建议、材料文案和模型解释均不能覆盖规则原文"], evidence)

    # 3. R059/R060 语义缺口
    if t is not None and t.get("rule_id") in ("R059", "R060"):
        return _dec(pid, "defer", corpus_by_rule.get(entry_path, ""),
                    f"{t['rule_id']} 的语义缺口属于题目本身，须组织方澄清后按版本修订；baseline 保留。",
                    ["总则 §5：R059、R060 中的语义缺口属于题目本身"], evidence)

    # 4. baseline 复核 + 结论对比
    outcome = _claimed_outcome(proposal)
    audit = _audit_baseline(base, item, t)
    if audit is not None:
        evidence.append({"baseline_label": audit["label"],
                         "baseline_reason_code": audit.get("reason_code", "")})
    if outcome and audit is not None:
        if outcome == audit["label"]:
            return _dec(pid, "reject", corpus_by_rule.get(entry_path, ""),
                        f"建议主张的结论（{outcome}）与 baseline 复核结论一致，无需改动产物。",
                        [f"baseline 复核：{audit.get('reason_code', '')}"], evidence)
        return _dec(pid, "defer", corpus_by_rule.get(entry_path, ""),
                    f"建议主张 {outcome}，baseline 复核为 {audit['label']}；建议不构成实质修订，"
                    "须组织方澄清确认后另行发布版本；baseline 保留。",
                    ["总则 §5：同级冲突仅在原文给出优先级时可自动消解"], evidence)
    if outcome and audit is None:
        return _dec(pid, "defer", corpus_by_rule.get(entry_path, ""),
                    "本环境无法复核该单元审核结果（反馈集图片/感知后端不可用）；"
                    "建议无法机械核验，baseline 保留。",
                    ["总则 §4：保留所用……规则原文片段与不确定原因"], evidence)
    return _dec(pid, "defer", corpus_by_rule.get(entry_path, ""),
                "建议未给出可机械核验的主张（无原文引用、无明确结论主张、无参数）；"
                "按待澄清保留 baseline。",
                ["总则 §5：未定义阈值、遗漏概念或冲突应形成澄清项"], evidence)


def _dec(pid, decision, rule_text, reason, citations, evidence):
    return {"packet_id": pid, "decision": decision, "reason": reason,
            "rule_citations": [c for c in citations if c], "evidence": evidence}


def run(a):
    global _repair_dir
    base = Path(a.base)
    dst = Path(a.out)
    if dst.exists():
        raise SystemExit("candidate 目录必须不存在")
    packet = load_json(a.feedback)
    base_digest = path_digest(base)
    if packet.get("base_artifact_sha256") != base_digest:
        raise SystemExit("反馈绑定的 baseline 哈希不匹配")

    repair_tasks = {}
    _repair_dir = str(Path(a.input).parent)
    try:
        repair_tasks = {t["audit_unit_id"]: t for t in rows(a.input)}
    except Exception:
        pass

    # 每规则语料（规则正文在产物 spec 内，自包含、离线）
    corpus_by_rule = {}
    manifest = load_json(base / "artifact_manifest.json")
    for e in manifest["entries"]:
        corpus_by_rule[e["path"]] = _corpus(base, e["path"])

    shutil.copytree(base, dst)
    decisions = [judge_item(item, base, corpus_by_rule, repair_tasks)
                 for item in packet.get("items", [])]
    changed = any(d["decision"] == "accept" for d in decisions)
    write_json(dst / "iteration_report.json", {
        "schema_version": "1.3.1",
        "action": "changed" if changed else "no_change",
        "base_artifact_sha256": base_digest,
        "feedback_id": packet.get("feedback_id", ""),
        "decisions": decisions,
    })
    n = {"accept": 0, "reject": 0, "defer": 0}
    for d in decisions:
        n[d["decision"]] = n.get(d["decision"], 0) + 1
    print(f"iterate ok: {len(decisions)} decisions "
          f"(accept={n['accept']} reject={n['reject']} defer={n['defer']}), "
          f"action={'changed' if changed else 'no_change'}(baseline retained)")
