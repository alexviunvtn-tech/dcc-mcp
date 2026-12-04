from dcc_mcp.contract import Ctx, OpResult, OpSpec


def run(ctx: Ctx, params: dict) -> OpResult:
    if ctx.input_path is None:
        return OpResult("fail", notes="max.open needs an asset")
    if ctx.input_path.suffix.lower() != ".max":
        return OpResult("fail", notes=f"max.open opens .max files, this version is {ctx.input_path.name}; "
                                      "import other formats into a scene with max.python")
    return OpResult(metrics=ctx.session.call("open", {"path": str(ctx.input_path.resolve()), **params}))


SPEC = OpSpec(
    key="max.open", backend="max", run=run, needs=frozenset({"ui"}), featured=True,
    summary=("Open the asset's .max version in the 3ds Max window. Fails if the window has unsaved changes "
             "unless force: true. search_dirs: folders Max should also search for textures this session "
             "(the asset copy lives in work/, so relative texture paths may not resolve)."),
    params_schema={"type": "object", "additionalProperties": False, "properties": {
        "force": {"type": "boolean", "default": False},
        "search_dirs": {"type": "array", "items": {"type": "string"}}}},
)
