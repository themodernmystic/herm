import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from herm_workflows.cli import serve
from herm_workflows.verification import verify_projects
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "workshop"
        samples = Path(__file__).resolve().parents[1] / "examples"
        shutil.copytree(samples, self.project)
        folder = self.project / "tools/workflow_agent"
        folder.mkdir(parents=True)
        data = json.loads((self.project / "catalog.json").read_text())
        data["workflows"][0]["checks"] = [{"fields": ["criteria"], "message": "Supply acceptance criteria."}]
        (folder / "catalog.json").write_text(json.dumps(data))
        shutil.copyfile(self.project / "run.py", folder / "run.py")

    def run_check(self, fault=None):
        @asynccontextmanager
        async def connector(project, offline):
            servers = []
            with patch.object(FastMCP, "run", lambda server, transport: servers.append(server)):
                serve(project.catalog)
            async with create_connected_server_and_client_session(servers[0]) as session:
                tools = {t.name: t for t in (await session.list_tools()).tools}
                original = session.call_tool

                async def call(name, arguments):
                    if fault == "accept_invalid" and name == "review_draft" and arguments["record"] == []:
                        arguments = {**arguments, "record": project.catalog.entry(arguments["workflow_id"])[0]["example"]}
                    reply = await original(name, arguments)
                    if fault == "wrong_source" and name == "inspect_workflow":
                        if reply.structuredContent is not None:
                            reply.structuredContent["sources"] = ["unknown.file#L1"]
                        else:
                            fields = json.loads(reply.content[0].text)
                            reply.content[0].text = json.dumps({**fields, "sources": ["unknown.file#L1"]})
                    return reply

                with patch.object(session, "call_tool", call):
                    yield session, tools

        return asyncio.run(verify_projects({"missing": "missing", "workshop": "workshop"},
                                           self.root, connector=connector))

    def test_checks_real_review_methods_after_a_broken_project(self):
        report = self.run_check()
        self.assertEqual((report["passed"], report["failed"], report["status"]), (1, 1, "incomplete"))
        rows = report["projects"]["workshop"]["workflows"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all({"example", "invalid_field", "non_object"} <= set(row["probes"]) for row in rows))
        self.assertTrue(any("missing_evidence" in row["probes"] for row in rows))

    def test_detects_wrong_citations_and_servers_that_accept_invalid_input(self):
        for fault, diagnostic in [("wrong_source", "source inspection"), ("accept_invalid", "non-object")]:
            with self.subTest(fault=fault):
                result = self.run_check(fault)["projects"]["workshop"]
                self.assertEqual(result["status"], "failed")
                self.assertIn(diagnostic, result["error"])
