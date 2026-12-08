"""一键产出净版提交包 提交包/。

产出结构：
  提交包/
    README.md  requirements.txt  app.py  server.py
    src/ web/ tests/ tools/(实验脚本) docs/ 方案文档/ 提交材料/
    data/rules/(规则+三份config) data/feedback.example.json
    artifacts/build/            ← config.vlm.json 净版构建（62条编译+SOP+台账+policy）
    artifacts/outputs/predictions.jsonl(+.trace.jsonl)   ← vlm 真看图正式推理
    artifacts/outputs/annotations.jsonl(+.errors.json)   ← 官方标注样例输出
    artifacts/evidence/_judge_baseline.jsonl              ← 基线对比实验证据
排除：运行时状态(data/state.json等)、调试目录(tools/_)、__pycache__、任何凭据。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "提交包"
PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集")

EXCLUDE_DIRS = {"__pycache__", "_probe", "_cardcache", "_verify", "_build_vlm",
                "node_modules", ".pytest_cache"}
EXCLUDE_FILES = {"state.json"}


def copy_tree(src, dst):
    src, dst = Path(src), Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if p.is_file():
            if p.name in EXCLUDE_FILES or p.suffix == ".pyc" or p.name.endswith(".pyc"):
                continue
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)


def run(cmd, env_extra=None):
    env = dict(os.environ, **(env_extra or {}))
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, f"FAILED {' '.join(map(str, cmd[:4]))}:\n{r.stdout}\n{r.stderr}"
    return r.stdout


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()

    # 1) 源码与文档
    for name in ("src", "web", "tests", "docs", "方案文档", "提交材料"):
        copy_tree(ROOT / name, OUT / name)
    for f in ("app.py", "server.py", "README.md", "requirements.txt",
              "tools/judge_baseline.py", "tools/card_mutation_audit.py",
              "tools/vlm_sample.py", "tools/mutation_report.md"):
        src = ROOT / f
        dst = OUT / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    (OUT / "data").mkdir()
    copy_tree(ROOT / "data/rules", OUT / "data/rules")
    shutil.copy2(ROOT / "data/feedback.example.json", OUT / "data/feedback.example.json")

    # 2) 净版构建（vlm 配置）
    build = OUT / "artifacts/build"
    run([sys.executable, "-X", "utf8", "-B", str(ROOT / "app.py"), "build",
         "--rules", str(ROOT / "data/rules/rules.jsonl"),
         "--config", str(ROOT / "data/rules/config.vlm.json"), "--out", str(build)])

    # 3) 正式推理（vlm 真看图，感知卡缓存加速）
    outs = OUT / "artifacts/outputs"
    outs.mkdir(parents=True)
    run([sys.executable, "-X", "utf8", "-B", str(ROOT / "app.py"), "infer",
         "--input", str(PKG / "inputs/audit_inputs.jsonl"),
         "--artifacts", str(build), "--out", str(outs / "predictions.jsonl")],
        {"O2_PERCEIVE_BACKEND": "vlm",
         "O2_CARD_CACHE": str(ROOT / "tools/_cardcache")})

    # 4) 官方标注样例输出
    anno = PKG / "标注样例"
    run([sys.executable, "-X", "utf8", "-B", str(ROOT / "app.py"), "annotate",
         "--input", str(anno / "inputs/tasks.jsonl"),
         "--targets", str(anno / "inputs/targets.jsonl"),
         "--artifacts", str(build), "--out", str(outs / "annotations.jsonl")],
        {"O2_PERCEIVE_BACKEND": "vlm",
         "O2_CARD_CACHE": str(ROOT / "tools/_cardcache")})

    # 5) 实验证据
    ev = OUT / "artifacts/evidence"
    ev.mkdir(parents=True)
    for f in ("_judge_baseline.jsonl", "mutation_report.md", "mutation_report.json",
              "vlm_sample.py"):
        src = ROOT / "tools" / f
        if src.is_file():
            shutil.copy2(src, ev / f)

    # 6) 凭据扫描（红线）：只抓"值形态"泄漏（sk- 开头长串 / 键名=长字符串字面量），
    #    环境变量"名字"出现在复现说明里是必要文档内容，不算泄漏
    import re
    value_patterns = (
        re.compile(r"sk-[A-Za-z0-9]{16,}"),
        re.compile(r"(?i)(api[_-]?key|token|secret)\s*[=:]\s*['\"][A-Za-z0-9_\-]{16,}['\"]"),
    )
    leaks = []
    for p in OUT.rglob("*"):
        if p.is_file() and p.suffix in (".py", ".json", ".md", ".txt", ".html", ".jsonl"):
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for pat in value_patterns:
                m = pat.search(text)
                if m:
                    leaks.append((str(p.relative_to(OUT)), m.group(0)[:20] + "…"))
    assert not leaks, f"凭据疑似泄漏: {leaks[:5]}"

    manifest = {}
    for p in sorted(OUT.rglob("*")):
        if p.is_file() and p.name != "文件SHA256.json":
            manifest[p.relative_to(OUT).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    (OUT / "文件SHA256.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")

    n_files = sum(1 for p in OUT.rglob("*") if p.is_file())
    size_mb = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file()) / 1e6
    print(f"提交包完成: {OUT} | {n_files} 文件 | {size_mb:.1f} MB | 凭据扫描通过")


if __name__ == "__main__":
    main()
