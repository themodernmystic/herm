import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from herm_workflows.portfolio import bind, digest, find_workflows, job_from_records, load_projects, run_job
from herm_workflows.portfolio_cli import write_new


ADAPTER = '''# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp==1.30.0"]
# ///
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("Workshop")
local = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

@server.tool(annotations=local)
def find_workflows(query: str = "") -> list[dict]:
    return [{"id": "deliverable"}]

@server.tool(annotations=local)
def review_draft(workflow_id: str, record: dict) -> dict:
    return {"valid": bool(record.get("subject")), "review_notes": record.get("notes", [])}

@server.tool(annotations=local)
def publish_to_customer(text: str) -> dict:
    raise RuntimeError("This operation belongs outside local draft production.")

if "academy" in Path(__file__).parts:
    @server.tool(annotations=local)
    def generate_lesson_flashcards(lesson_title: str, lesson_content: str) -> dict:
        return {"flashcards": [{"source": {"excerpt": lesson_content}}]}
else:
    @server.tool(annotations=local)
    def prepare_crystal_order(catalogue: list[dict], basket: dict, mode: str = "demo") -> dict:
        return {"order_ref": basket["order_ref"], "mode": mode, "product_count": len(catalogue), "status": "quote"}

    @server.tool(annotations=local)
    def reserve_crystal_stock(order_ref: str) -> dict:
        raise RuntimeError("Reservation belongs to the owner's shop session.")

    @server.tool(annotations=local)
    def prepare_job_invoice(job: dict, terms: dict, include_pdf: bool = False) -> dict:
        return {"invoice": {"subject": job["name"], "status": "draft"}, "currency": "AUD"}

    @server.tool(annotations=local)
    def generate_campaign_kit(campaign_name: str, campaign_goal: str, source_excerpt: str = "") -> dict:
        if campaign_name == "unavailable":
            raise ValueError("The generator is unavailable.")
        return {"kit": {"email_body": source_excerpt}, "name": campaign_name}

server.run(transport="stdio")
'''


class PortfolioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        example = Path(__file__).resolve().parents[1] / "examples"
        for name, nested in (("academy", ""), ("press", "app")):
            root = cls.base / name
            folder = root / nested / "tools/workflow_agent"
            folder.mkdir(parents=True)
            for source in ("stock.json", "delivery.json", "README.md"):
                shutil.copyfile(example / source, root / source)
            shutil.copyfile(example / "catalog.json", folder / "catalog.json")
            (folder / "run.py").write_text(ADAPTER)
        cls.projects = load_projects({"learning": "academy", "studio": {"root": "press", "adapter_dir": "app/tools/workflow_agent"}}, cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_portfolio_index_preserves_project_and_workflow_ids(self):
        result = find_workflows(self.projects, "")
        self.assertEqual(len(result), 4)
        self.assertEqual({item["project"] for item in result}, {"learning", "studio"})
        self.assertEqual({item["id"] for item in result}, {"deliverable", "stock"})

    def test_agent_selects_real_tools_and_binds_a_prior_result_regardless_of_record_order(self):
        records = {
            "copy": {"campaign_name": "Workshop", "campaign_goal": "Collect enquiries",
                     "source_excerpt": {"$from": "/results/cards/flashcards/0/source/excerpt"}},
            "cards": {"lesson_title": "Handmade paper", "lesson_content": "Press the damp sheet."},
        }
        receipt = asyncio.run(run_job(self.projects, job_from_records("Make a deck and campaign", records)))
        self.assertEqual(receipt["status"], "completed", receipt)
        cards, copy = receipt["steps"]
        self.assertEqual((cards["project"], cards["tool"]), ("learning", "generate_lesson_flashcards"))
        self.assertEqual((copy["project"], copy["tool"]), ("studio", "generate_campaign_kit"))
        self.assertEqual(copy["result"]["kit"]["email_body"], records["cards"]["lesson_content"])
        self.assertEqual(copy["result_sha256"], digest(copy["result"]))
        self.assertEqual(receipt["pending"], [])

    def test_local_billing_inputs_route_to_a_draft_and_the_result_can_be_reviewed(self):
        records = {
            "invoice": {"job": {"name": "Workshop repair"}, "terms": {"agreed_amount": "50.00"}},
            "review": {"workflow_id": "deliverable", "record": {"$from": "/results/invoice/invoice"}},
        }
        job = job_from_records("Prepare an invoice draft for review", records)
        job["steps"][1]["project"] = "studio"
        receipt = asyncio.run(run_job(self.projects, job))
        self.assertEqual(receipt["status"], "completed", receipt)
        prepare, review = receipt["steps"]
        self.assertEqual((prepare["project"], prepare["tool"]), ("studio", "prepare_job_invoice"))
        self.assertEqual(prepare["result"]["invoice"]["status"], "draft")
        self.assertTrue(review["result"]["valid"])
        self.assertEqual(receipt["pending"], [])

    def test_supplied_catalogue_routes_to_a_quote_and_stock_mutation_is_excluded(self):
        records = {"quote": {"catalogue": [{"sku": "SAMPLE"}], "basket": {"order_ref": "SAMPLE-1"}}}
        job = job_from_records("Quote a basket from supplied stock", records)
        receipt = asyncio.run(run_job(self.projects, job))
        self.assertEqual(receipt["status"], "completed", receipt)
        step, = receipt["steps"]
        self.assertEqual((step["tool"], step["result"]["order_ref"]), ("prepare_crystal_order", "SAMPLE-1"))
        forbidden = {"id": "stock", "project": "studio", "tool": "reserve_crystal_stock", "arguments": {"order_ref": "SAMPLE-1"}}
        denied = asyncio.run(run_job(self.projects, {"version": 1, "steps": [forbidden]}))
        self.assertEqual(denied["status"], "incomplete")
        self.assertIn("does not expose", denied["steps"][0]["error"])

    def test_missing_evidence_stops_a_downstream_action(self):
        step = {"id": "review", "project": "learning", "tool": "review_draft",
                "arguments": {"workflow_id": "deliverable", "record": {"subject": "Kit", "notes": ["Supply a receipt"]}}}
        job = {"version": 1, "steps": [step, {**step, "id": "later"}]}
        receipt = asyncio.run(run_job(self.projects, job))
        self.assertEqual(receipt["status"], "needs_review")
        self.assertEqual(receipt["pending"], ["later"])
        self.assertEqual(receipt["steps"][0]["result"]["review_notes"], ["Supply a receipt"])

    def test_failed_tool_and_unavailable_operation_cannot_report_completion(self):
        for tool, args, expected in [
            ("generate_campaign_kit", {"campaign_name": "unavailable", "campaign_goal": "Test"}, "unavailable"),
            ("publish_to_customer", {"text": "sample"}, "does not expose"),
            ("generate_campaign_kit", {"campaign_name": "x", "campaign_goal": "x", "unexpected": 1}, "Unknown argument"),
        ]:
            job = {"version": 1, "steps": [{"id": "work", "project": "studio", "tool": tool, "arguments": args}]}
            receipt = asyncio.run(run_job(self.projects, job))
            self.assertEqual(receipt["status"], "incomplete", receipt)
            self.assertIn(expected, receipt["steps"][0]["error"])
            self.assertNotIn("result_sha256", receipt["steps"][0])

    def test_ambiguous_shared_operation_uses_a_named_route_or_a_local_model(self):
        job = job_from_records("Find a delivery workflow", {"find": {"query": "delivery"}})
        first = asyncio.run(run_job(self.projects, job))
        self.assertIn("Several local operations", first["steps"][0]["error"])
        def pick(model, task, choices):
            self.assertEqual(model, "local-test")
            self.assertEqual({c["id"] for c in choices}, {"studio.find_workflows", "learning.find_workflows"})
            return "learning.find_workflows"
        with patch("herm_workflows.portfolio.select_local", side_effect=pick):
            chosen = asyncio.run(run_job(self.projects, job, model="local-test"))
        self.assertEqual(chosen["status"], "completed")
        self.assertEqual(chosen["steps"][0]["selection"], "local_model")
        self.assertEqual(chosen["steps"][0]["result"], [{"id": "deliverable"}])

    def test_invalid_and_cyclic_dependencies_fail_before_any_adapter_starts(self):
        for reference in ("/results/cards/field", "/results/missing/field"):
            job = job_from_records("Prepare a deck", {"cards": {"value": {"$from": reference}}})
            with self.assertRaisesRegex(ValueError, "Missing or circular"):
                asyncio.run(run_job(self.projects, job, connector=lambda *_: self.fail("unexpected connection")))
        bad = {"version": 1, "steps": [{"id": "x", "project": "learning", "intent": "Prepare", "arguments": {}}] * 2}
        with self.assertRaisesRegex(ValueError, "Repeated step ID"):
            asyncio.run(run_job(self.projects, bad))

    def test_json_pointer_escaping_and_type_preservation(self):
        data = {"inputs": {"a/b": {"a~b": [False, 0, ""]}}}
        self.assertIs(bind({"$from": "/inputs/a~1b/a~0b/0"}, data), False)
        for bad in ("/inputs/a~2b", "/inputs/a~1b/a~0b/-1", "/inputs/unknown"):
            with self.assertRaises(ValueError):
                bind({"$from": bad}, data)

    def test_untracked_receipts_do_not_change_a_source_checkout_record(self):
        root = self.base / "local-git"
        shutil.copytree(self.base / "academy", root)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgSign=false", "commit", "-qm", "fixture"], cwd=root, check=True)
        project = load_projects({"work": str(root)}, self.base)["work"]
        before = project.provenance()
        (root / "local-receipt.json").write_text("{}")
        self.assertEqual(before, project.provenance())
        self.assertIs(before["tracked_files_modified"], False)
        (root / "README.md").write_text("Changed source")
        self.assertIs(project.provenance()["tracked_files_modified"], True)

    def test_receipt_is_private_and_never_replaces_an_existing_file(self):
        path = self.base / "receipt.json"
        write_new(path, b"original")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            write_new(path, b"replacement")
        self.assertEqual(path.read_bytes(), b"original")
