"""M1-vlm 网关管道 mock 验收：monkeypatch urllib.request.urlopen 注入 canned HTTP
响应，把 extract_card 的 prompt→HTTP 协议→解析→确定性校验→回灌重试→缓存→错误分类
整条管道测透。不调真实 API、不需要 OPENAI 凭据。

覆盖点（对应验收要求 a—i）：
  a  正常抽取 → 卡结构/字段完整性（carrier=tag、connected、shapes、matrix、view）
  b  首次坏 JSON / 缺顶层键+非法枚举 → 第二次修正 → 成功且回灌了校验问题
  c  两次都坏 → GatewayError(bad_response)，恰好 2 次 HTTP
  d  HTTP 500 → api_error；超时 → timeout；响应无 content → bad_response；
     未配网关/模型 → gateway_not_configured / model_not_configured
  e  value 有值但 readable=false → 不变量强制（value 置空，静默修正）；
     readable=true 却无值 → 记问题回灌重试
  f  bbox 越界（负值/超 1000/逆序/退化）→ 归一化钳制或拒绝
  g  磁盘缓存：同图第二次调用 0 次 HTTP；缓存损坏回退重取；键随模型/版本变化
  h  图片不存在 → extract_card 前置 GatewayError(image_missing)；perceive 路径
     缺图/越界路径 → download_failed 卡；引擎将其转为 error（非 ambiguous）
  i  prompt 内容断言：视觉字段关键词必须存在（防止将来从 schema 里删掉）

运行：python -I tests/test_gateway_mock.py   （plain script + ok() + main()，兼容 pytest）
"""
import base64
import hashlib
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import gateway  # noqa: E402

PASS = 0


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    PASS += 1
    print(f"pass {name}")


# ------------------------------------------------------------ fake HTTP ----

class _FakeResp:
    """urlopen 返回的上下文管理器文件对象（json.load 只需要 .read）。"""

    def __init__(self, body):
        self._body = body.encode("utf-8") if isinstance(body, str) else body

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class HttpMock:
    """替换 urllib.request.urlopen：记录请求，按脚本逐次注入 canned 响应。

    脚本项：str/bytes → 200 JSON 响应体；"http500" → HTTPError(500)；
    "timeout" → socket.timeout；多条脚本时最后一条对后续所有调用重复生效。
    """

    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def __call__(self, req, timeout=None, **kw):
        self.requests.append(req)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if step == "http500":
            raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", None, None)
        if step == "timeout":
            raise socket.timeout("The read operation timed out")
        return _FakeResp(step)


@contextmanager
def mock_http(script, card_cache=None, set_base=True):
    """安装 urlopen mock + 隔离网关环境变量 + 清空 USAGE_LOG；退出时全部还原。"""
    mock = HttpMock(script)
    orig = urllib.request.urlopen
    saved = {k: os.environ.get(k) for k in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "O2_CARD_CACHE")}
    urllib.request.urlopen = mock
    if set_base:
        os.environ["OPENAI_BASE_URL"] = "http://mock.local/v1"
    else:
        os.environ.pop("OPENAI_BASE_URL", None)
    os.environ["OPENAI_API_KEY"] = "mock-key"
    if card_cache:
        os.environ["O2_CARD_CACHE"] = str(card_cache)
    else:
        os.environ.pop("O2_CARD_CACHE", None)
    gateway.USAGE_LOG.clear()
    try:
        yield mock
    finally:
        urllib.request.urlopen = orig
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def openai_body(content_text):
    """canned 响应包成 OpenAI chat.completion 外壳。"""
    return json.dumps({"choices": [{"message": {"content": content_text}}],
                       "usage": {"total_tokens": 42}}, ensure_ascii=False)


_IMG_SEQ = [0]


def make_image(directory, name="img.png"):
    """写一张假 PNG（bytes 内容唯一，避免跨用例缓存键碰撞）。"""
    _IMG_SEQ[0] += 1
    p = Path(directory) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + f"mock-image-{_IMG_SEQ[0]}".encode() * 8)
    return p


