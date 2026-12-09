"""Verify the review operations that a local product actually serves over MCP."""

from itertools import chain

from .portfolio import connect, digest, error_message, load_projects, unpack


def require_fields(actual, expected, label):
    if not isinstance(actual, dict) or not expected.keys() <= actual.keys():
        raise ValueError(f"{label} omits fields from the checked-in contract.")
    if digest({key: actual[key] for key in expected}) != digest(expected):
        raise ValueError(f"{label} differs from the checked-in contract.")


def review_cases(catalog, key):
    item, schema, *_ = catalog.entry(key)
    example = item["example"]
    yield "example", example
    # Some schemas intentionally accept any object. Test an invalid field only when
    # the actual contract defines one. The wire-level non-object check always runs.
    missing = ({name: value for name, value in example.items() if name != field}
               for field in schema.get("required", []))
    changed = ({**example, field: value} for field in schema.get("properties", {})
               for value in (None, [], {}, False, -1, ""))
    for record in chain(missing, changed):
        if not catalog.validate(key, record)["valid"]:
            yield "invalid_field", record
            break
    for check in item.get("checks", []):
        record = dict(example)
        when = check.get("when")
        if when:
            record[when["field"]] = when["equals"][0]
        for field in check["fields"]:
            record.pop(field, None)
        if check["message"] not in catalog.review(key, record)["review_notes"]:
            raise ValueError(f"{key} has an evidence check the example cannot exercise.")
        yield "missing_evidence", record


async def check_project(project, offline, connector):
    catalog = project.catalog
    catalog.verify()
    if not catalog.entries:
        raise ValueError("The checkout has no workflows to verify.")
    before = project.provenance()
    checked = []
    async with connector(project, offline) as (session, tools):
        names = {"find_workflows", "inspect_workflow", "review_draft"}
        missing = names.difference(tools)
        if missing:
            raise ValueError("Missing local review tools: " + ", ".join(sorted(missing)))

        async def call(name, args):
            return unpack(await session.call_tool(name, args), tools[name])

        listing = await call("find_workflows", {"query": ""})
        if not isinstance(listing, list) or sorted(row["id"] for row in listing) != sorted(catalog.entries):
            raise ValueError("The running server lists a different set of workflows.")
        for key in catalog.entries:
            label = catalog.inspect(key)
            actual = await call("inspect_workflow", {"workflow_id": key})
            require_fields(actual, label, f"{key} source inspection")
            probes = []
            for kind, record in review_cases(catalog, key):
                result = await call("review_draft", {"workflow_id": key, "record": record})
                require_fields(result, catalog.review(key, record), f"{key} {kind} review")
                probes.append(kind)
            reply = await session.call_tool("review_draft", {"workflow_id": key, "record": []})
            if not reply.isError:
                raise ValueError(f"{key} accepted a non-object MCP record.")
            checked.append({"id": key, "schema_sha256": label["schema_sha256"], "sources": label["sources"],
                            "probes": [*probes, "non_object"]})
    if before != project.provenance():
        raise ValueError("The checkout changed during verification.")
    return {"status": "passed", "source": before, "workflows": checked}


async def verify_projects(mapping, base, *, offline=False, connector=connect):
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Supply a project map with at least one local checkout.")
    results = {}
    for alias, spec in mapping.items():
        try:
            project = load_projects({alias: spec}, base)[alias]
            results[alias] = await check_project(project, offline, connector)
        except Exception as error:
            results[alias] = {"status": "failed", "error": error_message(error)[:1600]}
    passed = sum(entry["status"] == "passed" for entry in results.values())
    return {"version": 1, "status": "completed" if passed == len(results) else "incomplete",
            "passed": passed, "failed": len(results) - passed, "projects": results}
