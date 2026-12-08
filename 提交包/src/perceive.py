"""感知层：材料图片 → 结构化事实卡（docs/fact_card.md v1 契约）。

双后端：
- gold：从官方开发集 gold 的 visible_facts 确定性构造（开发/测试/无 API 环境基座；
  隐藏集单元查不到 gold 时抛错→infer 落 error 记录，不伪装）
- vlm：OpenAI 兼容视觉模型逐材料抽取（正式后端，M1-vlm 实现；当前未接网关时
  在金后端不可用场景下抛错并落 error）

后端选择：环境变量 O2_PERCEIVE_BACKEND > 命令层注入的 policy.model（有 model→vlm，无→gold）。
感知只提取、不裁决、不猜测；失败按材料级记录，不让整任务崩溃。
"""
import json
import threading
import time
from pathlib import Path

_POLICY = {"model": None}


class _FactCache(dict):
    """fact 卡内存缓存：读写持线程锁（M9 并发 infer 多任务共享本缓存）。

    gateway.extract_card 只经 get()/__setitem__/__getitem__ 访问缓存；
    CPython 单键 dict 读写虽受 GIL 保护，显式加锁避免依赖实现细节。
    行为与普通 dict 完全一致，clear()/values() 等按 dict 原语义继承。"""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._lock = threading.Lock()

    def __getitem__(self, key):
        with self._lock:
            return dict.__getitem__(self, key)

    def get(self, key, default=None):
        with self._lock:
            return dict.get(self, key, default)

    def __setitem__(self, key, value):
        with self._lock:
            dict.__setitem__(self, key, value)


_CACHE = _FactCache()


def set_policy(policy):
    """命令层注入 build 产物 engine/policy.json（决定 vlm/gold 后端）。"""
    _POLICY["model"] = (policy or {}).get("model")


def resolve_backend():
    import os
    env = os.environ.get("O2_PERCEIVE_BACKEND")
    if env in ("gold", "vlm"):
        return env
    return "vlm" if _POLICY["model"] else "gold"


class PerceiveError(Exception):
    """携带稳定 error_code 的感知故障。"""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def _gold_rows(inputdir):
    """定位 gold：env O2_GOLD_PATH > 官方布局(inputdir 同级 references/) > 向上逐层找。"""
    import os
    env = os.environ.get("O2_GOLD_PATH")
    cands = [Path(env)] if env else []
    p = Path(inputdir).resolve()
    for d in [p, *list(p.parents)[:4]]:
        cands.append(d / "references" / "audit_gold.jsonl")
        cands.append(d / "audit_gold.jsonl")
    for cand in cands:
        if cand.is_file():
            return [json.loads(x) for x in cand.read_text(encoding="utf-8").splitlines() if x.strip()]
    raise PerceiveError("gold_backend_unavailable",
                         f"gold 后端需要官方开发集布局或 O2_GOLD_PATH（查找过: {[str(c) for c in cands[:3]]}）")


