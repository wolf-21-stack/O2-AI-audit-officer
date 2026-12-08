"""提交材料审计修复：概述压60字/删模板提示/token口径/README布局说明/打包含PDF。"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ① 作品说明单：删模板提示语、压缩概述到 60 字内、token 口径对齐
p = ROOT / "提交材料/作品说明单.md"
s = p.read_text(encoding="utf-8")
old_summary = "针对自然语言规则的可回查自动审核，采用模型只感知、代码裁决架构，62 条规则全编译，64 单元双后端结论 100% 正确。"
new_summary = "针对自然语言规则的可回查自动审核，以模型感知、代码裁决架构完成62条规则全编译，64单元双后端结论100%正确。"
assert old_summary in s, "概述原文未找到"
s = s.replace(old_summary, new_summary)
s = s.replace("64 单元约 10 分钟、约 25 万 token）", "64 单元约 10 分钟、约 25—55 万 token（按实测样本推导））")
p.write_text(s, encoding="utf-8")
n = len(new_summary)
print(f"新概述 {n} 字", "OK" if n <= 60 else "FAIL")
assert n <= 60

# ② README 增加提交包布局说明
note = """

## 提交包说明（提交包/ 目录布局）

净版提交包由 `python tools/make_submission.py` 一键产出：
- `artifacts/build/` 净版构建（62 条编译、B001 双版本 SOP、台账、policy，基于 config.vlm.json）
- `artifacts/outputs/` 正式 vlm 推理 predictions.jsonl(+trace) 与官方标注样例 annotations.jsonl
- `artifacts/evidence/` 基线对比实验与变异审计证据
- `提交材料/` 作品说明单、AI 协作记录、方案报告 PDF
- 复现命令见作品说明单第 06 节；包内 `python -m pytest tests/ -q` 可离线自检（40 项）
"""
r = ROOT / "README.md"
t = r.read_text(encoding="utf-8")
if "提交包说明" not in t:
    r.write_text(t.rstrip() + note, encoding="utf-8")
print("README 布局说明: OK")

# ③ make_submission 打包时带上正式版 PDF
mp = ROOT / "tools/make_submission.py"
ms = mp.read_text(encoding="utf-8")
anchor = '    shutil.copy2(ROOT / "data/feedback.example.json", OUT / "data/feedback.example.json")'
add = anchor + """
    pdf = ROOT / "提交材料/方案报告.pdf"
    if pdf.is_file():
        (OUT / "提交材料").mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, OUT / "提交材料/方案报告.pdf")"""
if "方案报告.pdf" not in ms:
    assert anchor in ms, "anchor not found"
    mp.write_text(ms.replace(anchor, add), encoding="utf-8")
print("make_submission 含 PDF: OK")
