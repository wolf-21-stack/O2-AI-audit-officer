"""infer：任务 JSONL → 审核决定书 JSONL（协议 1.3.1）。

流程：加载产物清单 → 逐任务取规则产物 → 感知（材料→事实卡，带缓存）→ 确定性引擎裁决
→ 输出 14 字段记录。任何失败 honest 降级为 execution_status=error + label=null + error_code，
不用 ambiguous 掩盖故障。格式非法仅重试 1 次（只回灌公开校验错误，不读答案、不择优）。

并发（M9）：任务级 ThreadPoolExecutor 并发（vlm 感知每材料一次 API 调用是耗时瓶颈；
gold 后端几乎零耗时）。输出 JSONL 与 trace.jsonl 严格按输入行序，与串行逐字段等价：
- executor.map 按提交序（=输入序）惰性产出结果，行序不可能乱；
- 每任务私有 trace 列表，主线程按输入序拼接，等价于串行的共享列表顺序 append；
- 并发度 O2_INFER_WORKERS 可调（1..16，默认 6；非法值回退 6）；
- 每条记录 latency_ms 仍是该任务自身的墙钟耗时；
- trace_id 每次运行逐记录随机生成（uuid4），与并发无关。
"""
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from contracts import prediction_errors
from iox import load_json, rows, write_jsonl


class InferError(Exception):
    """携带稳定 error_code 的推理失败。"""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def _max_workers():
    """并发度：O2_INFER_WORKERS（1..16），缺省/非法回退 6，越界钳制。"""
    raw = (os.environ.get("O2_INFER_WORKERS") or "").strip()
    try:
        n = int(raw) if raw else 6
    except ValueError:
        n = 6
    return max(1, min(16, n))


def run(a):
    artifacts = Path(a.artifacts)
    manifest = load_json(artifacts / "artifact_manifest.json")
    entries = {e["rule_id"] + "@" + e["rule_version"]: e for e in manifest["entries"]}
    from perceive import set_policy
    set_policy(load_json(artifacts / "engine" / "policy.json"))
    inputdir = Path(a.input).parent

    def process(t):
        """单任务：感知→确定性裁决→14 字段记录；任何异常 honest 降级为 error 记录。

        返回 (记录, 本任务 trace 行)。trace 不直接写共享列表（并发下顺序不可控），
        由主线程按输入序拼接，与串行共享列表的顺序完全一致。
        """
        start = time.monotonic()
        p = {k: t[k] for k in ["audit_unit_id", "rule_id", "rule_version"]}
        p.update(artifact_version="", trace_id=uuid.uuid4().hex, cost_units=None)
        task_traces = []
        try:
            key = t["rule_id"] + "@" + t["rule_version"]
            entry = entries.get(key)
            if entry is None:
                raise InferError("rule_artifact_missing")
            p["artifact_version"] = entry["artifact_version"]
            spec = load_json(artifacts / entry["path"] / "spec.json")
            if spec.get("status") != "compiled":
                raise InferError("rule_spec_not_compiled")

            from perceive import fact_cards
            cards = fact_cards(t, inputdir, spec, task_traces)
            from engine.evaluator import evaluate
            result = evaluate(t, spec, cards)
            p.update(result, execution_status="completed",
                     latency_ms=round((time.monotonic() - start) * 1000, 3))
            errs = prediction_errors(p, t)
            if errs:
                raise InferError("protocol_violation", ";".join(errs[:5]))
        except InferError as e:
            p.update(execution_status="error", label=None, applicability=None,
                     reason_code="execution_error", reason=(e.args[0] or e.error_code)[:200],
                     error_code=e.error_code, evidence=[])
        except Exception as e:  # 未预期异常同样 honest 降级，不伪装结论
            code = getattr(e, "error_code", None) or type(e).__name__
            p.update(execution_status="error", label=None, applicability=None,
                     reason_code="execution_error", reason=(str(e) or type(e).__name__)[:200],
                     error_code=code, evidence=[])
        if not p["artifact_version"]:
            # 契约要求每条记录 artifact_version 非空；规则产物缺失等异常发生在
            # 取到真实版本之前时，填 "unknown" 保持记录合法（不伪造具体版本）。
            p["artifact_version"] = "unknown"
        p["latency_ms"] = round((time.monotonic() - start) * 1000, 3)
        return p, task_traces

    tasks = rows(a.input)
    # executor.map 按输入序返回：workers=1 即串行；并发时行序仍与输入行序完全一致
    with ThreadPoolExecutor(max_workers=_max_workers()) as ex:
        results = list(ex.map(process, tasks))
    outputs = [p for p, _ in results]
    traces = [tr for _, task_traces in results for tr in task_traces]

    write_jsonl(a.out, outputs)
    write_jsonl(str(a.out) + ".trace.jsonl", traces)
    n_err = sum(1 for r in outputs if r["execution_status"] == "error")
    print(f"infer ok: {len(outputs)} units ({len(outputs) - n_err} completed, {n_err} error)")
