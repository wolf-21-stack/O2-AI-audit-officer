"""方案报告 PDF 渲染（读 md 底稿 → HTML → Edge 无头打印）。

底稿（可直接编辑，改完重跑本脚本即出新 PDF）：
  提交材料/作品说明单.md    ← 第 1—2 页
  提交材料/方案报告正文.md  ← 正文各章，每个 `# 一级标题` 独占一页

用法：python tools/make_report_pdf.py
输出：提交材料/方案报告.pdf（要求 ≤10 页，脚本自动断言）
"""
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
MATERIAL = ROOT / "提交材料"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

css = """
@page { size: A4; margin: 13mm 13mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "Segoe UI", sans-serif; font-size: 10pt; line-height: 1.42; color: #1a1e26; margin: 0; }
h1 { font-size: 14pt; color: #0b4ea2; border-bottom: 2px solid #0b4ea2; padding-bottom: 3px; margin: 0 0 8px; }
h2 { font-size: 12pt; color: #0b4ea2; margin: 12px 0 6px; }
table { width: 100%; border-collapse: collapse; font-size: 8.5pt; margin: 6px 0; }
th, td { border: 1px solid #b9c2d0; padding: 3px 5px; text-align: left; vertical-align: top; }
th { background: #e8eef7; }
code, pre { font-family: Consolas, monospace; font-size: 8.5pt; background: #f2f4f8; border-radius: 3px; }
pre { padding: 6px 8px; white-space: pre-wrap; }
.page-break { page-break-before: always; }
.cover-note { color: #555; font-size: 9pt; margin-bottom: 8px; }
"""


def md2html(md_text):
    return markdown.markdown(md_text, extensions=["tables", "fenced_code"])


def split_sections(body_md):
    """按 `# 一级标题` 切章，每章独立分页。"""
    parts = re.split(r"\n(?=# )", "\n" + body_md.strip())
    out = []
    for part in parts:
        if not part.strip():
            continue
        m = re.match(r"#\s*(.+?)\n(.*)", part.strip(), re.S)
        title = m.group(1).strip()
        html = md2html(m.group(2))
        out.append(f'<div class="section page-break"><h1>{title}</h1>{html}</div>')
    return out


def main():
    sheet = (MATERIAL / "作品说明单.md").read_text(encoding="utf-8")
    body_md = (MATERIAL / "方案报告正文.md").read_text(encoding="utf-8")
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>SHEIN AI 创新挑战赛 · O2 方案报告</title><style>{css}</style></head><body>
<div class="cover-note">SHEIN AI 创新挑战赛 · 赛题 O2 AI 商品审核官 · 方案报告（第 1—2 页为作品说明单，正文各章独立成页，合计不超过 10 页）</div>
{md2html(sheet)}
{''.join(split_sections(body_md))}
</body></html>"""
    html_path = MATERIAL / "方案报告.html"
    html_path.write_text(html, encoding="utf-8")

    pdf_path = MATERIAL / "方案报告.pdf"
    url = urllib.parse.quote("file:///" + str(html_path.resolve()).replace("\\", "/"), safe=":/%")
    subprocess.run([EDGE, "--headless", "--disable-gpu",
                    f"--print-to-pdf={pdf_path.resolve()}",
                    "--no-pdf-header-footer", url],
                   capture_output=True, timeout=90)
    time.sleep(2)
    data = pdf_path.read_bytes()
    pages = data.count(b"/Type /Page") - data.count(b"/Type /Pages")
    print(f"方案报告.pdf 已生成：{pages} 页（要求 ≤10）")
    assert pages <= 10, "超页数！请压缩 方案报告正文.md 或 作品说明单.md"


if __name__ == "__main__":
    main()