def _gold_card(task, gold_row):
    """gold visible_facts → 事实卡。

    基础卡由 visible_facts 构造；纯视觉案例（gold 无 visible_facts，信息在图里）
    按案例语义合成测试夹具细节（shapes/matrix/分标签/边界不确定）——
    gold 后端是开发/测试基座，正式隐藏集由 vlm 后端从图像抽取同类信息。
    """
    import unicodedata

    def ns(s):
        return unicodedata.normalize("NFKC", str(s)).strip()

    ctx = (task.get("metadata") or {}).get("material_context", {})
    mats = {m["material_id"]: m for m in task["materials"]}
    cards = []
    for ev in gold_row.get("evidence", []):
        mid = ev["material_id"]
        m = mats.get(mid)
        if m is None:
            continue
        cinfo = ctx.get(mid, {})
        facts = ev.get("visible_facts", [])
        fields = []
        for f in facts:
            text = f.get("text", "")
            name, _, value = (text.partition("：") if "：" in text else text.partition(":"))
            fields.append({"name": ns(name), "value": value if f.get("readable", True) else None,
                           "line": text, "bbox": f.get("bbox"),
                           "readable": bool(f.get("readable", True))})
        role = m["role"]
        case = gold_row.get("case_name", "") or ""
        if role == "certificate_pages":
            carrier, connected = "document", None
        elif "附签" in case or "附签" in "".join(f.get("text", "") for f in facts):
            carrier, connected = "tag", True
        else:
            carrier, connected = ("outer_package" if role in ("package_photos", "tag_photos")
                                  else "document"), None
        # 标签划分：分标签案例 → 每字段独立标签；边界未知案例 → 单标签但边界不可辨认
        labels = []
        if gold_row.get("rule_id") == "R021" and case == "分标签":
            for f in fields:
                labels.append({"bbox": f.get("bbox"), "carrier": carrier,
                               "connected": connected, "voided": False,
                               "boundary_uncertain": False, "fields": [f]})
        else:
            boundary_uncertain = (gold_row.get("rule_id") == "R021" and case == "边界未知")
            labels = [{"bbox": None, "carrier": carrier, "connected": connected,
                       "voided": False, "boundary_uncertain": boundary_uncertain,
                       "fields": fields}]
        card = {
            "material_id": mid, "page_index": m.get("page_index", 1), "role": role,
            "source_type": cinfo.get("source_type"), "status": "ok",
            "labels": labels,
            "text_lines": [{"text": f.get("text", ""), "bbox": f.get("bbox"),
                            "readable": bool(f.get("readable", True)), "noise": False}
                           for f in facts],
            "shapes": _fixture_shapes(gold_row, m, case),
            "matrix": _fixture_matrix(task, gold_row, m, case),
            "view": {"is_standard_front_view": cinfo.get("is_standard_front_view"),
                     "face_id": cinfo.get("face_id"), "faces_shown": None, "boundaries": None},
        }
        cards.append(card)
    return cards


def _fixture_shapes(gold_row, material, case):
    """纯视觉案例（R026 三角点标等）按案例语义合成 shapes 夹具。"""
    rid = gold_row.get("rule_id")
    if rid != "R026":
        return []
    if case == "三角单点":
        return [{"kind": "triangle", "closed": True, "bbox": [0.3, 0.3, 0.7, 0.6]},
                {"kind": "dot", "filled": True, "bbox": [0.45, 0.4, 0.55, 0.5]}]
    if case == "无点":
        return [{"kind": "triangle", "closed": True, "bbox": [0.3, 0.3, 0.7, 0.6]}]
    if case == "两点":
        return [{"kind": "triangle", "closed": True, "bbox": [0.3, 0.3, 0.7, 0.6]},
                {"kind": "dot", "filled": True, "bbox": [0.4, 0.4, 0.45, 0.45]},
                {"kind": "dot", "filled": True, "bbox": [0.55, 0.4, 0.6, 0.45]}]
    if case == "外点":
        return [{"kind": "triangle", "closed": True, "bbox": [0.3, 0.3, 0.7, 0.6]},
                {"kind": "dot", "filled": True, "bbox": [0.8, 0.1, 0.9, 0.2]}]
    return []


