"""OpenAI 兼容视觉网关（感知层 vlm 后端）。

正式感知后端：POST {OPENAI_BASE_URL}/chat/completions，Bearer OPENAI_API_KEY，
temperature=0。每次调用记录耗时（单调时钟）与 usage；失败抛带稳定 error_code 的
GatewayError（model_not_configured / gateway_not_configured / timeout / api_error /
bad_response），由 infer 落 error 记录，不用 ambiguous 掩盖。

extract_card：单张材料图 → 事实卡（docs/fact_card.md v1）。三层：
  prompt（只提取不裁决；坐标 0-1000 整数）→ 解析（截取 JSON，容错围栏）
  → 确定性校验（顶层键必须齐备、封闭枚举、value=null ⇔ readable=false、
  bbox 归一化钳制、矩阵补格、view.face_id 按 ctx 回填）。
格式非法只重试 1 次（回灌校验问题，不读答案、不择优）；仍失败 honest 报错。
网关级故障不重试、直接抛稳定 error_code：model_not_configured / gateway_not_configured /
image_missing（图缺失，非本层职责时由调用方落 download_failed 卡）/ timeout / api_error /
bad_response。
缓存：内存 dict + 可选磁盘目录（O2_CARD_CACHE），键=图像SHA+模型+prompt版本。
"""
import base64
import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path

# 本机常用命名回退：LLM_BASE_URL/LLM_API_KEY → OPENAI_*（已显式设置时不覆盖）
os.environ.setdefault("OPENAI_BASE_URL", os.environ.get("LLM_BASE_URL", ""))
os.environ.setdefault("OPENAI_API_KEY", os.environ.get("LLM_API_KEY", ""))

USAGE_LOG = []
_MODEL = {"value": None}
PROMPT_VERSION = "2"


def set_model(model):
    _MODEL["value"] = model


class GatewayError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def _b64_image(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def chat(messages, model, images=(), max_tokens=4096, timeout=300, json_mode=False):
    if not model:
        raise GatewayError("model_not_configured")
    if not os.environ.get("OPENAI_BASE_URL"):
        raise GatewayError("gateway_not_configured")
    content = [{"type": "text", "text": messages}] if isinstance(messages, str) else messages
    for p in images:
        content.append({"type": "image_url", "image_url": {"url": _b64_image(p)}})
    payload = {"model": model, "messages": [{"role": "user", "content": content}],
               "temperature": 0, "max_tokens": max_tokens, "enable_thinking": False}
    if json_mode:
        # 网关级 JSON 保证：把"输出合法 JSON"的责任从 prompt 约定移到 API 层（实测
        # deepseek-flash 间歇输出坏 JSON/空 content，prompt 纪律+重试兜不住格式）
        payload["response_format"] = {"type": "json_object"}
    url = os.environ["OPENAI_BASE_URL"].rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ.get("OPENAI_API_KEY", "")})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            obj = json.load(resp)
    except urllib.error.HTTPError as e:
        raise GatewayError("api_error", f"HTTP {e.code}")
    except Exception as e:
        code = "timeout" if "timed out" in str(e).lower() or "timeout" in str(e).lower() else "api_error"
        raise GatewayError(code, str(e)[:200])
    try:
        text = obj["choices"][0]["message"]["content"]
    except (KeyError, TypeError, IndexError):
        raise GatewayError("bad_response", "choices.content 缺失")
    USAGE_LOG.append({"ts": time.time(), "model": model, "n_images": len(images),
                      "latency_ms": round((time.monotonic() - t0) * 1000, 3),
                      "usage": obj.get("usage"), "ok": True})
    return text


# ---------------------------------------------------------------- prompt ----

_FACE_MAP = {"正面": "front", "背面": "back", "左侧": "left", "右侧面": "right",
             "右侧": "right", "顶面": "top", "顶部": "top", "底面": "bottom", "底部": "bottom"}

