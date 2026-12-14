"""Lightweight zero-dependency Model Context Protocol (MCP) server for RepoCodeGraph."""

from repocodegraph.mcp.server import (
    SUPPORTED_PROTOCOL_VERSIONS,
    ToolExecutionError,
    get_tool_definitions,
    handle_jsonrpc_message,
    run_stdio_server,
)

__all__ = [
    "SUPPORTED_PROTOCOL_VERSIONS",
    "ToolExecutionError",
    "get_tool_definitions",
    "handle_jsonrpc_message",
    "run_stdio_server",
]
