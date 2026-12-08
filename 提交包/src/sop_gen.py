"""SOP/policy 产物生成：spec → SOP JSON。

B-SOP 验收要求"原文引用、结构化表达、运行依赖三者一致"——SOP 由 spec 生成，
与引擎执行的是同一份数据，一致性是构造保证。
"""


def render_sop(spec, rule):
    """从编译 spec 生成 SOP 产物 dict。M2 随 B001 spec 一起实现完整字段。"""
    return {
        "rule_id": spec["rule_id"],
        "rule_version": spec["version"],
        "source_sha256": spec["source_sha256"],
        "source_quotes": spec.get("source_quotes", []),
        "sop": spec.get("sop", {}),
        "build_policy": spec.get("build_policy", {}),
        "artifact": spec.get("artifact", {"version": spec.get("artifact_version", ""),
                                          "source_hash": spec["source_sha256"],
                                          "dependencies": spec.get("deps", [])}),
    }
