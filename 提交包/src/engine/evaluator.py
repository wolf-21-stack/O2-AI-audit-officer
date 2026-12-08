"""确定性裁决引擎：任务 + 规则 spec + 事实卡 → 协议结果。

判定顺序（总则 §2 与单条规则特别条款）：
  1. 适用性：合取/已知假短路/三值
  2. 规则特别冲突条款 → ambiguous
  3. 已证实不满足 → reject
  4. 影响结论的未知 → ambiguous
  5. 全部满足 → pass

引擎错误（下载失败等）经 EngineError 上抛，由 infer 命令落 error 记录。
"""


class EngineError(Exception):
    """携带稳定 error_code 的引擎级故障（不伪装成 ambiguous）。"""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.error_code = code


def evaluate(task, spec, cards):
    engine = spec.get("engine")
    if engine == "b001":
        from engine.families import b001

        return b001.evaluate(task, spec, cards)
    if engine:
        from importlib import import_module

        try:
            fam = import_module(f"engine.families.{engine}")
        except ImportError:
            raise EngineError("engine_not_wired", f"family module engine/families/{engine}.py 未实现")
        check = getattr(fam, spec.get("check", ""), None)
        if check is None:
            raise EngineError("engine_not_wired", f"{engine}.{spec.get('check')} 未实现")
        return check(task, spec, cards)
    raise EngineError("engine_not_wired", f"规则 {spec.get('rule_id')} 未接入确定性引擎")
