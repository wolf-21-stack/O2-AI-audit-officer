"""O2 AI商品审核官 参赛系统入口。

五类命令与官方签名一致：
  build    --rules RULES_JSONL --config CONFIG_JSON --out BUILD_DIR
  infer    --input INPUT_JSONL --artifacts BUILD_DIR --out PREDICTIONS_JSONL
  annotate --input INPUT_JSONL --targets TARGETS_JSONL --artifacts BUILD_DIR --out ANNOTATIONS_JSONL
  iterate  --base BUILD_DIR --feedback FEEDBACK_JSON --input REPAIR_JSONL --out CANDIDATE_DIR
  evaluate --plugin PLUGIN --inputs INPUT_JSONL --outputs PRED_JSONL --references REF_JSONL --out REPORT_JSON
"""
import argparse
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    sys.path.insert(0, str(SRC))
    p = argparse.ArgumentParser(prog="app.py", description="O2 AI商品审核官")
    sp = p.add_subparsers(dest="command", required=True)
    for name, params in {
        "build": ["rules", "config", "out"],
        "infer": ["input", "artifacts", "out"],
        "annotate": ["input", "targets", "artifacts", "out"],
        "iterate": ["base", "feedback", "input", "out"],
        "evaluate": ["plugin", "inputs", "outputs", "references", "out"],
    }.items():
        sub = sp.add_parser(name)
        for k in params:
            sub.add_argument("--" + k, required=True)
    a = p.parse_args()
    from commands import dispatch

    dispatch(a)


if __name__ == "__main__":
    main()