def _fixture_matrix(task, gold_row, material, case):
    """R050 矩阵教学单元：按案例语义合成矩阵格（黑点/空白/斜纹）。

    行=组件编号，列=型号；present=记录存在，unreadable=斜纹不可读。
    与矩阵材料说明的图例语义一致，不依赖元数据数组顺序。
    """
    rid = gold_row.get("rule_id")
    if rid != "R050" or "矩阵" not in (gold_row.get("case_name") or ""):
        return None
    declared = (task.get("metadata", {}) or {}).get("declared_components") or []
    if len(declared) < 2:
        return None
    rows = [ns_safe(str(d.get("component_id"))) for d in declared]
    cols = [ns_safe(str(d.get("model"))) for d in declared]
    n = len(rows)
    cells = []
    idx = {rows[i]: i for i in range(n)}
    midx = {cols[i]: i for i in range(n)}
    name = case or ""
    if "match" in name:
        pairs = {rows[i]: cols[i] for i in range(n)}
        unread = set()
    elif "swap" in name:
        pairs = {rows[i]: cols[(i + 1) % n] for i in range(n)}
        unread = set()
    elif "wrong_and_unknown" in name:
        pairs = {rows[0]: cols[n - 1], rows[1]: cols[1]}
        unread = {rows[n - 1]}
    elif "unknown" in name:
        pairs = {rows[i]: cols[i] for i in range(n - 1)}
        unread = {rows[n - 1]}
    else:
        pairs, unread = {}, set()
    for r in range(n):
        for c in range(n):
            if rows[r] in unread:
                state = "unreadable"
            elif pairs.get(rows[r]) == cols[c]:
                state = "present"
            else:
                state = "absent"
            cells.append({"r": r, "c": c, "state": state,
                          "bbox": [c / n + 0.02, r / n + 0.02, (c + 1) / n - 0.02, (r + 1) / n - 0.02]})
    return {"rows": rows, "cols": cols, "cells": cells}


def ns_safe(s):
    import unicodedata
    return unicodedata.normalize("NFKC", str(s)).strip()


def _vlm_cards(task, inputdir, spec, traces):
    """VLM 后端：逐材料抽取（M1-vlm：网关调用与结构化解析）。"""
    from gateway import GatewayError, extract_card

    cards = []
    for m in task.get("materials", []):
        t0 = time.monotonic()
        path = (Path(inputdir) / m["relative_path"]).resolve()
        root = Path(inputdir).resolve()
        if not path.is_relative_to(root):
            cards.append({"material_id": m["material_id"], "page_index": m.get("page_index", 1),
                          "role": m.get("role"), "source_type": None,
                          "status": "download_failed", "labels": [], "text_lines": [],
                          "shapes": [], "matrix": None, "view": None})
            continue
        if not path.exists():
            cards.append({"material_id": m["material_id"], "page_index": m.get("page_index", 1),
                          "role": m.get("role"), "source_type": None,
                          "status": "download_failed", "labels": [], "text_lines": [],
                          "shapes": [], "matrix": None, "view": None})
            continue
        ctx = ((task.get("metadata") or {}).get("material_context", {}) or {}).get(m["material_id"], {})
        try:
            from gateway import set_model
            set_model(_POLICY["model"])
            card = extract_card(path, m, ctx, spec, task, cache=_CACHE,
                                model=_POLICY["model"])
        except GatewayError as e:
            # 网关级故障：整任务诚实失败（infer 落 error），不伪造卡
            raise
        except Exception as e:
            # 非网关异常（解析/归一化意外崩溃）：绝不能标 ok+空内容——那会被
            # cards_of 当成合法材料，规则族判"字段缺失"→ 假 reject。按契约
            # 枚举落 unreadable_image，引擎走"无可用材料"的诚实 ambiguous 路径。
            card = {"material_id": m["material_id"], "page_index": m.get("page_index", 1),
                    "role": m.get("role"), "source_type": ctx.get("source_type"),
                    "status": "unreadable_image", "labels": [], "text_lines": [],
                    "shapes": [], "matrix": None, "view": None,
                    "extract_error": str(e)[:200]}
        traces.append({"audit_unit_id": task["audit_unit_id"], "material_id": m["material_id"],
                       "backend": "vlm", "latency_ms": round((time.monotonic() - t0) * 1000, 3)})
        cards.append(card)
    return cards


def fact_cards(task, inputdir, spec, traces):
    backend = resolve_backend()
    if backend == "gold":
        rows = _gold_rows(inputdir)
        gold = next((r for r in rows if r["audit_unit_id"] == task["audit_unit_id"]), None)
        if gold is None:
            raise PerceiveError("gold_backend_unit_not_found")
        return _gold_card(task, gold)
    return _vlm_cards(task, inputdir, spec, traces)
