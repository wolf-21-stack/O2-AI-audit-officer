"""annotate：任务 + 标注目标 → 标注 JSONL（8 字段契约）。

复用感知层事实卡：目标要求的字段行抽取直接来自事实卡（值+状态+bbox 同源）。
失败保留缺失与错误记录（.errors.json），不丢弃、不伪造 unreadable。
"""
import time
from pathlib import Path

from iox import load_json, rows, write_json, write_jsonl


class AnnotateError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def run(a):
    artifacts = Path(a.artifacts)
    manifest = load_json(artifacts / "artifact_manifest.json")
    entries = {e["rule_id"] + "@" + e["rule_version"]: e for e in manifest["entries"]}
    tasks = {t["audit_unit_id"]: t for t in rows(a.input)}
    from perceive import set_policy
    set_policy(load_json(artifacts / "engine" / "policy.json"))

    outputs, failures, traces = [], [], []
    for target in rows(a.targets):
        start = time.monotonic()
        t = tasks.get(target["audit_unit_id"])
        try:
            if t is None:
                raise AnnotateError("unit_not_found")
            key = t["rule_id"] + "@" + t["rule_version"]
            entry = entries.get(key)
            if entry is None:
                raise AnnotateError("rule_artifact_missing")
            spec = load_json(artifacts / entry["path"] / "spec.json")
            if spec.get("status") != "compiled":
                raise AnnotateError("rule_spec_not_compiled")

            from perceive import fact_cards
            cards = fact_cards(t, Path(a.input).parent, spec, traces)
            from annotator import annotate_target
            rec = annotate_target(target, t, spec, cards)
            rec["latency_ms"] = round((time.monotonic() - start) * 1000, 3)
            outputs.append(rec)
        except Exception as e:
            code = getattr(e, "error_code", None) or type(e).__name__
            failures.append({
                "annotation_id": target.get("annotation_id", ""),
                "audit_unit_id": target.get("audit_unit_id", ""),
                "error_code": code,
                "error": (str(e) or type(e).__name__)[:200],
            })

    write_jsonl(a.out, outputs)
    write_json(str(a.out) + ".errors.json", failures)
    write_jsonl(str(a.out) + ".trace.jsonl", traces)
    print(f"annotate ok: {len(outputs)} records, {len(failures)} failures")
