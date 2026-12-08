"""作品说明单排版压缩（正则稳健版，幂等）。"""
import re
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "提交材料/作品说明单.md"
s = p.read_text(encoding="utf-8")
changes = 0

# ① ⑤ 步压缩：⑤ 真看图模式... 直到 <br>⑥（正则跨过任意中间文本）
pat5 = re.compile(r"⑤ 真看图模式：.*?<br>⑥", re.S)
if pat5.search(s):
    s = pat5.sub("⑤ 真看图：config 换 `data/rules/config.vlm.json` + 设 `LLM_BASE_URL`/`LLM_API_KEY`（约 10 分钟）<br>⑥", s, count=1)
    changes += 1

# ② 感知泛化条目压缩（若仍是长版）
long2 = "- **感知泛化未验证**：开发集为统一版式合成图；隐藏集若版式差异大，字段漏抽率会上升——漏抽在架构里落为 ambiguous（丢 U 分）而非错判（丢双份），失败模式有界但存在。"
short2 = "- **感知泛化**：隐藏集版式更野时漏抽率上升——漏抽落为 ambiguous（丢 U 分）而非错判（丢双份），失败有界。"
if long2 in s:
    s = s.replace(long2, short2)
    changes += 1

# ③ ③ 步构建命令瘦身
pat3 = re.compile(r"③ `python app\.py build[^\n]*?--out build`")
if pat3.search(s):
    s = pat3.sub("③ `python app.py build --rules data/rules/rules.jsonl --config data/rules/config.json --out build`", s, count=1)
    changes += 1

p.write_text(s, encoding="utf-8")
print(f"压缩完成：{changes} 处")
