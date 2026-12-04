"""DCC-MCP bridge: runs inside 3ds Max and lets the DCC-MCP server drive it.

Started by dccmcp_bridge.ms in Max's startup scripts (written by plugins/max/install.py).
"""
_server = None  # kept here so the Qt server is not garbage-collected


def start():
    """Start the bridge once; None outside 3ds Max."""
    global _server
    try:
        from pymxs import runtime as rt
    except ImportError:
        return None
    if _server is not None:
        return _server
    from .commands import Bridge
    from .server import BridgeServer

    _server = BridgeServer(Bridge(rt), str(rt.maxVersion()[0]))
    try:  # remove the state file when Max closes; a stale one only costs the backend a failed connect
        rt.callbacks.addScript(rt.Name("preSystemShutdown"), _server.close, id=rt.Name("dccmcp_bridge"))
    except Exception as e:
        print("DCC-MCP bridge: no shutdown callback:", e)
    print("DCC-MCP bridge listening on port", _server.server.serverPort())
    return _server