_PROMPT_TMPL = """你是商品审核材料的视觉信息提取器。只提取图片中可见的事实，不判断对错、不推测、不补全看不到的内容。输出一个 JSON 对象，除此之外一个字都不要输出。

材料角色：{role}（任务上下文声称 source_type={source_type}、视图={face_hint}；仅供参考，一切以图片为准）。

输出结构（键名固定）：
{{
 "status": "ok" 或 "unreadable_image"（整图模糊/黑屏/无法辨认时才用后者）,
 "text_lines": [{{"text":"整行原文","bbox":[x1,y1,x2,y2],"readable":true|false,"noise":true|false}}],
 "labels": [{{"bbox":[x1,y1,x2,y2]|null,"carrier":"outer_package"|"tag"|"document"|null,
   "connected":true|false|null,"voided":true|false,"voided_uncertain":true|false,
   "boundary_uncertain":true|false,
   "fields":[{{"name":"字段名","value":"字段值"|null,"line":"整行原文","bbox":[..]|null,"readable":true|false}}]}}],
 "shapes": [{{"kind":"circle|triangle|square|star|dot|seal|qr|barcode|other","bbox":[..],
   "filled":true|false|null,"closed":true|false|null,"color":null|"blue"|…,"count":null|int,"text_inside":null|"…"}}],
 "matrix": {{"rows":["行标签",…],"cols":["列标签",…],
   "cells":[{{"r":行号,"c":列号,"state":"present|unreadable","bbox":[..]}}]}},
 "view": {{"is_standard_front_view":true|false|null,"faces_shown":["front",…]|null,
   "boundaries":{{"top":true|false|null,"bottom":..,"left":..,"right":..}}}}
}}

提取纪律（违反任何一条都会被判定为提取失败）：
1. 坐标一律 [x1,y1,x2,y2] 整数，0—1000，左上原点。定位不了就给 null，禁止编造。
2. 白色边框盒子=一张标签，每个盒子一个 labels 条目；盒内每行"字段名：值"拆成 fields 一条。多张独立标签不能合并。灰色/斜纹遮挡条是遮挡物：遮挡条压住标签边框任何部分、边框出画或被裁切，导致无法完整看清标签边界或无法确认是一张还是多张标签 → boundary_uncertain=true；遮挡条只压住盒内文字而边框完整可见时，边界仍算可辨认（boundary_uncertain=false）。
3. 字段值被遮挡块（斜纹贴纸）、马赛克、{{MASK}} 占位、模糊覆盖 → readable=false 且 value=null，line 写可见部分（如"型号：{{MASK}}"）。能看清就 readable=true 并给出值。不确定是否看清 → readable=false。value=null 必须且只能伴随 readable=false。
4. noise=true 的行：顶部横幅（如"包装资料 / 正面""证明文件 / …"）、"档案 NNN"、"运输记录 NNN"、"批次备注 XX"、底部页脚（"练习资料…"）。它们不是业务字段，禁止放进 labels.fields。
5. 盒内或标签上出现清晰的"作废"字样/印章 → voided=true；疑似但看不清 → voided=false 且 voided_uncertain=true；否则都为 false。
6. carrier：小吊牌/附签=tag，包装盒面=outer_package，文件页=document。附签与商品之间有细线/绳/贴连接 → connected=true；明显分离 → false；看不清 → null。
7. shapes：逐个实例列出（不要只给数量）；三角形/圆/方形/星形/圆点及其 filled（实心 true/空心 false）、closed、颜色。
8. matrix：仅当图中有"行×列"网格时输出。行标签、列标签按图原文。cells 只列 state=present（格内黑点/标记）和 state=unreadable（斜纹/被遮挡格）的格子，空白格不用列（系统按 absent 处理）。r/c 从 0 开始。
9. view：包装图看图内横幅词判断 faces_shown（正面→front，背面→back，左侧→left，右侧→right，顶→top，底→bottom）；is_standard_front_view=该图是否为端正的正面标准视图（歪斜/局部/背面图→false）；boundaries=包装主面四条边是否完整可见（出画/被遮挡→false；看不清→null）。非包装图给 null。
10. 只输出 JSON，禁止 markdown 围栏、注释或解释。"""


