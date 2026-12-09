import argparse
import json
import sys
from pathlib import Path

from .catalog import Catalog
from .agent import run
from .semantic import fetch_model, rank


def serve(catalog, semantic=False, register_tools=None):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    server = FastMCP(catalog.project + " workflows")
    hints = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

    @server.tool(annotations=hints)
    def find_workflows(query: str = "") -> list[dict]:
        """Find local workflows by intent. Supply an empty query to list the catalogue."""
        return catalog.search(query, rank if semantic else None)

    @server.tool(annotations=hints)
    def inspect_workflow(workflow_id: str) -> dict:
        """Read the workflow contract, required fields, steps and local source citations."""
        return catalog.inspect(workflow_id)

    @server.tool(annotations=hints)
    def review_draft(workflow_id: str, record: dict) -> dict:
        """Validate a proposed JSON record and report evidence gaps. No record is saved or sent."""
        return catalog.review(workflow_id, record)

    if register_tools is not None:
        register_tools(server)

    server.run(transport="stdio")


def main(root, catalog_path, register_tools=None):
    parser = argparse.ArgumentParser(
        description="Inspect project workflows and check a proposed record locally."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("find")
    find.add_argument("query", nargs="?", default="")
    find.add_argument(
        "--semantic",
        action="store_true",
        help="Rank concepts with a locally cached MiniLM model.",
    )
    agent = sub.add_parser(
        "agent", help="Select a workflow and review an optional draft."
    )
    agent.add_argument("task")
    agent.add_argument("--record", help="Draft JSON file, or - for stdin.")
    agent.add_argument(
        "--model", help="Route intent using an installed local Ollama GGUF model."
    )
    agent.add_argument("--semantic", action="store_true")
    for name in ("inspect", "example", "review"):
        child = sub.add_parser(name)
        child.add_argument("workflow_id")
        if name == "review":
            child.add_argument(
                "file", nargs="?", default="-", help="JSON record file, or - for stdin"
            )
    sub.add_parser("verify")
    sub.add_parser(
        "fetch-model", help="Download the two pinned, hash-checked model files."
    )
    sub.add_parser("serve").add_argument("--semantic", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "fetch-model":
            result = fetch_model()
        else:
            catalog = Catalog(root, catalog_path)
            if args.command == "serve":
                return serve(catalog, args.semantic, register_tools)
            if args.command == "find":
                result = catalog.search(args.query, rank if args.semantic else None)
            elif args.command == "agent":
                record = None
                if args.record:
                    content = (
                        sys.stdin.read()
                        if args.record == "-"
                        else Path(args.record).read_text(encoding="utf-8")
                    )
                    record = json.loads(content)
                    if not isinstance(record, dict):
                        raise ValueError("Supply a JSON object as the agent's draft.")
                result = run(
                    catalog,
                    args.task,
                    record,
                    args.model,
                    rank if args.semantic else None,
                )
            elif args.command == "verify":
                result = catalog.verify()
            elif args.command == "inspect":
                result = catalog.inspect(args.workflow_id)
            elif args.command == "example":
                result = catalog.entry(args.workflow_id)[0]["example"]
            else:
                raw = (
                    sys.stdin.read()
                    if args.file == "-"
                    else Path(args.file).read_text(encoding="utf-8")
                )
                result = catalog.review(args.workflow_id, json.loads(raw))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if args.command == "review" and not result["valid"]:
            return 1
        if args.command == "agent" and result.get("review", {}).get("valid") is False:
            return 1
    except (ValueError, KeyError, OSError) as err:
        parser.exit(2, str(err) + "\n")
    return 0
