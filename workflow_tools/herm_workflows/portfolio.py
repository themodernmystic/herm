"""Run local content and record-review workflows across trusted product checkouts."""

import asyncio
import hashlib
import json
import re
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from referencing import Registry

from .agent import select_local
from .catalog import Catalog, within


# Only document generation and local contract inspection belong in a portfolio job.
LOCAL_OPERATIONS = {
    "find_workflows", "inspect_workflow", "review_draft",
    "generate_lesson_flashcards", "generate_campaign_kit", "prepare_job_invoice", "prepare_crystal_order",
}
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def resolve_reference(document, pointer):
    if not isinstance(pointer, str) or not pointer.startswith(("/inputs/", "/results/")):
        raise ValueError("Use a JSON Pointer starting with /inputs/ or /results/.")
    current = document
    for token in pointer[1:].split("/"):
        if re.search(r"~(?![01])", token):
            raise ValueError(f"Invalid JSON Pointer escape in {pointer}.")
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and re.fullmatch(r"0|[1-9][0-9]*", key) and int(key) < len(current):
            current = current[int(key)]
        else:
            raise ValueError(f"No value at {pointer}. Check the inputs and earlier successful steps.")
    return current


def bind(value, document):
    if isinstance(value, list):
        return [bind(item, document) for item in value]
    if not isinstance(value, dict):
        return value
    if value.keys() == {"$from"}:
        return resolve_reference(document, value["$from"])
    return {key: bind(item, document) for key, item in value.items()}


class Project:
    def __init__(self, directory, adapter_dir="tools/workflow_agent"):
        self.root = Path(directory).resolve()
        folder = Path(adapter_dir)
        if folder.parts[-2:] != ("tools", "workflow_agent"):
            raise ValueError("Select a product's tools/workflow_agent directory.")
        self.adapter = within(self.root, folder / "run.py")
        self.catalog = Catalog(self.root, within(self.root, folder / "catalog.json"))

    def provenance(self):
        record = {
            "project": self.catalog.project,
            "adapter_sha256": hashlib.sha256(self.adapter.read_bytes()).hexdigest(),
            "checkout_head": None, "tracked_files_modified": None,
        }
        try:
            head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=self.root,
                                  capture_output=True, text=True, timeout=5)
            if head.returncode == 0:
                record["checkout_head"] = head.stdout.strip()
                status = subprocess.run(["git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=no"],
                                        cwd=self.root, capture_output=True, text=True, timeout=8)
                if status.returncode == 0:
                    record["tracked_files_modified"] = bool(status.stdout.strip())
        except (OSError, subprocess.TimeoutExpired):
            pass
        return record


def load_projects(mapping, base):
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Supply a project map with at least one local checkout.")
    projects = {}
    for alias, spec in mapping.items():
        if not isinstance(alias, str) or not IDENTIFIER.fullmatch(alias):
            raise ValueError("Each project needs a short lowercase alias.")
        root = spec.get("root") if isinstance(spec, dict) else spec
        adapter_dir = spec.get("adapter_dir", "tools/workflow_agent") if isinstance(spec, dict) else "tools/workflow_agent"
        if not isinstance(root, str) or not root.strip() or not isinstance(adapter_dir, str):
            raise ValueError(f"Supply a checkout directory for {alias}.")
        projects[alias] = Project(Path(base) / root, adapter_dir)
    return projects


def find_workflows(projects, query=""):
    return [
        {"project": alias, "catalog": project.catalog.project, **workflow}
        for alias, project in projects.items() for workflow in project.catalog.search(query)
    ]


