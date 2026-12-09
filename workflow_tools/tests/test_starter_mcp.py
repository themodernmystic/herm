import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class StarterProtocolTest(unittest.TestCase):
    def test_configured_project_prepares_the_same_quotation_over_stdio(self):
        async def exercise(work):
            repo = Path(__file__).resolve().parents[2]
            source = work / "starters.json"
            source.write_text(json.dumps({"example": str(repo)}))
            env = {k: os.environ[k] for k in ("PATH","HOME","SYSTEMROOT","TEMP","TMP","TMPDIR") if k in os.environ}
            env.update(HERM_STARTER_PROJECTS=str(source), HERM_QUOTE_OUTBOX=str(work/"out"))
            server = repo/"workflow_tools/herm_workflows/starter_mcp.py"
            params = StdioServerParameters(command=sys.executable, args=[str(server)], env=env)
            async with stdio_client(params) as (rd,wr), ClientSession(rd,wr) as client:
                await client.initialize()
                tools = {t.name: t for t in (await client.list_tools()).tools}
                self.assertTrue(tools["list_quote_starters"].annotations.readOnlyHint)
                self.assertFalse(tools["prepare_pilot_quote"].annotations.destructiveHint)
                async def call(name,args):
                    response = await client.call_tool(name,args)
                    self.assertFalse(response.isError)
                    result = response.structuredContent or json.loads(response.content[0].text)
                    return result.get("result",result)
                self.assertEqual((await call("list_quote_starters",{}))["projects"],["example"])
                args = {"project":"example","brief":json.loads((repo/"pilot.example.json").read_text())}
                first = await call("prepare_pilot_quote",args)
                self.assertEqual(first["quotation"]["total"],"129.80")
                self.assertTrue((Path(first["files"]["customer"])/"quotation.xml").is_file())
                self.assertNotIn("unitCost",json.dumps(first))
                self.assertEqual((await call("prepare_pilot_quote",args))["files"]["status"],"reused")
                self.assertTrue((await client.call_tool("prepare_pilot_quote",{**args,"project":"unknown"})).isError)
        with TemporaryDirectory() as directory:
            asyncio.run(exercise(Path(directory)))
