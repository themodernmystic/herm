import hashlib
import json
import re
from pathlib import Path

import json5
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry


def within(root, relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Expected a relative project path: {relative}")
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError(f"Missing project source: {relative}")
    return target


STOP_WORDS = set(
    "a an and are as at be by can for from how i in is it me my of on or our that the their this to with would".split()
)


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.casefold())) - STOP_WORDS


class Catalog:
    def __init__(self, root, catalog_file):
        self.root = Path(root).resolve()
        data = json.loads(Path(catalog_file).read_text(encoding="utf-8"))
        self.project = data["project"]
        self.entries = {}
        for item in data["workflows"]:
            key = item["id"]
            if (
                not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key)
                or key in self.entries
            ):
                raise ValueError(f"Invalid or duplicate workflow ID: {key}")
            raw = within(self.root, item["schema"]).read_bytes()
            schema = json5.loads(raw.decode("utf-8"), allow_duplicate_keys=False)
            Draft202012Validator.check_schema(schema)
            if schema.get("type") != "object":
                raise ValueError(f"Expected a record schema for {key}")
            refs = []
            for ref in item["sources"]:
                content = within(self.root, ref["path"]).read_text(encoding="utf-8")
                anchor = ref["anchor"]
                if not anchor or anchor not in content:
                    raise ValueError(f"Source anchor missing for {key}: {ref['path']}")
                line = content.count("\n", 0, content.index(anchor)) + 1
                refs.append(f"{ref['path']}#L{line}")
            if not refs or not item["steps"] or not item["title"]:
                raise ValueError(
                    f"Workflow needs sources, a title and next steps: {key}"
                )
            validator = Draft202012Validator(
                schema, registry=Registry(), format_checker=FormatChecker()
            )
            self.entries[key] = (
                item,
                schema,
                refs,
                hashlib.sha256(raw).hexdigest(),
                validator,
            )

    def entry(self, key):
        if key not in self.entries:
            raise ValueError(
                "Unknown workflow. Use find_workflows to list available IDs."
            )
        return self.entries[key]

    def search(self, query, rank=None):
        entries = [e[0] for e in self.entries.values()]

        def summary(item):
            return {
                "id": item["id"],
                "title": item["title"],
                "purpose": item["purpose"],
            }

        if not query.strip():
            return [summary(e) for e in entries]
        terms = words(query)
        if rank is None:
            scores = [
                3 * len(terms & words(e["title"] + " " + e["id"]))
                + 2 * len(terms & words(" ".join(e["keywords"])))
                + len(terms & words(e["purpose"]))
                for e in entries
            ]
        else:
            texts = [
                e["title"] + ". " + e["purpose"] + " " + " ".join(e["keywords"])
                for e in entries
            ]
            scores = rank(query, texts)
        ranked = sorted(zip(scores, entries), key=lambda pair: -pair[0])
        return [
            summary(e) for score, e in ranked if score > (0 if rank is None else 0.20)
        ][:5]

    def inspect(self, key):
        item, schema, refs, digest, _ = self.entry(key)
        fields = {
            k: {p: v[p] for p in ("type", "enum", "format", "description") if p in v}
            for k, v in schema.get("properties", {}).items()
            if isinstance(v, dict)
        }
        return {
            "id": key,
            "project": self.project,
            "title": item["title"],
            "purpose": item["purpose"],
            "required": schema.get("required", []),
            "fields": fields,
            "steps": item["steps"],
            "schema": item["schema"],
            "schema_sha256": digest,
            "sources": refs,
        }

    def validate(self, key, record):
        item, _, refs, _, validator = self.entry(key)
        errors = []
        for issue in validator.iter_errors(record):
            pointer = "/" + "/".join(
                str(p).replace("~", "~0").replace("/", "~1")
                for p in issue.absolute_path
            )
            error = {
                "path": pointer if issue.absolute_path else "",
                "rule": issue.validator,
            }
            if issue.validator == "required" and isinstance(issue.instance, dict):
                error["missing"] = [
                    k for k in issue.validator_value if k not in issue.instance
                ]
            elif issue.validator in (
                "type",
                "enum",
                "format",
                "minimum",
                "maximum",
                "minLength",
                "maxLength",
                "minItems",
                "maxItems",
            ):
                error["expected"] = issue.validator_value
            if error not in errors:
                errors.append(error)
            if len(errors) == 25:
                break
        return {
            "workflow": key,
            "valid": not errors,
            "issues": errors,
            "schema": item["schema"],
            "sources": refs,
        }

    def review(self, key, record):
        result = self.validate(key, record)
        item = self.entry(key)[0]
        notes = []
        if isinstance(record, dict):
            for check in item.get("checks", []):
                when = check.get("when")
                if when and record.get(when["field"]) not in when["equals"]:
                    continue
                if any(
                    record.get(field) in (None, "", []) for field in check["fields"]
                ):
                    notes.append(check["message"])
        return {**result, "review_notes": notes, "next_steps": item["steps"]}

    def verify(self):
        for key, (item, _, _, _, _) in self.entries.items():
            fields = self.entry(key)[1].get("properties", {})
            for check in item.get("checks", []):
                needed = list(check["fields"])
                if "when" in check:
                    needed.append(check["when"]["field"])
                if not set(needed).issubset(fields):
                    raise ValueError(f"Evidence check cites an unknown field: {key}")
            if not self.validate(key, item["example"])["valid"]:
                raise ValueError(f"Example no longer matches its source schema: {key}")
            if self.validate(key, [])["valid"]:
                raise ValueError(f"Record unexpectedly accepted an array: {key}")
        return {"project": self.project, "verified": list(self.entries)}