MATERIAL = {"material_id": "m-mock", "page_index": 2, "role": "tag_photos"}
CTX = {"source_type": "photo", "face_id": "正面"}


# ------------------------------------------------------- canned 模型输出 ----
# 模型风格：坐标 0—1000、markdown 围栏、含噪声行；一处 readable=false 却给了 value
#（校验层必须置空）、一处 readable=true 无值（行内回退）、一处越界 bbox。

GOOD_RAW = """```json
{
 "status": "ok",
 "text_lines": [
   {"text": "包装资料 / 正面", "bbox": [90, 40, 300, 64], "readable": true, "noise": true},
   {"text": "练习资料 · 请以指定规则和申报条件核验", "bbox": [90, 980, 452, 1046], "readable": true, "noise": true}
 ],
 "labels": [
   {"bbox": [100, 200, 420, 430], "carrier": "tag", "connected": true,
    "voided": false, "voided_uncertain": false, "boundary_uncertain": false,
    "fields": [
      {"name": "型号", "value": "EDU-753", "line": "型号：EDU-753",
       "bbox": [120, 220, 300, 260], "readable": true},
      {"name": "批次号", "value": null, "line": "批次号：B-12",
       "bbox": [120, 300, 300, 340], "readable": true}
    ]},
   {"bbox": [-20, 500, 1200, 700], "carrier": "outer_package", "connected": null,
    "voided": true, "voided_uncertain": false, "boundary_uncertain": true,
    "fields": [
      {"name": "材料编号", "value": "QLAB-999", "line": "材料编号：{MASK}",
       "bbox": [30, 520, 260, 560], "readable": false}
    ]}
 ],
 "shapes": [
   {"kind": "triangle", "bbox": [456, 505, 766, 800], "filled": false, "closed": true,
    "color": null, "count": null, "text_inside": null},
   {"kind": "dot", "bbox": [597, 686, 627, 716], "filled": true, "closed": true,
    "color": "blue", "count": null, "text_inside": null},
   {"kind": "circle", "bbox": [100, 800, 160, 860], "filled": false, "closed": true,
    "color": null, "count": 1, "text_inside": null}
 ],
 "matrix": {"rows": ["T1", "T2"], "cols": ["P470", "P438", "P279"],
   "cells": [
     {"r": 0, "c": 2, "state": "present", "bbox": [900, 300, 1100, 450]},
     {"r": 1, "c": 1, "state": "unreadable", "bbox": [560, 620, 760, 760]},
     {"r": 5, "c": 9, "state": "present", "bbox": [10, 10, 50, 50]}
   ]},
 "view": {"is_standard_front_view": true, "faces_shown": ["front"],
   "boundaries": {"top": true, "bottom": true, "left": true, "right": false}}
}
```"""

BAD_JSON_FIRST = "好的，以下是提取结果：\n```json\n{\"status\": \"ok\", \"labels\": [截断输出"

# JSON 合法但缺 4 个顶层键 + carrier/status 非法枚举
BAD_SEMANTIC_FIRST = json.dumps(
    {"status": "weird",
     "labels": [{"bbox": None, "carrier": "box", "connected": "yes",
                 "fields": [{"name": "型号", "value": "EDU-1", "line": "型号：EDU-1", "readable": True}]}]},
    ensure_ascii=False)

# JSON 合法、键齐备，但字段 readable=true 却 value=null 且 line 为空 → 无法回退
BAD_READABLE_FIRST = json.dumps(
    {"status": "ok", "text_lines": [],
     "labels": [{"bbox": None, "carrier": "outer_package", "connected": None,
                 "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
                 "fields": [{"name": "批号", "value": None, "line": "", "readable": True}]}],
     "shapes": [], "matrix": None, "view": None}, ensure_ascii=False)


