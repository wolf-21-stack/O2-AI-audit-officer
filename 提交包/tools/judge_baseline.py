"""基线对比实验：LLM 端到端裁判（业界直觉方案） vs 本系统引擎裁决。

把「规则喂给模型+看图+模型终审」这个最自然的方案真实实现出来，在 64 开发
单元上跑分，并对其中的近似重复单元（对照族）做重复推理测漂移率。
对基线从宽：规则原文精确注入（模拟完美检索）、总则要点、申报信息全给、
json_mode 强制、temperature=0。

用法：python tools/judge_baseline.py [--repeats]
  主跑：64 单元各 1 次 → accuracy/quality vs gold，对比引擎 vlm 后端
  --repeats：对 12 个对照/ambiguous 敏感单元各再加 3 次 → 统计同单元翻脸率
"""
import base64
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("OPENAI_BASE_URL", os.environ.get("LLM_BASE_URL", ""))
os.environ.setdefault("OPENAI_API_KEY", os.environ.get("LLM_API_KEY", ""))

import gateway  # noqa: E402
import urllib.request

from iox import rows  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")
MODEL = os.environ.get("O2_VLM_MODEL", "deepseek-flash")
RULES = {r["rule_id"] + "@" + r["version"]: r["rule_text"]
         for r in rows(ROOT / "data/rules/rules.jsonl")}
GENERAL = json.load(open(ROOT / "data/rules/config.json", encoding="utf-8"))["general"]

PROMPT_TMPL = """你是商品审核员。依据以下规则判定该审核单元。

【本条规则原文（{rule_id}）】
{rule_text}

【总则要点】
{general_digest}

【申报信息】
{metadata}

【材料图】见附图（共{n_img}张）。

判定纪律：
- pass=已确认该规则全部适用要求满足，或该规则明确不适用；
- reject=该规则适用且有充分证据证明至少一项要求不满足；
- ambiguous=影响结论的证据、适用条件或规则语义不足，无法形成确定结论。不确定时必须判 ambiguous，不要硬猜。
- 注意总则优先级：若有已证实的不满足项，其他未知项不把 reject 改成 ambiguous。

只输出 JSON：{{"label":"pass|reject|ambiguous","applicability":"applicable|not_applicable|unknown","reason":"不超过60字"}}"""

GENERAL_DIGEST = """三态结论：pass/reject/ambiguous（ambiguous=证据或语义不足，不是程序失败）。
适用性 applicability 独立字段：明确不适用→label=pass 且 applicability=not_applicable；适用性未知→applicability=unknown 且 label=ambiguous。
默认执行顺序：先适用性→规则内冲突/例外优先级→已证实的不满足项→影响结论的未知项→全部满足。已知决定性违规优先于未知。
文本先 NFKC 归一化；日期 YYYY-MM-DD 真实公历；数值精确比较；型号比较忽略大小写/空格/连字符但不把 O/0、I/1 视为等价。
缺失只有在完整清晰规定检查范围可见时才认定不满足；不可读≠缺失；材料未提交与下载失败分开。"""

REPEAT_UNITS = None  # --repeats 时按对照族选取


def _b64(p):
    return "data:image/png;base64," + base64.b64encode(Path(p).read_bytes()).decode()


def judge_one(task, repeat_tag=""):
    rule_text = RULES[task["rule_id"] + "@" + task["rule_version"]]
    md = {k: v for k, v in (task.get("metadata") or {}).items() if k != "material_context"}
    imgs = [PKG / "inputs" / m["relative_path"] for m in task["materials"]]
    prompt = PROMPT_TMPL.format(rule_id=task["rule_id"], rule_text=rule_text,
                                general_digest=GENERAL_DIGEST,
                                metadata=json.dumps(md, ensure_ascii=False),
                                n_img=len(imgs))
    try:
        text = gateway.chat(prompt, MODEL, images=imgs, max_tokens=2500, json_mode=True)
        i, j = text.find("{"), text.rfind("}")
        obj = json.loads(text[i:j + 1])
        label = obj.get("label")
        if label not in ("pass", "reject", "ambiguous"):
            label = "INVALID"
        return {"audit_unit_id": task["audit_unit_id"], "label": label,
                "reason": str(obj.get("reason", ""))[:100], "repeat": repeat_tag}
    except Exception as e:
        return {"audit_unit_id": task["audit_unit_id"], "label": "ERROR",
                "reason": f"{type(e).__name__}: {str(e)[:80]}", "repeat": repeat_tag}


def main():
    gateway.set_model(MODEL)
    tasks = [json.loads(x) for x in (PKG / "inputs/audit_inputs.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    golds = {g["audit_unit_id"]: g for g in rows(PKG / "references/audit_gold.jsonl")}
    out_path = ROOT / "tools" / "_judge_baseline.jsonl"

    mode_repeats = "--repeats" in sys.argv
    if not mode_repeats:
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=6) as ex:
            preds = list(ex.map(judge_one, tasks))
        out_path.write_text("\n".join(json.dumps(p, ensure_ascii=False) for p in preds), encoding="utf-8")
        n_ok = sum(1 for p in preds if p["label"] == golds[p["audit_unit_id"]]["label"])
        n_err = sum(1 for p in preds if p["label"] == "ERROR")
        # 分 label 看
        from collections import Counter
        confusion = Counter((golds[p["audit_unit_id"]]["label"], p["label"]) for p in preds)
        print(f"LLM 端到端裁判基线（对宽设置：规则精确注入+总则要点+json_mode）")
        print(f"  label 正确 {n_ok}/64 | error {n_err} | 耗时 {time.monotonic()-t0:.0f}s")
        print("  混淆 (gold→pred):", dict(confusion))
        amb_gold = [p for p in preds if golds[p["audit_unit_id"]]["label"] == "ambiguous"]
        amb_right = sum(1 for p in amb_gold if p["label"] == "ambiguous")
        print(f"  ambiguous 识别率: {amb_right}/{len(amb_gold)}（该认不敢认的题，模型认了几道）")
    else:
        # 对照/ambiguous 敏感单元：R021 全 4 case + R010 全 4 + R050 矩阵 4
        want_fams = [("R021", None), ("R010", None)]
        picks = [t for t in tasks if t["rule_id"] in ("R021", "R010")]
        picks += [t for t in tasks if t["rule_id"] == "R050"
                  and "矩阵" in (golds[t["audit_unit_id"]].get("case_name") or "")]
        all_runs = {t["audit_unit_id"]: [] for t in picks}
        jobs = [(t, f"r{k}") for t in picks for k in range(4)]  # 共 4 次含主跑重跑
        with ThreadPoolExecutor(max_workers=6) as ex:
            for p in ex.map(lambda a: judge_one(a[0], a[1]), jobs):
                all_runs[p["audit_unit_id"]].append(p["label"])
        flips = {uid: ls for uid, ls in all_runs.items() if len(set(ls)) > 1}
        n_stable = len(all_runs) - len(flips)
        print(f"同单元重复推理 4 次（{len(picks)} 个对照敏感单元）")
        print(f"  结论稳定 {n_stable}/{len(picks)} | 翻脸 {len(flips)}")
        for uid, ls in flips.items():
            print(f"   翻脸: {golds[uid]['rule_id']} {golds[uid].get('case_name')} → {ls} (gold={golds[uid]['label']})")
        (ROOT / "tools" / "_judge_repeats.json").write_text(
            json.dumps({golds[u]["rule_id"] + "@" + str(golds[u].get("case_name")): ls
                        for u, ls in all_runs.items()}, ensure_ascii=False, indent=1),
            encoding="utf-8")


if __name__ == "__main__":
    main()
