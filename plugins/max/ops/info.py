from dcc_mcp.contract import OpSpec

from . import forward

SPEC = OpSpec(
    key="max.info", backend="max", run=forward("info"), kind="check", needs=frozenset({"ui"}),
    summary="Geometry objects in the open scene: name, class, faces, material; total faces.",
    params_schema={"type": "object", "additionalProperties": False},
)