def _assert_full_card(card, mock, cache, image):
    """(a) 卡结构/字段完整性 + 协议断言。"""
    ok("a_status", card["status"] == "ok")
    ok("a_meta", card["material_id"] == "m-mock" and card["page_index"] == 2
       and card["role"] == "tag_photos" and card["source_type"] == "photo")
    ok("a_pv", card["_pv"] == gateway.PROMPT_VERSION)

    lb0, lb1 = card["labels"]
    ok("a_carrier_tag", lb0["carrier"] == "tag" and lb0["connected"] is True)
    ok("a_label_flags", lb0["voided"] is False and lb0["boundary_uncertain"] is False)
    f0, f1 = lb0["fields"]
    ok("a_field_value", f0["value"] == "EDU-753" and f0["readable"] is True
       and f0["line"] == "型号：EDU-753")
    ok("a_field_bbox_norm", f0["bbox"] == [0.12, 0.22, 0.3, 0.26])  # 0-1000 → [0,1]
    ok("a_field_line_fallback", f1["value"] == "B-12" and f1["readable"] is True)
    ok("a_carrier_pkg", lb1["carrier"] == "outer_package" and lb1["connected"] is None)
    ok("a_voided", lb1["voided"] is True and lb1["boundary_uncertain"] is True)
    ok("a_bbox_clamped", lb1["bbox"] == [0.0, 0.5, 1.0, 0.7])  # 负值/超 1000 钳制
    ok("a_value_null_invariant", lb1["fields"][0]["value"] is None
       and lb1["fields"][0]["readable"] is False)  # 模型给的 QLAB-999 被强制置空

    kinds = [s["kind"] for s in card["shapes"]]
    ok("a_shapes_kinds", kinds == ["triangle", "dot", "circle"])
    dot = card["shapes"][1]
    ok("a_shapes_attrs", dot["filled"] is True and dot["closed"] is True and dot["color"] == "blue")
    ok("a_shapes_count", card["shapes"][2]["count"] == 1)

    mx = card["matrix"]
    ok("a_matrix_axes", mx["rows"] == ["T1", "T2"] and mx["cols"] == ["P470", "P438", "P279"])
    ok("a_matrix_filled", len(mx["cells"]) == 6)  # 2×3 全格
    st = {(c["r"], c["c"]): c["state"] for c in mx["cells"]}
    ok("a_matrix_states", st[(0, 2)] == "present" and st[(1, 1)] == "unreadable"
       and st[(0, 0)] == "absent" and st[(1, 2)] == "absent")  # 越界格丢弃，缺格补 absent
    p_bbox = next(c["bbox"] for c in mx["cells"] if (c["r"], c["c"]) == (0, 2))
    ok("a_matrix_bbox", p_bbox == [0.9, 0.3, 1.0, 0.45])  # 1100/1000 → 钳到 1.0

    v = card["view"]
    ok("a_view", v["is_standard_front_view"] is True and v["faces_shown"] == ["front"]
       and v["boundaries"]["right"] is False and v["boundaries"]["top"] is True)
    ok("a_view_face_seeded", v["face_id"] == "front")  # ctx face_id=正面 → 回填英文面名

    ok("a_text_lines", len(card["text_lines"]) == 2
       and all(t["noise"] for t in card["text_lines"]))
    inv = all((f["value"] is None) == (not f["readable"])
              for lb in card["labels"] for f in lb["fields"])
    ok("a_invariant_walk", inv)
    tl_bbox = card["text_lines"][1]["bbox"]
    ok("a_tl_bbox_clamp", tl_bbox == [0.09, 0.98, 0.452, 1.0])  # 1046 → 钳到 1.0

    # HTTP 协议：URL/鉴权/载荷/图像 base64（官方样例 model_call 同构）
    ok("a_calls_1", len(mock.requests) == 1)
    req = mock.requests[0]
    ok("a_url", req.full_url == "http://mock.local/v1/chat/completions")
    ok("a_auth", req.get_header("Authorization") == "Bearer mock-key")
    payload = json.loads(req.data.decode("utf-8"))
    ok("a_payload", payload["model"] == "mock-vlm" and payload["temperature"] == 0
       and payload["enable_thinking"] is False and payload["max_tokens"] == 8000)
    ok("a_json_mode", payload.get("response_format") == {"type": "json_object"})
    content = payload["messages"][0]["content"]
    ok("a_content_img", content[1]["type"] == "image_url"
       and content[1]["image_url"]["url"].startswith("data:image/png;base64,")
       and base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1]) == image.read_bytes())
    ok("a_content_prompt", content[0]["type"] == "text"
       and "carrier" in content[0]["text"] and "matrix" in content[0]["text"])

    ok("a_usage_log", len(gateway.USAGE_LOG) == 1
       and gateway.USAGE_LOG[0]["usage"]["total_tokens"] == 42
       and gateway.USAGE_LOG[0]["ok"] is True and gateway.USAGE_LOG[0]["model"] == "mock-vlm")
    ok("a_cache_memory", cache and next(iter(cache)).endswith(f"-mock-vlm-p{gateway.PROMPT_VERSION}"))


