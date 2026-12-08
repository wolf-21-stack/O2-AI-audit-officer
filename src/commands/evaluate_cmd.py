"""evaluate：运行评估插件（进程隔离、超时、只读检测）。"""
import os

from iox import rows, write_json


def run(a):
    from plugins.plugin_runner import run_plugin

    timeout = os.environ.get("PLUGIN_TIMEOUT_SECONDS")
    report = run_plugin(
        a.plugin, rows(a.inputs), rows(a.outputs), rows(a.references),
        {"schema_version": "1.3.1", "purpose": "public_development"},
        timeout=float(timeout) if timeout else None,
    )
    write_json(a.out, report)
    errs = report.get("errors") or []
    print(f"evaluate ok: plugin={a.plugin} errors={len(errs)}")
