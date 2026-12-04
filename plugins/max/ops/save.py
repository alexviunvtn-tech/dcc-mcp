from dcc_mcp.contract import Ctx, OpResult, OpSpec


def run(ctx: Ctx, params: dict) -> OpResult:
    path = ctx.new_version_path("max")
    ctx.session.call("save", {"path": str(path.resolve())})
    return OpResult(files=[str(path)])


SPEC = OpSpec(
    key="max.save", backend="max", run=run, needs=frozenset({"ui"}),
    summary="Save the scene in the 3ds Max window as the asset's next version (.max); the window keeps the new file.",
    params_schema={"type": "object", "additionalProperties": False},
)
