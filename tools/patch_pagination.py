"""补丁：渲染分页策略改为两章一页（正则与引号较多，走文件不走 bash 内联）。"""
import pathlib

p = pathlib.Path(__file__).resolve().parents[1] / "tools/make_report_pdf.py"
s = p.read_text(encoding="utf-8")

old = '''def split_sections(body_md):
    """按 `# 一级标题` 切章，每章独立分页。"""
    parts = re.split(r"\\n(?=# )", "\\n" + body_md.strip())
    out = []
    for part in parts:
        if not part.strip():
            continue
        m = re.match(r"#\\s*(.+?)\\n(.*)", part.strip(), re.S)
        title = m.group(1).strip()
        html = md2html(m.group(2))
        out.append(f'<div class="section page-break"><h1>{title}</h1>{html}</div>')
    return out'''

new = '''def split_sections(body_md, per_page=2):
    """按 `# 一级标题` 切章，每 per_page 章合并为一页。"""
    parts = re.split(r"\\n(?=# )", "\\n" + body_md.strip())
    blocks = []
    for part in parts:
        if not part.strip():
            continue
        m = re.match(r"#\\s*(.+?)\\n(.*)", part.strip(), re.S)
        blocks.append(f"<h1>{m.group(1).strip()}</h1>{md2html(m.group(2))}")
    return ['<div class="section page-break">' + "".join(blocks[i:i + per_page]) + "</div>"
            for i in range(0, len(blocks), per_page)]'''

assert old in s, "old split_sections not found"
s = s.replace(old, new)
p.write_text(s, encoding="utf-8")
print("分页策略已改为两章一页: OK")
