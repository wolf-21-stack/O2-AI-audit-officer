"""确定性 IO 工具。

产物目录内的所有字节都必须可复现（同输入同哈希）：
- JSONL/JSON 写出固定 UTF-8、固定键序由调用方保证、allow_nan=False；
- canonical() 仅用于哈希摘要，不落盘。
"""
import json
from pathlib import Path


def rows(p):
    return [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x.strip()]


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def canonical(obj):
    """与 artifact_hash.canonical 同参的紧凑序列化，用于对象级摘要。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def write_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_jsonl(p, list_of_objs):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n" for r in list_of_objs), encoding="utf-8")


def write_text(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
