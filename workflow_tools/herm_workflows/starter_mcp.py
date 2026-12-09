"""Expose independently runnable local quotation agents to an MCP client."""
import asyncio
import json
import os
from pathlib import Path
import re
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("Hermetica pilot quotations")


def projects():
    location = os.environ.get("HERM_STARTER_PROJECTS")
    if not location:
        raise ValueError("Set HERM_STARTER_PROJECTS to your local checkout map.")
    source = Path(location).expanduser().resolve()
    mapping = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Use an object mapping project aliases to trusted local checkouts.")
    found = {}
    for name, path in mapping.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", name) or name in {".", ".."}:
            raise ValueError("Use a short project alias containing letters, numbers, dots, dashes or underscores.")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("Each project needs a checkout directory.")
        found[name] = (source.parent / Path(path).expanduser()).resolve()
    return found


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
def list_quote_starters() -> dict:
    """List the local quotation agents configured by the operator."""
    return {"projects": sorted(projects())}


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
async def prepare_pilot_quote(project: str, brief: dict[str, Any]) -> dict:
    """Prepare the supplied customer HTML, UBL quotation when tax is known, and private cost receipt locally."""
    project_dir = projects().get(project)
    if not project_dir or not all((project_dir / name).is_file() for name in ("agent.mjs","pilot-quote.mjs","playbooks.json")):
        raise ValueError("Select a configured checkout with the quotation agent installed.")
    raw = json.dumps(brief, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) > 1024 * 1024:
        raise ValueError("Supply a quotation brief up to 1 MiB.")
    root = Path(os.environ.get("HERM_QUOTE_OUTBOX") or "~/.local/share/hermetica/pilot-quotes").expanduser().resolve()
    proc = await asyncio.create_subprocess_exec("node", "agent.mjs", "--quote", "-", "--out", str(root / project),
        cwd=project_dir, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={k: os.environ[k] for k in ("PATH","HOME","SYSTEMROOT","TEMP","TMP","TMPDIR") if k in os.environ})
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(raw), timeout=30)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode:
        raise ValueError(stderr.decode(errors="replace").strip()[:500] or "The local quotation agent failed.")
    result = json.loads(stdout)
    return {"project": project, "quotation": result["quotation"], "files": result["files"]}


def main():
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
