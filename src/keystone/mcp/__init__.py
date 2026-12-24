"""keystone.mcp: MCP on both sides. The client (`keystone.mcp.client`, extra `[mcp]`) connects an agent to its own
scopes of a server, with every tool's facts read from `_meta`. The server toolkit (`keystone.mcp.server`, extra
`[mcp-server]`) turns an HTTP API's OpenAPI contract plus a `tools.yaml` into a safe, scoped MCP server."""

from keystone.mcp.facts import META_KEY, PARTITION_HEADER, SCOPES_HEADER, Batch, ToolFacts, facts_from

__all__ = ["META_KEY", "PARTITION_HEADER", "SCOPES_HEADER", "Batch", "ToolFacts", "facts_from"]