def _run_extract(cache=None):
    """GOOD_RAW 一次成功的标准跑法，返回 (card, mock, tmp)。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body(GOOD_RAW)]) as mock:
        card = gateway.extract_card(img, MATERIAL, CTX, None, None, cache=cache, model="mock-vlm")
    return card, mock, tmp


# ---------------------------------------------------------------- tests ----

def test_a_normal_extraction():
    cache = {}
    card, mock, tmp = _run_extract(cache=cache)
    _assert_full_card(card, mock, cache, (Path(tmp) / "img.png"))


def test_b1_retry_after_bad_json():
    """(b1) 首次坏 JSON → 回灌重试一次 → 成功。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body(BAD_JSON_FIRST), openai_body(GOOD_RAW)]) as mock:
        card = gateway.extract_card(img, MATERIAL, CTX, None, None, cache={}, model="mock-vlm")
        ok("b1_calls_2", len(mock.requests) == 2)
        second_prompt = json.loads(mock.requests[1].data.decode())["messages"][0]["content"][0]["text"]
        ok("b1_feedback_marker", "未通过结构校验" in second_prompt)
        ok("b1_feedback_error", "未找到 JSON 对象" in second_prompt)
        ok("b1_feedback_has_prompt", "carrier" in second_prompt and "matrix" in second_prompt)
    ok("b1_card_ok", card["labels"][0]["carrier"] == "tag")


def test_b2_retry_after_missing_keys():
    """(b2) 首次缺顶层键+非法枚举 → 回灌列出每个问题 → 成功。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body(BAD_SEMANTIC_FIRST), openai_body(GOOD_RAW)]) as mock:
        card = gateway.extract_card(img, MATERIAL, CTX, None, None, cache={}, model="mock-vlm")
        ok("b2_calls_2", len(mock.requests) == 2)
        p = json.loads(mock.requests[1].data.decode())["messages"][0]["content"][0]["text"]
        for k in ("text_lines", "shapes", "matrix", "view"):
            ok(f"b2_feedback_missing_{k}", f"缺少输出键 {k}" in p)
        ok("b2_feedback_carrier", "carrier 非法值 'box'" in p)
        ok("b2_feedback_status", "status 非法值" in p)
    ok("b2_card_ok", card["status"] == "ok" and card["matrix"]["rows"] == ["T1", "T2"])


def test_c_two_failures_bad_response():
    """(c) 两次都坏 → GatewayError(bad_response)，恰好 2 次 HTTP（重试 1 次不更多）。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body("完全不是JSON"), openai_body("[[{]]]")]) as mock:
        try:
            gateway.extract_card(img, MATERIAL, CTX, None, None, cache={}, model="mock-vlm")
            ok("c_raises", False, "未抛 GatewayError")
        except gateway.GatewayError as e:
            ok("c_error_code", e.error_code == "bad_response")
            ok("c_detail", "未找到 JSON 对象" in str(e))
        ok("c_calls_2", len(mock.requests) == 2)


