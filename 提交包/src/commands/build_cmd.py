"""build：规则文本 + 配置 → 版本化产物目录。

布局（全部内容确定性：同输入 → 同 tree digest，支持清空重建与幂等校验）：
  BUILD_DIR/
    engine/policy.json            # general/supplement/model 网关配置
    rules/<rid>@<ver>/spec.json   # 编译产物（未编译规则为 text_only 桩，内含规则正文 SHA）
    rules/<rid>@<ver>/sop.json    # 由 spec 生成的 SOP（仅已编译规则，B-SOP 三者一致同源）
    artifact_manifest.json        # 每规则一条 entry，path 指向规则目录，sha256 为该目录树摘要
    build_meta.json               # 依赖图、规则正文 SHA、引擎版本（确定性字段）
    ledger.csv                    # R001-R060 建设台账（官方模板 11 列）

版本策略：每条规则的 artifact_version = "av-" + 该规则目录树摘要前 16 位。
共享能力版本升级 → 受影响规则 spec 变化 → 其版本前进；无关规则字节不变 → 复用原 hash
（A-INCR-02 选择性重建的依据）。
"""
import csv
import shutil
import sys
from pathlib import Path

from artifact_hash import path_digest
from iox import canonical, load_json, rows, write_json, write_text

LEDGER_COLUMNS = [
    "rule_id", "rule_version", "build_status", "artifact_version", "artifact_sha256",
    "trace_path", "shared_capabilities", "build_seconds", "manual_edit_count",
    "accuracy", "machine_review_rate",
]


def text_sha(rule):
    """规则正文 SHA：B-BUILD-02 要求 SOP/结构化表达/运行依赖指向同一正文摘要。"""
    import hashlib
    return hashlib.sha256(canonical(
        {"rule_id": rule["rule_id"], "version": rule["version"], "rule_text": rule["rule_text"]},
    ).encode("utf-8")).hexdigest()


def run(a):
    from specs import get_spec

    rules = rows(a.rules)
    cfg = load_json(a.config)
    out = Path(a.out)
    if out.exists():
        if out.is_file():
            raise SystemExit(f"--out 不能是已存在的文件: {out}")
        shutil.rmtree(out)  # 清空重建
    out.mkdir(parents=True)

    write_json(out / "engine" / "policy.json", {
        "general": cfg.get("general", ""),
        "supplement": cfg.get("supplement", ""),
        "model": cfg.get("model"),
    })

    entries = []
    text_shas = {}
    dep_graph = {}
    ledger_rows = []
    base_rules = {}
    n_compiled = 0
    for rule in rules:
        rid, ver = rule["rule_id"], rule["version"]
        key = f"{rid}@{ver}"
        spec = get_spec(rid, ver)
        if spec is None:
            spec = {
                "rule_id": rid, "version": ver, "title": rule.get("title", ""),
                "status": "text_only", "rule_text": rule["rule_text"],
                "deps": ["engine/policy"],
            }
        else:
            # 注册表给出的 spec 不携带正文；统一补齐溯源字段
            spec = dict(spec)
            spec.setdefault("rule_id", rid)
            spec.setdefault("version", ver)
            spec["status"] = "compiled"
            spec["rule_text"] = rule["rule_text"]
        spec["source_sha256"] = text_sha(rule)
        text_shas[key] = spec["source_sha256"]
        dep_graph[key] = list(spec.get("deps", ["engine/policy"]))

        rule_dir = out / "rules" / key
        write_json(rule_dir / "spec.json", spec)
        if spec["status"] == "compiled":
            n_compiled += 1
            from sop_gen import render_sop
            write_json(rule_dir / "sop.json", render_sop(spec, rule))

        rdir_digest = path_digest(rule_dir)
        artifact_version = "av-" + rdir_digest[:16]
        entries.append({
            "rule_id": rid, "rule_version": ver, "artifact_version": artifact_version,
            "path": f"rules/{key}", "sha256": rdir_digest,
        })
        ledger_row = {
            "rule_id": rid, "rule_version": ver,
            "build_status": spec["status"], "artifact_version": artifact_version,
            "artifact_sha256": rdir_digest, "trace_path": "",
            "shared_capabilities": ",".join(d for d in spec.get("deps", []) if d.startswith("cap.")),
            "build_seconds": "", "manual_edit_count": "", "accuracy": "", "machine_review_rate": "",
        }
        if rid == "B001":
            base_rules[key] = ledger_row  # 官方台账模板固定为 R001-R060；B001 建设信息入 build_meta
        else:
            ledger_rows.append(ledger_row)

    write_json(out / "artifact_manifest.json", {"entries": entries})
    write_json(out / "build_meta.json", {
        "schema": "build_meta/1",
        "engine_version": "1.0.0",
        "rules_text_sha256": text_shas,
        "dependency_graph": dep_graph,
        "base_rules": base_rules,
        "entry_count": len(entries),
    })

    buf = []
    for r in ledger_rows:
        buf.append(r)
    import io as _io
    sio = _io.StringIO()
    w = csv.DictWriter(sio, fieldnames=LEDGER_COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in buf:
        w.writerow(r)
    write_text(out / "ledger.csv", sio.getvalue())

    print(f"build ok: {len(entries)} rules ({n_compiled} compiled, "
          f"{len(entries) - n_compiled} text_only)")
    print(f"tree_digest: {path_digest(out)}")
    return out
