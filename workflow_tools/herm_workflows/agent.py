"""Select a workflow and check a supplied draft. Only the chosen contract can run."""

import json
from http.client import HTTPConnection


def post(route, payload):
    connection = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        connection.request(
            "POST",
            "/api/" + route,
            body=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(
                f"Local Ollama returned HTTP {response.status} for {route}."
            )
        return json.loads(response.read())
    finally:
        connection.close()


def select_local(model, task, candidates, request=post):
    info = request("show", {"model": model, "verbose": False})
    if (
        info.get("remote_model")
        or info.get("remote_host")
        or info.get("details", {}).get("format") != "gguf"
    ):
        raise ValueError("Select an installed local GGUF model for workflow routing.")
    ids = [item["id"] for item in candidates]
    schema = {
        "type": "object",
        "properties": {"workflow": {"type": "string", "enum": [*ids, "unmatched"]}},
        "required": ["workflow"],
        "additionalProperties": False,
    }
    system = "Match a request to a workflow ID by meaning. Select the closest applicable workflow. Use unmatched for unrelated requests. Reply with the workflow ID in JSON."
    message = request(
        "chat",
        {
            "model": model,
            "stream": False,
            "format": schema,
            "options": {"temperature": 0, "num_predict": 96},
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": "Available workflows:\n"
                    + "\n".join(
                        item["id"]
                        + " = "
                        + item.get("title", "")
                        + ". "
                        + item.get("purpose", "")
                        for item in candidates
                    )
                    + "\n\nRequest: "
                    + task,
                },
            ],
        },
    )
    choice = json.loads(message["message"]["content"])["workflow"]
    if choice == "unmatched":
        return None
    if choice not in ids:
        raise ValueError("The local model selected a workflow outside the catalogue.")
    return choice


def run(catalog, task, record=None, model=None, rank=None):
    if not task.strip():
        raise ValueError("Describe the work you want to review.")
    matches = catalog.search(task, rank)
    if model:
        choice = select_local(model, task, matches or catalog.search(""))
    else:
        choice = matches[0]["id"] if matches else None
    if not choice:
        return {
            "workflow": None,
            "available_workflows": catalog.search(""),
            "next_steps": [
                "Choose a listed workflow or describe the task more specifically."
            ],
        }
    details = catalog.inspect(choice)
    result = {
        "selection": "local_model"
        if model
        else "semantic_search"
        if rank
        else "keyword_search",
        "workflow": choice,
        "title": details["title"],
        "required": details["required"],
        "schema": details["schema"],
        "sources": details["sources"],
        "next_steps": details["steps"],
    }
    if record is not None:
        result["review"] = catalog.review(choice, record)
    return result
