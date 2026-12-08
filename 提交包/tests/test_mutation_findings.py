"""变异审计回归钉：引擎加固不回退。

全量 7 变异族 × 64 单元（448 次裁决）中：
- 曾经的真实缺陷类必须保持零翻转：R035（关键句语料）、R048（证书标签合并）、
  R050（配对行 fields 迁移）、B001 §3 必需字段跨盒检索；
- 其余翻转只允许落在"良性类"白名单：split_labels 在同标签敏感规则上语义真实
  改变（引擎判 reject 正确）；bbox/connected 不可得时诚实降级 ambiguous（三态铁律）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import os

os.environ.setdefault(
    "O2_GOLD_PATH",
    r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包/03_公开开发集/references/audit_gold.jsonl")

from card_mutation_audit import run_audit  # noqa: E402

# 良性白名单：(rule_id, family)——语义改变或诚实降级
BENIGN = {
    ("B001", "split_labels"), ("B001", "tri_null"), ("B001", "combo"),
    ("R021", "split_labels"),
    ("R026", "bbox_null"), ("R026", "combo"),
}
# 曾经的真缺陷，必须为零
MUST_BE_ZERO_RULES = {"R035", "R048", "R050"}


def test_mutation_no_true_fragility():
    units, flips = run_audit()
    assert len(units) == 64
    true_flips = [f for f in flips if (f["rule"], f["family"]) not in BENIGN]
    assert not true_flips, \
        "存在未归类的引擎脆弱点（先判断是否新真缺陷，再决定修复或进白名单）:\n" + \
        "\n".join(str(f) for f in true_flips[:10])
    zero = [f for f in flips if f["rule"] in MUST_BE_ZERO_RULES]
    assert not zero, f"已修复的脆弱点出现回退: {zero[:5]}"
