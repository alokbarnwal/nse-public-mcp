"""nse-public-mcp Week 4 — FastMCP server.

Read-only tools backed by the same MySQL pool used elsewhere in the project.
Tool modules under ``mcp_server.tools`` are import-safe without ``fastmcp``;
only ``mcp_server.server`` requires the FastMCP runtime.
"""
