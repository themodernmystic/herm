# Local portfolio agent

Search the workflows in several product checkouts or use their local MCP tools to produce a single result. A job runs on the operator’s machine. The normal product adapter starts via uv, and a record of each successful tool call includes its result and SHA-256 digest.

Use Python 3.12 and uv. Generators written in JavaScript also need the Node version specified by their product. Put the following in a local file called `projects.json`, substituting the trusted product checkout paths. Paths are relative to this file. For a nested product, its entry can be an object with `root` and `adapter_dir` fields. `adapter_dir` points to its `tools/workflow_agent` directory relative to the repository root.

~~~json
{
  "academy": "../course-product",
  "studio": "../campaign-product"
}
~~~

## Find and run work

From the root of this repository, list available workflows or ask the agent to route named records. These examples use a source lesson and a campaign brief. The agent discovers tools in the selected projects. `find` reads the source contracts directly without starting any product server.

~~~sh
uv run --project workflow_tools --python 3.12 herm-portfolio --projects projects.json find
uv run --project workflow_tools --python 3.12 herm-portfolio --projects projects.json find "delivery"
uv run --project workflow_tools --python 3.12 herm-portfolio --projects projects.json agent \
  "Create lesson flashcards and draft a campaign that quotes the lesson" records.json --output receipt.json
~~~

A `records.json` file can look like this for products that advertise the corresponding content tools. The campaign waits for the study cards, regardless of the order of the records.

~~~json
{
  "campaign": {
    "campaign_name": "Paper workshop",
    "campaign_goal": "Invite workshop enquiries",
    "platforms": ["email"],
    "source_excerpt": {"$from": "/results/cards/flashcards/0/source/excerpt"}
  },
  "cards": {
    "lesson_title": "Handmade paper",
    "lesson_content": "Press the damp sheet between clean blotters to remove excess water."
  }
}
~~~

The agent matches fields against the actual tool schemas. For a record review it also checks the workflow ID against the product catalogue. A unique match runs directly. For ambiguous input, use `--model` with an installed local GGUF model, or specify an exact project and tool in a job. Model selection uses the loopback Ollama service. Source text, prices and other arguments come from the supplied records and completed steps.

## Prepare and review a job invoice

For a trusted product that advertises `prepare_job_invoice`, supply a completed job, its billing terms and the selected quote when the price comes from a quote. A billing job can pass the generated invoice straight into the product’s review tool. Set `billing` to the product checkout in the local project map. This example assumes the product has an `invoice-draft` workflow.

~~~json
{
  "version": 1,
  "steps": [
    {"id": "draft", "project": "billing", "tool": "prepare_job_invoice", "arguments": {"$from": "/inputs/billing"}},
    {"id": "review", "project": "billing", "tool": "review_draft", "arguments": {
      "workflow_id": "invoice-draft", "record": {"$from": "/results/draft/invoice"}
    }}
  ],
  "inputs": {"billing": {
    "job": {"id": "repair-17", "name": "Workshop repair", "status": "completed",
            "client_name": "Example Workshop", "created_by": "billing@example.invalid"},
    "terms": {"source": "agreed_price", "agreed_amount": "50.00", "price_reference": "Work order 17",
              "tax_treatment": "none", "issue_date": "2027-01-04", "due_date": "2027-01-18"},
    "include_pdf": true
  }}
}
~~~

Replace the example job and terms with the contractor’s records. Run the job with `herm-portfolio --projects projects.json run billing.json --offline --output receipt.json` after installing the product’s dependencies. The private receipt records the result and its hash. The optional model routes requests locally. Preparing and reviewing this document does not issue it to a customer.

## Verify product adapters

From the same checkout, this command starts each selected product’s real MCP server in turn. It checks the workflow list, source citations and schema hashes against the files on disk. It submits each catalogue example, a field that violates the schema where one is available, and a record with missing evidence for each configured check. It also verifies that every review rejects an array where an object is required.

~~~sh
uv run --project workflow_tools --python 3.12 herm-portfolio --projects projects.json verify --output verification.json
~~~

After the dependencies are installed, add `--offline` after `uv run` and after `verify`. The private report records the checkout revision when available and the probes completed for each workflow. A failed checkout produces a nonzero exit status and a per-project error. The remaining projects are still tested. Verification exercises the three local review tools.

## Repeat a defined workflow

`run job.json` accepts a version 1 document with optional `inputs` and a list of `steps`. Each step needs a unique `id`, `arguments` and either a `tool` or a routing `intent`. `project` optionally narrows the search to one alias. An `after` list can require a review to finish before a generator runs. A single-key `{"$from": "/inputs/field"}` or `{"$from": "/results/step/field"}` copies a value using JSON Pointer. Dependencies are resolved before execution. The controller detects missing and circular step references.

~~~json
{
  "version": 1,
  "inputs": {"query": "handover"},
  "steps": [
    {"id": "find", "project": "studio", "tool": "find_workflows",
     "arguments": {"query": {"$from": "/inputs/query"}}}
  ]
}
~~~

The first adapter launch may install its declared dependencies. Add `--offline` after that installation to use the cache. At most one product adapter runs at a time. A fresh private output file is written atomically. If you omit `--output`, the complete JSON receipt goes to standard output.

The receipt records which project and tool ran, the input and result hashes, and the checkout head and whether tracked files had local changes. Untracked output files do not change this record. Review findings and failed calls stop the job, leave later work pending, and return exit status 2. Local drafts can contain the author’s source material. Customer messages, payment and fulfilment actions are outside this document workflow.

## Quote a retail basket

A trusted product can expose `prepare_crystal_order` to quote a basket from supplied catalogue records. Pass the following input file to `herm-portfolio agent "Quote the basket" inputs.json` with the product in your project map. The sample prices and stock are demo inputs. The operation returns priced quantities, the AUD total and a quote hash. The coordinator exposes the preview only. Stock reservations and observed payments belong to the shop's local ledger.

```json
{
  "quote": {
    "mode": "demo",
    "catalogue": [{"sku": "SAMPLE", "name": "Sample stone", "price": "3.10", "stock_quantity": 4}],
    "basket": {"order_ref": "DEMO-1", "buyer_ref": "SAMPLE-BUYER", "items": [{"sku": "SAMPLE", "quantity": 2}]}
  }
}
```