def _face_hint(ctx):
    fid = (ctx or {}).get("face_id")
    return _FACE_MAP.get(fid, fid) or "未知"


def _build_prompt(material, ctx):
    return _PROMPT_TMPL.format(role=material.get("role", "unknown"),
                               source_type=(ctx or {}).get("source_type", "未知"),
                               face_hint=_face_hint(ctx))


# ----------------------------------------------------------------- parse ----

def _extract_json(text):
    """截取首个 { 到末个 } 之间的内容并解析；剥 ```json 围栏。"""
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("输出中未找到 JSON 对象")
    return json.loads(s[i:j + 1])


def _bbox(v):
    """0—1000 整数或 >1 浮点 → [0,1] 归一化 xyxy；非法 → None。"""
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    try:
        x1, y1, x2, y2 = [float(n) for n in v]
    except (TypeError, ValueError):
        return None
    if max(x1, y1, x2, y2) > 1.5:  # 模型按 0-1000 输出
        x1, y1, x2, y2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
    x1, y1, x2, y2 = min(max(x1, 0), 1), min(max(y1, 0), 1), min(max(x2, 0), 1), min(max(y2, 0), 1)
    if x2 - x1 < 0.005 or y2 - y1 < 0.005:
        return None
    return [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]


def _bool3(v):
    return v if isinstance(v, bool) else None


_CARRIERS = {"outer_package", "tag", "document", None}
_KINDS = {"circle", "triangle", "square", "star", "dot", "seal", "qr", "barcode", "other"}


def _fields(raw_fields, issues):
    out = []
    for f in raw_fields if isinstance(raw_fields, list) else []:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name", "")).strip()
        line = str(f.get("line", "")).strip()
        readable = f.get("readable") is True
        value = f.get("value")
        if not readable:  # 不变量：value=null ⇔ readable=false
            value = None
        elif value is None or not str(value).strip():
            value = line.split("：", 1)[-1].split(":", 1)[-1].strip() if line else ""
            value = value or None
            if value is None:  # 声称可读却给不出值 → 诚实降级为不可读
                readable = False
                issues.append(f"字段[{name}] readable=true 但无值且行内无法回退")
        out.append({"name": name, "value": (str(value).strip() if value is not None else None),
                    "line": line, "bbox": _bbox(f.get("bbox")), "readable": readable})
    return out


def _labels(raw, issues):
    out = []
    for lb in raw if isinstance(raw, list) else []:
        if not isinstance(lb, dict):
            continue
        carrier = lb.get("carrier")
        if carrier not in _CARRIERS:
            issues.append(f"carrier 非法值 {carrier!r} → null")
            carrier = None
        out.append({"bbox": _bbox(lb.get("bbox")), "carrier": carrier,
                    "connected": _bool3(lb.get("connected")),
                    "voided": lb.get("voided") is True,
                    "voided_uncertain": lb.get("voided_uncertain") is True,
                    "boundary_uncertain": lb.get("boundary_uncertain") is True,
                    "fields": _fields(lb.get("fields"), issues)})
    return out


def _shapes(raw, issues):
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        kind = s.get("kind")
        if kind not in _KINDS:
            issues.append(f"shape kind 非法值 {kind!r} → other")
            kind = "other"
        color = s.get("color")
        out.append({"kind": kind, "bbox": _bbox(s.get("bbox")),
                    "filled": _bool3(s.get("filled")), "closed": _bool3(s.get("closed")),
                    "color": str(color) if isinstance(color, str) and color.lower() != "null" else None,
                    "count": s.get("count") if isinstance(s.get("count"), int)
                    and not isinstance(s.get("count"), bool) else None,
                    "text_inside": str(s["text_inside"]) if isinstance(s.get("text_inside"), str)
                    and s["text_inside"].strip() else None})
    return out