def test_d_error_classification():
    """(d) 网关级故障分类：500→api_error、超时→timeout、无 content→bad_response、
    未配置→gateway_not_configured/model_not_configured（均不重试）。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    cases = [("http500", "api_error"), ("timeout", "timeout"),
             ('{"object": "list"}', "bad_response")]  # 无 choices.content 的 200 响应
    for step, want_code in cases:
        with mock_http([step]) as mock:
            try:
                gateway.extract_card(img, MATERIAL, CTX, None, None, cache={}, model="mock-vlm")
                ok(f"d_{want_code}_raises", False)
            except gateway.GatewayError as e:
                ok(f"d_code_{want_code}", e.error_code == want_code, f"got {e.error_code}")
            ok(f"d_no_retry_{want_code}", len(mock.requests) == 1)

    with mock_http([], set_base=False) as mock:
        try:
            gateway.chat("hi", "m")
            ok("d_gateway_cfg_raises", False)
        except gateway.GatewayError as e:
            ok("d_gateway_not_configured", e.error_code == "gateway_not_configured")
        ok("d_no_http_when_unconfigured", len(mock.requests) == 0)

    with mock_http([openai_body(GOOD_RAW)]) as mock:
        prev_model = gateway._MODEL["value"]
        gateway.set_model(None)
        try:
            try:
                gateway.extract_card(img, MATERIAL, CTX, None, None, model=None)
                ok("d_model_cfg_raises", False)
            except gateway.GatewayError as e:
                ok("d_model_not_configured", e.error_code == "model_not_configured")
            ok("d_no_http_when_no_model", len(mock.requests) == 0)
        finally:
            gateway.set_model(prev_model)


def test_e_readable_value_invariant():
    """(e) 不变量语义：readable=false → value 静默置空（修正不报错）；
    readable=true 却无值可回退 → 记校验问题、回灌重试后成功。"""
    issues = []
    mat = {"material_id": "m-e", "role": "package_photos"}
    raw = {"status": "ok", "text_lines": [],
           "labels": [{"bbox": None, "carrier": "outer_package", "connected": None,
                       "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
                       "fields": [
                           {"name": "材料编号", "value": "GHOST-1", "readable": False, "line": "材料编号：{MASK}"},
                           {"name": "批号", "value": None, "readable": True, "line": "批号：A1"},
                           {"name": "空字段", "value": None, "readable": True, "line": ""}]}],
           "shapes": [], "matrix": None, "view": None}
    card = gateway._normalize(raw, mat, {}, issues)
    fs = card["labels"][0]["fields"]
    ok("e_coerce_null", fs[0]["value"] is None and fs[0]["readable"] is False)  # 值被强制丢弃
    ok("e_line_fallback", fs[1]["value"] == "A1" and fs[1]["readable"] is True)
    ok("e_downgrade", fs[2]["readable"] is False and fs[2]["value"] is None)
    ok("e_issue_recorded", len(issues) == 1 and "空字段" in issues[0])

    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body(BAD_READABLE_FIRST), openai_body(GOOD_RAW)]) as mock:
        gateway.extract_card(img, MATERIAL, CTX, None, None, cache={}, model="mock-vlm")
        ok("e_retry_calls_2", len(mock.requests) == 2)
        p = json.loads(mock.requests[1].data.decode())["messages"][0]["content"][0]["text"]
        ok("e_retry_feedback", "未通过结构校验" in p and "批号" in p)


def test_f_bbox_normalization():
    """(f) bbox 规则：0-1000 归一、钳制、逆序/退化拒绝、非法类型拒绝。"""
    cases = [
        ([120, 220, 300, 260], [0.12, 0.22, 0.3, 0.26]),      # 0-1000 整数
        ([0.1, 0.2, 0.4, 0.8], [0.1, 0.2, 0.4, 0.8]),         # 已归一化浮点
        ([-20, 500, 1200, 700], [0.0, 0.5, 1.0, 0.7]),        # 越界钳制
        ([50, 50, 40, 60], None),                              # 逆序 → 拒绝
        ([0.1, 0.1, 0.1, 0.9], None),                          # 零宽退化 → 拒绝
        ([1500, 100, 1900, 400], None),                        # 钳制后逆序 → 拒绝
        ([1, 2, 3], None), ("not-a-bbox", None), (None, None),
    ]
    for v, want in cases:
        ok(f"f_bbox_{str(v)[:18]}", gateway._bbox(v) == want, f"got {gateway._bbox(v)}")

    issues = []
    raw = {"status": "ok", "text_lines": [],
           "labels": [{"bbox": [0, 0, 4000, 4000], "carrier": "tag", "connected": None,
                       "fields": [{"name": "型号", "value": "X", "readable": True,
                                   "bbox": [10, 20, 12, 30]}]}],
           "shapes": [{"kind": "dot", "bbox": [500, 500, 500, 500], "filled": True}],
           "matrix": None, "view": None}
    card = gateway._normalize(raw, {"material_id": "m-f", "role": "package_photos"}, {}, issues)
    ok("f_label_full_frame", card["labels"][0]["bbox"] == [0.0, 0.0, 1.0, 1.0])
    ok("f_field_rejected", card["labels"][0]["fields"][0]["bbox"] is None)  # 退化 → None
    ok("f_shape_rejected", card["shapes"][0]["bbox"] is None)


def test_g_cache():
    """(g) 磁盘缓存：第二次同图调用 0 次 HTTP；损坏缓存回退重取；键随模型变化。"""
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    with mock_http([openai_body(GOOD_RAW)], card_cache=tmp / "cache") as mock:
        c1 = gateway.extract_card(img, MATERIAL, CTX, None, None, model="mock-vlm")
        c2 = gateway.extract_card(img, MATERIAL, CTX, None, None, model="mock-vlm")
        ok("g_disk_1_http", len(mock.requests) == 1)
        ok("g_same_card", c1 == c2 and c1["status"] == "ok")
        key = hashlib.sha256(img.read_bytes()).hexdigest()
        cfile = Path(tmp) / "cache" / f"{key}-mock-vlm-p{gateway.PROMPT_VERSION}.json"
        ok("g_file_name", cfile.is_file(), str(list((Path(tmp) / "cache").glob("*"))))
        ok("g_file_pv", json.loads(cfile.read_text(encoding="utf-8"))["_pv"] == gateway.PROMPT_VERSION)
        cfile.write_text("not-json{{{", encoding="utf-8")  # 损坏 → 应回退 HTTP
        c3 = gateway.extract_card(img, MATERIAL, CTX, None, None, model="mock-vlm")
        ok("g_corrupt_fallback", len(mock.requests) == 2 and c3["status"] == "ok")
        c4 = gateway.extract_card(img, MATERIAL, CTX, None, None, model="mock-vlm-2")
        ok("g_model_key_split", len(mock.requests) == 3 and c4["status"] == "ok")
        ok("g_two_files", len(list((Path(tmp) / "cache").glob("*.json"))) == 2)

    # 内存缓存路径
    tmp2 = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img2 = make_image(tmp2)
    cache = {}
    with mock_http([openai_body(GOOD_RAW)]) as mock:
        gateway.extract_card(img2, MATERIAL, CTX, None, None, cache=cache, model="mock-vlm")
        gateway.extract_card(img2, MATERIAL, CTX, None, None, cache=cache, model="mock-vlm")
        ok("g_mem_1_http", len(mock.requests) == 1)
        ok("g_mem_key", len(cache) == 1)


def test_h_missing_image_and_perceive_path():
    """(h) 缺图前置检查 + perceive 路径 download_failed 卡 + 引擎转 error。"""
    import perceive
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp / "imgs", "ok.png")
    with mock_http([openai_body(GOOD_RAW)]) as mock:
        try:
            gateway.extract_card(tmp / "imgs" / "nope.png", MATERIAL, CTX, None, None,
                                 cache={}, model="mock-vlm")
            ok("h_raises", False)
        except gateway.GatewayError as e:
            ok("h_image_missing_code", e.error_code == "image_missing")
        ok("h_no_http", len(mock.requests) == 0)

    prev_policy = perceive._POLICY["model"]
    perceive._CACHE.clear()
    perceive.set_policy({"model": "mock-vlm"})
    try:
        task = {"audit_unit_id": "u-h",
                "materials": [
                    {"material_id": "m-miss", "relative_path": "imgs/missing.png",
                     "role": "package_photos", "page_index": 1},
                    {"material_id": "m-escape", "relative_path": "../escape.png",
                     "role": "package_photos", "page_index": 2},
                    {"material_id": "m-ok", "relative_path": "imgs/ok.png",
                     "role": "tag_photos", "page_index": 3}],
                "metadata": {"material_context":
                             {"m-ok": {"source_type": "photo", "face_id": "正面"}}}}
        traces = []
        with mock_http([openai_body(GOOD_RAW)]) as mock:
            cards = perceive._vlm_cards(task, str(tmp), None, traces)
        ok("h_three_cards", len(cards) == 3)
        for i, mid in enumerate(("m-miss", "m-escape")):
            c = cards[i]
            ok(f"h_dl_failed_{mid}", c["status"] == "download_failed"
               and c["material_id"] == mid and c["labels"] == [] and c["shapes"] == []
               and c["matrix"] is None and c["view"] is None and c["page_index"] == i + 1)
        ok("h_ok_card", cards[2]["status"] == "ok"
           and cards[2]["labels"][0]["carrier"] == "tag"
           and cards[2]["view"]["face_id"] == "front")
        ok("h_http_once", len(mock.requests) == 1)
        ok("h_trace", traces and traces[0]["backend"] == "vlm"
           and traces[0]["material_id"] == "m-ok")

        import engine.helpers as H
        from engine.evaluator import EngineError
        try:
            H.check_download_failed(cards)
            ok("h_engine_error", False, "download_failed 未被引擎转为 error")
        except EngineError as e:
            ok("h_engine_error", e.error_code == "download_failed")
    finally:
        perceive.set_policy({"model": prev_policy})
        perceive._CACHE.clear()
        gateway.set_model(prev_policy)


def test_i_prompt_schema_keywords():
    """(i) prompt 必须包含引擎消费的全部视觉字段关键词（防 schema 删减）。"""
    prompt = gateway._build_prompt({"role": "tag_photos"},
                                   {"source_type": "photo", "face_id": "正面"})
    keywords = [
        # labels 视觉三态字段
        "carrier", "connected", "voided", "boundary_uncertain",
        # shapes / matrix / view
        "shapes", "matrix", "view", "faces_shown", "is_standard_front_view",
        "boundaries", "filled", "closed", "text_inside", "kind",
        "present", "unreadable",
        # 卡整体
        "status", "text_lines", "labels", "bbox", "readable", "noise",
        # 枚举值
        "outer_package", "tag", "document", "circle", "triangle", "square",
        "star", "dot", "seal", "qr", "barcode", "other",
    ]
    for kw in keywords:
        ok(f"i_prompt_{kw}", kw in prompt)
    ok("i_prompt_coords", "0—1000" in prompt and "[x1,y1,x2,y2]" in prompt)
    ok("i_prompt_invariant", "value=null 必须且只能伴随 readable=false" in prompt)
    ok("i_prompt_face_hint", "视图=front" in prompt)  # ctx 正面 → 英文面名
    ok("i_prompt_role", "材料角色：tag_photos" in prompt)
    # prompt 枚举与解析器白名单一致
    ok("i_prompt_carriers_closed", all(c in prompt for c in
                                       ("outer_package", "tag", "document")))
    ok("i_prompt_kinds_closed", all(k in prompt for k in gateway._KINDS))
    # prompt 版本进缓存键：schema 改动必须 bump 版本，旧盘缓存自动失效
    tmp = Path(tempfile.mkdtemp(prefix="o2gwm-"))
    img = make_image(tmp)
    ok("i_cache_key_version", gateway._cache_key(img, "m").endswith(f"-m-p{gateway.PROMPT_VERSION}"))


# ---------------------------------------------------------------- main ----

def main():
    test_a_normal_extraction()
    test_b1_retry_after_bad_json()
    test_b2_retry_after_missing_keys()
    test_c_two_failures_bad_response()
    test_d_error_classification()
    test_e_readable_value_invariant()
    test_f_bbox_normalization()
    test_g_cache()
    test_h_missing_image_and_perceive_path()
    test_i_prompt_schema_keywords()
    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()
