from .backend import BlenderBackend
from .ops import export, import_pbr, info, pbr_check, python, render, save


def register(registry, cfg: dict) -> None:
    registry.add_backend("blender", lambda: BlenderBackend(cfg))
    for op in (info, save, export, render, import_pbr, pbr_check):
        registry.add_op(op.SPEC)
    if cfg.get("allow_raw", False):
        registry.add_op(python.SPEC)
