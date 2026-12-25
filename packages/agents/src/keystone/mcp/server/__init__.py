"""The MCP server toolkit: an HTTP API's OpenAPI contract plus `tools.yaml` become a scoped, read-only MCP server.
It uses keystone.core only, never the agent layer, so it deploys on its own."""

from keystone.mcp.server.catalog import Catalog, Operation, build_catalog, load_openapi, name_from_path
from keystone.mcp.server.config import ServiceConfig, load_service

__all__ = ["Catalog", "Operation", "ServiceConfig", "build_catalog", "load_openapi", "load_service", "name_from_path"]
