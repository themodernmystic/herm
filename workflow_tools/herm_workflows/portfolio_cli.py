"""Command-line interface to local cross-project workflows."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

from .portfolio import error_message, find_workflows, job_from_records, load_projects, run_job
from .verification import verify_projects


def write_new(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".portfolio-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.link(name, path)
    finally:
        os.unlink(name)


def main():
    parser = argparse.ArgumentParser(description="Find and run document workflows across local product checkouts.")
    parser.add_argument("--projects", type=Path, required=True, help="JSON map from project alias to checkout directory.")
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("find", help="Find source-backed workflows across the selected projects.")
    find.add_argument("query", nargs="?", default="")
    run = sub.add_parser("run", help="Execute a job and return a receipt containing the actual tool results.")
    run.add_argument("job", type=Path)
    agent = sub.add_parser("agent", help="Route named input records from a natural-language goal.")
    agent.add_argument("goal")
    agent.add_argument("records", type=Path, help="JSON object of named business or content records.")
    verify = sub.add_parser("verify", help="Check each live review server against the checkout and its examples.")
    for command in (run, agent):
        command.add_argument("--model", help="Use an installed local Ollama model to select operations.")
    for command in (run, agent, verify):
        command.add_argument("--offline", action="store_true", help="Use the existing uv dependency cache.")
        command.add_argument("--output", type=Path, help="Save the private receipt to a new file.")
    args = parser.parse_args()
    try:
        mapping = json.loads(args.projects.read_text(encoding="utf-8"))
        base = args.projects.resolve().parent
        if args.command == "find":
            projects = load_projects(mapping, base)
            print(json.dumps(find_workflows(projects, args.query), ensure_ascii=False, indent=2))
            return 0
        if args.output and os.path.lexists(args.output):
            raise ValueError("Choose a new output file. The requested path already exists.")
        if args.command == "verify":
            result = asyncio.run(verify_projects(mapping, base, offline=args.offline))
        else:
            projects = load_projects(mapping, base)
            if args.command == "agent":
                job = job_from_records(args.goal, json.loads(args.records.read_text(encoding="utf-8")))
            else:
                job = json.loads(args.job.read_text(encoding="utf-8"))
            result = asyncio.run(run_job(projects, job, model=args.model, offline=args.offline))
        encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            write_new(args.output, encoded.encode())
            print(json.dumps({"status": result["status"], "output": str(args.output)}))
        else:
            print(encoded, end="")
        return 0 if result["status"] == "completed" else 2
    except (OSError, ValueError, KeyError) as error:
        print(error_message(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