@asynccontextmanager
async def connect(project, offline):
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("Install uv to start the project's normal workflow adapter.")
    args = ["run", "--no-project", "--python", sys.executable]
    if offline:
        args.append("--offline")
    args += ["--script", str(project.adapter), "serve"]
    params = StdioServerParameters(command=uv, args=args, cwd=str(project.root),
                                  env={"PYTHONDONTWRITEBYTECODE": "1", "UV_NO_PROGRESS": "1"})
    timeout = timedelta(seconds=45)
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timeout) as session:
            await session.initialize()
            listed = await session.list_tools()
            entries = list(listed.tools)
            while listed.nextCursor:
                listed = await session.list_tools(cursor=listed.nextCursor)
                entries.extend(listed.tools)
            tools = {
                tool.name: tool for tool in entries if tool.name in LOCAL_OPERATIONS
                and tool.annotations and tool.annotations.readOnlyHint is True
                and tool.annotations.openWorldHint is False and tool.annotations.destructiveHint is not True
            }
            yield session, tools


def schema_issue(tool, args):
    schema = tool.inputSchema
    unknown = set(args) - set(schema.get("properties", {}))
    if unknown:
        return "Unknown argument(s): " + ", ".join(sorted(unknown))
    validator = Draft202012Validator(schema, registry=Registry(), format_checker=FormatChecker())
    issue = next(validator.iter_errors(args), None)
    return issue.message if issue else None


def available(tools, project, step, args):
    named = step.get("tool")
    for tool in tools.values():
        if named and named != tool.name:
            continue
        if tool.name in {"review_draft", "inspect_workflow"} and (not isinstance(args.get("workflow_id"), str) or args["workflow_id"] not in project.catalog.entries):
            continue
        if not schema_issue(tool, args):
            yield tool


async def choose(step, args, projects, cached_tools, model, offline, connector):
    if "project" in step and "tool" in step:
        return step["project"], step["tool"], "named"
    aliases = [step["project"]] if "project" in step else list(projects)
    candidates = {}
    for alias in aliases:
        project = projects[alias]
        if alias not in cached_tools:
            async with connector(project, offline) as (_, tools):
                cached_tools[alias] = tools
        for tool in available(cached_tools[alias], project, step, args):
            candidates[alias + "." + tool.name] = (alias, tool)
    if not candidates:
        raise ValueError("No local operation accepts the supplied fields and workflow ID.")
    if model and "intent" in step:
        choices = [{"id": key, "title": tool.name, "purpose": projects[alias].catalog.project + ". " + (tool.description or "")}
                   for key, (alias, tool) in candidates.items()]
        key = await asyncio.to_thread(select_local, model, step["intent"], choices)
        if key is None:
            raise ValueError("The local model could not match the intent to an available operation.")
        mode = "local_model"
    elif len(candidates) == 1:
        key = next(iter(candidates))
        mode = "schema"
    else:
        raise ValueError("Several local operations match. Name a project and tool or use a local model: "
                         + ", ".join(candidates))
    alias, tool = candidates[key]
    return alias, tool.name, mode


def unpack(reply, tool):
    text = [part.text for part in reply.content if part.type == "text"]
    if reply.isError:
        raise ValueError(" ".join(text)[:1600] or f"{tool.name} returned an error.")
    value = reply.structuredContent
    if value is not None:
        if set((tool.outputSchema or {}).get("properties", {})) == {"result"} and set(value) == {"result"}:
            return value["result"]
        return value
    if len(text) != 1:
        raise ValueError(f"{tool.name} returned no JSON result.")
    return json.loads(text[0])


def validate_job(job, projects):
    if not isinstance(job, dict) or job.get("version") != 1 or not isinstance(job.get("inputs", {}), dict):
        raise ValueError("Supply a version 1 job with an inputs object.")
    steps = job.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise ValueError("Supply between 1 and 100 workflow steps.")
    ids = set()
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not IDENTIFIER.fullmatch(step["id"]):
            raise ValueError("Each step needs a short lowercase ID.")
        if step["id"] in ids:
            raise ValueError(f"Repeated step ID: {step['id']}")
        ids.add(step["id"])
        if "project" in step and (not isinstance(step["project"], str) or step["project"] not in projects):
            raise ValueError(f"Unknown project in step {step['id']}.")
        after = step.get("after", [])
        if not isinstance(after, list) or not all(isinstance(name, str) and IDENTIFIER.fullmatch(name) for name in after):
            raise ValueError(f"Supply a list of prerequisite step IDs in {step['id']}.")
        if not isinstance(step.get("arguments"), dict):
            raise ValueError(f"Supply an arguments object for {step['id']}.")
        if ("intent" in step) == ("tool" in step):
            raise ValueError(f"Choose a tool name or a routing intent in {step['id']}.")
        choice = step.get("tool", step.get("intent"))
        if not isinstance(choice, str) or not choice.strip():
            raise ValueError(f"Supply a nonempty tool name or intent in {step['id']}.")


