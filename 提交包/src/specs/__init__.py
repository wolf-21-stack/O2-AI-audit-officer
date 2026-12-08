"""规则 spec 注册表。

各规则族 spec 模块在注册表定义后导入触发注册。未注册规则 build 时落 text_only 桩。
注册表键：(rule_id, version)。spec 为纯数据 dict，build 时补齐 rule_text/source_sha256。
"""

REGISTRY = {}


def register(rule_id, version):
    def deco(spec):
        REGISTRY[(rule_id, version)] = spec
        return spec
    return deco


def get_spec(rule_id, version):
    return REGISTRY.get((rule_id, version))


def load_all():
    """导入全部 spec 模块（幂等）。"""
    from specs import advanced_spec, b001_spec  # noqa: F401  触发注册
    return len(REGISTRY)


_load = load_all()
