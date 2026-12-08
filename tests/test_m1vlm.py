"""M1-vlm 离线验收：mock 网关下 感知→校验→引擎→协议 全链路。

真实网络调用不进测试：fake_chat 按图片文件名返回手工构造的"模型风格"原始输出
（0-1000 坐标、含噪声行、markdown 围栏、首坏 JSON 触发回灌重试），覆盖
fields / labels(分标签) / shapes / matrix 四类抽取路径与确定性校验不变量。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")

WANT = [("R010", "主型号匹配"), ("R021", "分标签"),
        ("R026", "三角单点"), ("R050", "矩阵关系恢复 match")]

CALLS = []          # (attempt_messages_tail, image_name)
RESPONSES = {}      # image file name -> [text, ...]（多条=重试序列）


def fake_chat(messages, model, images=(), max_tokens=4096, timeout=300, **kw):
    name = Path(images[0]).name
    CALLS.append((messages[-120:], name))
    seq = RESPONSES[name]
    return seq.pop(0) if len(seq) > 1 else seq[0]


# ------------------------------------------------------- canned 模型输出 ----

def _noise_banner():
    return [
        {"text": "包装资料 / 正面", "bbox": [90, 100, 300, 140], "readable": True, "noise": True},
        {"text": "档案 586399", "bbox": [840, 118, 951, 143], "readable": True, "noise": True},
        {"text": "运输记录 754044   批次备注 K56", "bbox": [90, 933, 430, 962], "readable": True, "noise": True},
        {"text": "练习资料 · 请以指定规则和申报条件核验", "bbox": [90, 1020, 452, 1046], "readable": True, "noise": True},
    ]


R010_CARD = {  # 一张标签两字段；声明型号 EDU-753 = 主型号 → pass
    "status": "ok",
    "text_lines": [
        {"text": "主型号：EDU-753", "bbox": [137, 192, 324, 238], "readable": True, "noise": False},
        {"text": "兼容型号：EDU-268", "bbox": [137, 259, 346, 306], "readable": True, "noise": False},
    ] + _noise_banner(),
    "labels": [{"bbox": [160, 178, 1180, 420], "carrier": "outer_package", "connected": None,
                "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
                "fields": [
                    {"name": "主型号", "value": "EDU-753", "line": "主型号：EDU-753",
                     "bbox": [137, 192, 324, 238], "readable": True},
                    {"name": "兼容型号", "value": "EDU-268", "line": "兼容型号：EDU-268",
                     "bbox": [137, 259, 346, 306], "readable": True}]}],
    "shapes": [], "matrix": None,
    "view": {"is_standard_front_view": True, "face_id": None, "faces_shown": ["front"],
             "boundaries": {"top": True, "bottom": True, "left": True, "right": True}},
}

R021_CARD = {  # 两张独立标签各一字段 → R021 分标签 reject
    "status": "ok",
    "text_lines": [
        {"text": "型号：EDU-753", "bbox": [116, 182, 281, 229], "readable": True, "noise": False},
        {"text": "材料编号：QLAB-753826", "bbox": [116, 250, 375, 296], "readable": True, "noise": False},
    ] + _noise_banner(),
    "labels": [
        {"bbox": [156, 188, 1220, 252], "carrier": "outer_package", "connected": None,
         "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
         "fields": [{"name": "型号", "value": "EDU-753", "line": "型号：EDU-753",
                     "bbox": [116, 182, 281, 229], "readable": True}]},
        {"bbox": [156, 262, 1220, 326], "carrier": "outer_package", "connected": None,
         "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
         "fields": [{"name": "材料编号", "value": "QLAB-753826", "line": "材料编号：QLAB-753826",
                     "bbox": [116, 250, 375, 296], "readable": True}]},
    ],
    "shapes": [], "matrix": None,
    "view": {"is_standard_front_view": True, "face_id": None, "faces_shown": ["front"],
             "boundsries": None, "boundaries": {"top": True, "bottom": True, "left": True, "right": True}},
}

R026_CARD = {  # 空标签盒 + 闭合三角轮廓内一个实心点 → pass
    "status": "ok",
    "text_lines": _noise_banner(),
    "labels": [{"bbox": [118, 238, 1290, 312], "carrier": "outer_package", "connected": None,
                "voided": False, "voided_uncertain": False, "boundary_uncertain": False,
                "fields": []}],
    "shapes": [
        {"kind": "triangle", "bbox": [456, 505, 766, 800], "filled": False, "closed": True,
         "color": None, "count": None, "text_inside": None},
        {"kind": "dot", "bbox": [597, 686, 627, 716], "filled": True, "closed": True,
         "color": None, "count": None, "text_inside": None},
    ],
    "matrix": None,
    "view": {"is_standard_front_view": True, "face_id": None, "faces_shown": ["front"],
             "boundaries": {"top": True, "bottom": True, "left": True, "right": True}},
}

_R = ["T1", "T2", "T3"]
_C = ["P470", "P438", "P279"]


def _mx_cell(r, c):
    return {"r": r, "c": c, "state": "present",
            "bbox": [c * 300 + 200, r * 220 + 300, c * 300 + 400, r * 220 + 450]}


R050_CARD = {  # 声明 T1→P279 T2→P438 T3→P470；点格 (0,2)(1,1)(2,0) 一致 → pass
    "status": "ok",
    "text_lines": [
        {"text": "证明文件 / 完整组件对应矩阵", "bbox": [104, 116, 470, 144], "readable": True, "noise": True},
        {"text": "组件编号为行，型号为列。网格内每个黑点表示一条对应记录。", "bbox": [104, 176, 700, 200],
         "readable": True, "noise": True},
        {"text": "空白表示无记录；斜纹单元格不可读。不能假设图中记录一定符合申报。", "bbox": [104, 210, 700, 234],
         "readable": True, "noise": True},
        {"text": "T1", "bbox": [195, 385, 220, 404], "readable": True, "noise": False},
        {"text": "T2", "bbox": [195, 608, 220, 627], "readable": True, "noise": False},
        {"text": "T3", "bbox": [195, 830, 220, 850], "readable": True, "noise": False},
        {"text": "P470", "bbox": [410, 252, 460, 270], "readable": True, "noise": False},
        {"text": "P438", "bbox": [775, 252, 825, 270], "readable": True, "noise": False},
        {"text": "P279", "bbox": [1140, 252, 1190, 270], "readable": True, "noise": False},
    ],
    "labels": [],
    "shapes": [],
    "matrix": {"rows": _R, "cols": _C,
               "cells": [_mx_cell(0, 2), _mx_cell(1, 1), _mx_cell(2, 0)]},
    "view": {"is_standard_front_view": None, "face_id": None, "faces_shown": None,
             "boundaries": {"top": None, "bottom": None, "left": None, "right": None}},
}

BAD_FIRST = "好的，以下是提取结果：\n```json\n{\"status\": \"ok\", \"labels\": [截断输出"
RESPONSES_BY_RULE = {"R010": R010_CARD, "R021": R021_CARD,
                     "R026": R026_CARD, "R050": R050_CARD}


# ------------------------------------------------------------ fixtures ----

@pytest.fixture()
def vlm_env(monkeypatch):
    """mock 网关 + 隔离缓存 + 4 单元子集输入目录。"""
    import gateway
    import perceive
    monkeypatch.setattr(gateway, "chat", fake_chat)
    monkeypatch.setenv("O2_PERCEIVE_BACKEND", "vlm")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://mock.local/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    monkeypatch.delenv("O2_CARD_CACHE", raising=False)
    perceive._CACHE.clear()
    perceive._POLICY["model"] = None
    CALLS.clear()
    RESPONSES.clear()

    tasks = {t["audit_unit_id"]: t for t in
             (json.loads(x) for x in (PKG / "inputs/audit_inputs.jsonl").read_text(encoding="utf-8").splitlines() if x.strip())}
    golds = [json.loads(x) for x in (PKG / "references/audit_gold.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    chosen, want_ids = [], set()
    for g in golds:
        key = (g["rule_id"], g.get("case_name"))
        if key in WANT:
            chosen.append((tasks[g["audit_unit_id"]], g))
            want_ids.add(g["audit_unit_id"])
    assert len(chosen) == 4, [g["rule_id"] + str(g.get("case_name")) for g in chosen]

    tmp = Path(tempfile.mkdtemp(prefix="o2vlm-"))
    idir = tmp / "inputs"
    idir.mkdir()
    rows = []
    for t, g in chosen:
        rows.append(t)
        for m in t["materials"]:
            src = PKG / "inputs" / m["relative_path"]
            dst = idir / m["relative_path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dst)
            RESPONSES[Path(m["relative_path"]).name] = [
                BAD_FIRST, "```json\n" + json.dumps(RESPONSES_BY_RULE[t["rule_id"]], ensure_ascii=False) + "\n```"]
    (idir / "subset.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in rows), encoding="utf-8")
    (tmp / "gold.jsonl").write_text(
        "\n".join(json.dumps(g, ensure_ascii=False) for _, g in chosen), encoding="utf-8")
    return {"tmp": tmp, "idir": idir, "subset": idir / "subset.jsonl",
            "gold": tmp / "gold.jsonl", "tasks": tasks}


def _build(vlm_env, model="mock-vlm"):
    import argparse
    import iox
    from commands.build_cmd import run as build_run
    cfg = {"general": "g", "supplement": "s", "model": model}
    cfgp = vlm_env["tmp"] / "config.json"
    cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    out = vlm_env["tmp"] / "build"
    build_run(argparse.Namespace(rules=str(ROOT / "data/rules/rules.jsonl"),
                                 config=str(cfgp), out=str(out)))
    return out


# ---------------------------------------------------------------- tests ----

def test_normalizer_invariants():
    """校验层不变量：readable/value 互锁、bbox 归一化、封闭枚举、矩阵补格。"""
    import gateway as gw
    issues = []
    mat = {"material_id": "m1", "page_index": 1, "role": "package_photos"}
    raw = {
        "status": "ok",
        "text_lines": [{"text": "型号：{MASK}", "bbox": [10, 20, 300, 60],
                        "readable": False, "noise": False}],
        "labels": [{"carrier": "weird_value", "connected": "yes",
                    "fields": [
                        {"name": "型号", "value": "EDU-9", "readable": False, "line": "型号：{MASK}"},   # 值必须清空
                        {"name": "批号", "readable": True, "line": "批号：A1", "bbox": [5, 5, 90, 30]},   # 值从行回退
                        {"name": "空字段", "readable": True, "value": None, "line": ""},                 # 行回退失败 → false
                    ]}],
        "shapes": [{"kind": "hexagon", "bbox": [0, 0, 4000, 4000], "filled": 1}],
        "matrix": {"rows": ["T1", "T2"], "cols": ["P1", "P2", "P3"],
                   "cells": [{"r": 0, "c": 1, "state": "present"},
                             {"r": 1, "c": 2, "state": "unreadable"},
                             {"r": 5, "c": 9, "state": "present"}]},
    }
    card = gw._normalize(raw, mat, {"source_type": "photo"}, issues)

    f = card["labels"][0]["fields"]
    assert f[0]["value"] is None and f[0]["readable"] is False          # 不变量 1
    assert f[1]["value"] == "A1" and f[1]["readable"] is True            # 行内回退
    assert f[2]["readable"] is False and f[2]["value"] is None           # 无法回退 → 诚实不可读
    assert card["labels"][0]["carrier"] is None                          # 封闭枚举
    assert card["labels"][0]["connected"] is None                        # 非布尔 → None
    s = card["shapes"][0]
    assert s["kind"] == "other" and s["bbox"] == [0.0, 0.0, 1.0, 1.0] and s["filled"] is None
    mx = card["matrix"]
    states = {(c["r"], c["c"]): c["state"] for c in mx["cells"]}
    assert len(mx["cells"]) == 6                                         # 2×3 全格补齐
    assert states[(0, 1)] == "present" and states[(1, 2)] == "unreadable"
    assert states[(0, 0)] == "absent" and states[(1, 1)] == "absent"
    tl = card["text_lines"][0]
    assert tl["readable"] is False and tl["bbox"] == [0.01, 0.02, 0.3, 0.06]
    assert len(issues) >= 2                                              # 非法值被记录


def test_e2e_vlm_backend(vlm_env):
    """子集 4 单元：感知(mock)→校验→引擎→infer 输出，全部与 gold 一致。"""
    import argparse
    import iox
    import perceive
    from commands.infer_cmd import run as infer_run
    from quality import metric

    bdir = _build(vlm_env)
    policy = iox.load_json(bdir / "engine" / "policy.json")
    assert policy["model"] == "mock-vlm"
    perceive.set_policy(policy)

    pred = vlm_env["tmp"] / "pred.jsonl"
    infer_run(argparse.Namespace(input=str(vlm_env["subset"]), artifacts=str(bdir),
                                 out=str(pred)))
    preds = {p["audit_unit_id"]: p for p in iox.rows(pred)}
    golds = {g["audit_unit_id"]: g for g in iox.rows(vlm_env["gold"])}
    assert len(preds) == 4
    bad = {g["rule_id"] + str(g.get("case_name")):
           (preds[uid]["label"], g["label"])
           for uid, g in golds.items() if preds[uid]["label"] != g["label"]}
    assert not bad, bad

    m = metric(list(golds.values()), list(preds.values()),
               [vlm_env["tasks"][uid] for uid in golds])
    assert m["accuracy"] == 1.0, {k: m[k] for k in ("accuracy", "quality")}

    # 重试回灌确实发生：R021 首输出为坏 JSON，第二次消息带校验问题反馈
    retry_calls = [c for c in CALLS if "未通过结构校验" in c[0]]
    assert len(retry_calls) == 4, f"每张图应恰好一次回灌重试，实际 {len(retry_calls)}"

    # 缓存内事实卡不变量 + vlm trace
    cards = list(perceive._CACHE.values())
    assert len(cards) == 4
    for c in cards:
        for lb in c["labels"]:
            for f in lb["fields"]:
                assert (f["value"] is None) == (not f["readable"])
                if f["bbox"]:
                    assert all(0 <= v <= 1 for v in f["bbox"])
    traces = iox.rows(str(pred) + ".trace.jsonl")
    assert traces and all(t["backend"] == "vlm" for t in traces)


def test_bad_response_after_two_failures(vlm_env, monkeypatch):
    """两次都是坏 JSON → honest GatewayError(bad_response)→infer 落 error 记录。"""
    import argparse
    import iox
    import perceive
    from commands.infer_cmd import run as infer_run

    bdir = _build(vlm_env)
    perceive.set_policy(iox.load_json(bdir / "engine" / "policy.json"))
    for name in list(RESPONSES):
        RESPONSES[name] = ["完全不是JSON", "也不是JSON"]

    pred = vlm_env["tmp"] / "pred2.jsonl"
    infer_run(argparse.Namespace(input=str(vlm_env["subset"]), artifacts=str(bdir),
                                 out=str(pred)))
    preds = iox.rows(pred)
    assert len(preds) == 4
    assert all(p["execution_status"] == "error" and p["label"] is None and
               p["error_code"] == "bad_response" for p in preds)


if __name__ == "__main__":
    # python 直跑不执行任何用例（用例依赖 pytest monkeypatch 夹具），此前是静默
    # 退出 0；现显式打印 SKIP 原因。整条感知管道的离线 mock 覆盖已由纯脚本
    # tests/test_gateway_mock.py 承担；本文件的 e2e 用 pytest 运行。
    print("SKIP: M1-vlm 用例依赖 pytest monkeypatch 夹具，python 直跑不执行用例；"
          "真实网关链路需 OPENAI_BASE_URL/OPENAI_API_KEY（测试不调真实 API）。"
          "离线 mock 全链路见 tests/test_gateway_mock.py；"
          "本文件请用 python -m pytest tests/test_m1vlm.py 运行。")
    sys.exit(0)


def test_extract_crash_is_honest_not_ok(monkeypatch):
    """审查回归钉：抽取意外异常必须落 unreadable_image，绝不能 ok+空内容（假 reject 风险）。"""
    import gateway
    import perceive

    monkeypatch.setenv("O2_PERCEIVE_BACKEND", "vlm")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://mock.local/v1")
    perceive._POLICY["model"] = "mock"
    monkeypatch.setattr(gateway, "extract_card",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("归一化意外崩溃")))

    import tempfile
    PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")
    tmp = Path(tempfile.mkdtemp(prefix="o2crash-"))
    (tmp / "assets" / "s1").mkdir(parents=True)
    shutil.copy(PKG / "inputs/assets/s0bfece19afd4b3741c99ae0e94d461e8/f70f07ca4194252a6132e5562ecb54e29.png",
                tmp / "assets/s1/real.png")
    task = {"audit_unit_id": "u_crash", "rule_id": "R007", "rule_version": "3.0",
            "materials": [{"material_id": "m1", "role": "package_photos",
                           "relative_path": "assets/s1/real.png", "page_index": 1}],
            "metadata": {}}
    traces = []
    cards = perceive.fact_cards(task, str(tmp), {}, traces)
    assert cards[0]["status"] == "unreadable_image", cards[0]
    assert "归一化" in cards[0]["extract_error"]
    # 引擎视角：该卡不参与字段检索 → 走"无可用材料"的诚实路径而非假 reject
    from engine.helpers import cards_of, PKG_ROLES
    assert cards_of(cards, PKG_ROLES) == []