def error_message(error):
    # anyio can wrap a child-process error on exit.
    nested = getattr(error, "exceptions", ())
    return " / ".join(error_message(item) for item in nested) if nested else str(error)


def prior_results(value):
    if isinstance(value, list):
        return set().union(*(prior_results(item) for item in value))
    if not isinstance(value, dict):
        return set()
    if value.keys() == {"$from"}:
        pointer = value["$from"]
        if isinstance(pointer, str) and pointer.startswith("/results/"):
            return {pointer.split("/", 3)[2]}
        return set()
    return set().union(*(prior_results(item) for item in value.values()))


def ordered_steps(steps):
    order, done = [], set()
    pending = [(step, prior_results(step["arguments"]) | set(step.get("after", []))) for step in steps]
    while pending:
        ready = [(step, deps) for step, deps in pending if deps <= done]
        if not ready:
            missing = sorted(set().union(*(deps - done for _, deps in pending)))
            raise ValueError("Missing or circular result references: " + ", ".join(missing))
        for step, deps in ready:
            order.append(step)
            done.add(step["id"])
        pending = [(step, deps) for step, deps in pending if step["id"] not in done]
    return order


def job_from_records(goal, records):
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("Describe the work the local agent should carry out.")
    if not isinstance(records, dict) or not records:
        raise ValueError("Supply a JSON object of named input records.")
    return {"version": 1, "steps": [
        {"id": name, "intent": goal + " Requested output: " + name, "arguments": record}
        for name, record in records.items()
    ]}


async def run_job(projects, job, *, model=None, offline=False, connector=connect):
    validate_job(job, projects)
    order = ordered_steps(job["steps"])
    state = {"inputs": job.get("inputs", {}), "results": {}}
    receipt = {"version": 1, "job_sha256": digest(job), "status": "incomplete",
               "projects": {}, "steps": [], "pending": [step["id"] for step in order]}
    cached_tools = {}
    for step in order:
        step_id = step["id"]
        entry = {"id": step_id}
        receipt["steps"].append(entry)
        receipt["pending"].remove(step_id)
        try:
            args = bind(step["arguments"], state)
            if not isinstance(args, dict):
                raise ValueError("The arguments reference must resolve to an object.")
            alias, name, mode = await choose(step, args, projects, cached_tools, model, offline, connector)
            entry.update(project=alias, tool=name, selection=mode, arguments_sha256=digest(args))
            if mode == "local_model":
                entry["model"] = model
            project = projects[alias]
            origin = project.provenance()
            if origin != receipt["projects"].setdefault(alias, origin):
                raise ValueError("The selected checkout changed during this job. Rerun it from a stable checkout.")
            # One live adapter at a time keeps a portfolio search within a laptop's memory.
            async with connector(project, offline) as (session, live_tools):
                cached_tools[alias] = live_tools
                if name not in live_tools:
                    raise ValueError(f"The project does not expose the local operation {name}.")
                tool = live_tools[name]
                issue = schema_issue(tool, args)
                if issue:
                    raise ValueError(f"Arguments for {name}: {issue}")
                result = unpack(await session.call_tool(name, args), tool)
            entry.update(result=result, result_sha256=digest(result))
            if name == "review_draft" and (
                not isinstance(result, dict) or result.get("valid") is not True or result.get("review_notes")
            ):
                entry["status"] = receipt["status"] = "needs_review"
                return receipt
            entry["status"] = "completed"
            state["results"][step_id] = result
        except Exception as error:
            entry.update(status="failed", error=error_message(error)[:2000])
            return receipt
    receipt["status"] = "completed"
    return receipt