def _axis(raw, name, issues):
    """matrix 行/列标签：列表直取；字符串按常见分隔符切分（确定性归一，不触发重试）；
    两者皆不可用才记问题返回 None。"""
    if isinstance(raw, list):
        out = [str(x).strip() for x in raw if str(x).strip()]
        if out:
            return out
    elif isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,，、;；\n\t]", raw) if p.strip()]
        if parts:
            return parts
    issues.append(f"matrix.{name} 缺失或为空（无网格时应输出 matrix:null）")
    return None


def _matrix(raw, issues):
    if not isinstance(raw, dict):
        return None
    rows = _axis(raw.get("rows"), "rows", issues)
    cols = _axis(raw.get("cols"), "cols", issues)
    if not rows or not cols:
        return None
    nr, nc = len(rows), len(cols)
    present, unread = {}, {}
    for c in raw.get("cells") or []:
        if not isinstance(c, dict):
            continue
        try:
            r, ci = int(c["r"]), int(c["c"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 <= r < nr and 0 <= ci < nc):
            continue
        st = c.get("state")
        if st == "present":
            present[(r, ci)] = _bbox(c.get("bbox")) or [
                ci / nc + 0.01, r / nr + 0.01, (ci + 1) / nc - 0.01, (r + 1) / nr - 0.01]
        elif st == "unreadable":
            unread[(r, ci)] = _bbox(c.get("bbox")) or [
                ci / nc + 0.01, r / nr + 0.01, (ci + 1) / nc - 0.01, (r + 1) / nr - 0.01]
        # absent/其他值不列；系统按空白=absent 补格
    cells = []
    for r in range(nr):
        for ci in range(nc):
            default = [ci / nc + 0.01, r / nr + 0.01, (ci + 1) / nc - 0.01, (r + 1) / nr - 0.01]
            if (r, ci) in present:
                cells.append({"r": r, "c": ci, "state": "present", "bbox": present[(r, ci)]})
            elif (r, ci) in unread:
                cells.append({"r": r, "c": ci, "state": "unreadable", "bbox": unread[(r, ci)]})
            else:
                cells.append({"r": r, "c": ci, "state": "absent", "bbox": default})
    return {"rows": rows, "cols": cols, "cells": cells}


def _view(raw, ctx):
    if not isinstance(raw, dict):
        return None
    faces = raw.get("faces_shown")
    b = raw.get("boundaries") if isinstance(raw.get("boundaries"), dict) else {}
    face = raw.get("face_id") if isinstance(raw.get("face_id"), str) and raw.get("face_id").strip() else None
    if face is None:
        # 契约：face_id 来自 context、感知复核。模型未给出时回填 ctx 声称值（归一为英文面名）；
        # 模型明确给出时以图片证据为准。
        cf = (ctx or {}).get("face_id")
        face = _FACE_MAP.get(cf, cf) if isinstance(cf, str) and cf.strip() else None
    return {"is_standard_front_view": _bool3(raw.get("is_standard_front_view")),
            "face_id": face,
            "faces_shown": [str(x) for x in faces] if isinstance(faces, list) and faces else None,
            "boundaries": {k: _bool3(b.get(k)) for k in ("top", "bottom", "left", "right")}}


_REQUIRED_KEYS = ("status", "text_lines", "labels", "shapes", "matrix", "view")


def _normalize(raw, material, ctx, issues):
    """原始模型输出 → 事实卡（封闭枚举 + 不变量 + bbox 归一化 + 矩阵补格）。"""
    for k in _REQUIRED_KEYS:
        if k not in raw:
            # 缺键 ≠ 空内容：整个 labels/matrix 键缺失会被静默当成"确认不存在"，
            # 必须记为格式问题回灌重试（合法的空仍应显式输出 [] / null）。
            issues.append(f"缺少输出键 {k}（无内容时应显式输出 [] 或 null）")
    status = raw.get("status")
    if "status" in raw and status not in ("ok", "unreadable_image"):
        issues.append(f"status 非法值 {status!r} → ok")
    if status not in ("ok", "unreadable_image"):
        status = "ok"
    card = {"material_id": material["material_id"],
            "page_index": material.get("page_index", 1),
            "role": material.get("role"),
            "source_type": (ctx or {}).get("source_type"),
            "status": status,
            "labels": _labels(raw.get("labels"), issues),
            "text_lines": [], "shapes": _shapes(raw.get("shapes"), issues),
            "matrix": _matrix(raw.get("matrix"), issues), "view": _view(raw.get("view"), ctx)}
    for t in raw.get("text_lines") or []:
        if not isinstance(t, dict) or not str(t.get("text", "")).strip():
            continue
        card["text_lines"].append({"text": str(t["text"]), "bbox": _bbox(t.get("bbox")),
                                   "readable": t.get("readable") is True,
                                   "noise": t.get("noise") is True})
    return card


# --------------------------------------------------------------- extract ----

def _cache_key(image_path, model):
    h = hashlib.sha256(image_path.read_bytes()).hexdigest()
    return f"{h}-{model}-p{PROMPT_VERSION}"


def _disk_path(key):
    d = os.environ.get("O2_CARD_CACHE")
    return os.path.join(d, key + ".json") if d else None


def extract_card(image_path, material, ctx, spec, task, cache=None, model=None):
    """单材料图 → 事实卡。校验失败的格式问题回灌重试 1 次；仍失败 honest 报错。"""
    model = model or _MODEL["value"]
    if not model:
        raise GatewayError("model_not_configured", "vlm 后端需要 policy.model（build 注入）")
    image_path = Path(image_path)
    if not image_path.is_file():
        # 前置检查：缺图不进 HTTP，抛稳定 error_code（perceive 层自行检查并落
        # download_failed 卡；直接调用本函数的调用方也拿到可分类故障而非裸异常）。
        raise GatewayError("image_missing", f"材料图不存在: {image_path}")

    key = _cache_key(image_path, model)
    disk = _disk_path(key)
    for store, is_disk in ((cache, False), (disk, True)):
        if is_disk and (not store or not os.path.isfile(store)):
            continue
        try:
            obj = json.loads((open(store, encoding="utf-8") if is_disk else
                              _MemGet(store, key)).read())
            if isinstance(obj, dict) and obj.get("_pv") == PROMPT_VERSION:
                # 存储格式 = 内嵌 _pv 的卡本身（见下方写盘）；旧读取端误按
                # {"_pv":..,"card":..} 包装格式取 obj["card"]，KeyError 被 except
                # 吞掉 → 缓存从未命中、同图每次调用都重发 HTTP。
                return obj
        except Exception:
            pass

    prompt = _build_prompt(material, ctx)
    text, issues = None, []
    for attempt in (1, 2):
        msg = prompt if attempt == 1 else (
            prompt + "\n\n你上次的输出未通过结构校验，问题如下，请严格修正后重新输出完整 JSON：\n- "
            + "\n- ".join(issues))
        text = chat(msg, model, images=[image_path], max_tokens=8000, json_mode=True)
        issues = []
        try:
            raw = _extract_json(text)
        except ValueError as e:
            issues.append(str(e))
            continue
        card = _normalize(raw, material, ctx, issues)
        if not issues:
            break
    if issues:  # 两次都有结构问题
        raise GatewayError("bad_response", ";".join(issues[:5]))

    card["_pv"] = PROMPT_VERSION
    if cache is not None:
        cache[key] = card
    if disk:
        try:
            os.makedirs(os.path.dirname(disk), exist_ok=True)
            with open(disk, "w", encoding="utf-8") as f:
                json.dump(card, f, ensure_ascii=False)
        except OSError:
            pass
    return card


class _MemGet:
    """dict 缓存的只读适配（与磁盘路径同构 try-read）。"""
    def __init__(self, cache, key):
        self._v = cache.get(key)

    def read(self):
        return json.dumps(self._v, ensure_ascii=False)
