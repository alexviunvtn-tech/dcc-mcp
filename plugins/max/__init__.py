from .backend import MaxBackend
from .ops import export_pbr, info, materials, open, python, save


def register(registry, cfg: dict) -> None:
    registry.add_backend("max", lambda: MaxBackend(cfg))
    for op in (open, info, materials, export_pbr, save):
        registry.add_op(op.SPEC)
    if cfg.get("allow_raw", False):
        registry.add_op(python.SPEC)
