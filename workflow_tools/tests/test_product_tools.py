import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mcp.server.fastmcp import FastMCP
from herm_workflows.cli import serve


class ProductToolTests(unittest.TestCase):
    def test_product_registration_is_optional_and_scoped_to_one_server(self):
        def register(server):
            @server.tool()
            def native_draft(name: str) -> str:
                """Return a draft name."""
                return name

        inventories = []

        def inspect_tools(server, transport):
            self.assertEqual(transport, "stdio")
            tools = asyncio.run(server.list_tools())
            inventories.append({tool.name for tool in tools})

        with patch.object(FastMCP, "run", inspect_tools):
            serve(SimpleNamespace(project="product"), register_tools=register)
            serve(SimpleNamespace(project="other"))
        defaults = {"find_workflows", "inspect_workflow", "review_draft"}
        self.assertEqual(inventories, [defaults | {"native_draft"}, defaults])
