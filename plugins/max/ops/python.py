from dcc_mcp.contract import OpSpec

from . import forward

SPEC = OpSpec(
    key="max.python", backend="max", run=forward("python"), needs=frozenset({"ui"}),
    summary=("Run Python inside 3ds Max. Names ready: rt (pymxs.runtime), pymxs. MAXScript: "
             "rt.execute('...'). Set 'result' to return a value; print() output comes back too. Can break the "
             "scene. Enabled by [max] allow_raw."),
    params_schema={"type": "object", "required": ["code"], "additionalProperties": False,
                   "properties": {"code": {"type": "string"}}},
)
