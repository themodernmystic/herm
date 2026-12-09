# Local workflow tools

Give a local agent three tools over a product's checked-in workflows. It can find a workflow by intent, inspect the record fields and implementation references, and review a proposed JSON record. Results include file and line citations. Checking a draft also returns any product-specific evidence prompts that apply to it.

The command-line interface and Model Context Protocol server share one catalogue. Install Python 3.10+ and the project dependencies in a virtual environment. The supplied project adapter calls `herm_workflows.cli.main(root, catalog_path)`. Run its `verify` command after changing product schemas. `example <id>` prints a synthetic record for testing. `review <id> -` reads a proposed record from standard input and exits 1 on schema errors. Use `serve` for MCP stdio.

By default, search uses local keyword matching. Optional semantic search requires Python 3.12+, the `semantic` extra and a one-time `fetch-model`. It runs MiniLM with ONNX Runtime on the CPU. Only the two public model files are downloaded. Set `HERM_MODEL_CACHE` to choose their cache directory. Use `find --semantic "query"` or `serve --semantic` after setup.

The catalogue names a project and lists workflows with an ID, title, purpose, keywords, schema path, source anchors, next steps, a synthetic example and optional conditional evidence checks. JSON and JSONC schemas are read directly from the checkout. Local validation covers the source schema and the listed evidence checks. A live application's authorization, payment and delivery states require separate evidence.

Use `agent "review my delivery" --record proposed.json` to choose a workflow, inspect the required fields and review a draft in one command. With `--model <installed-ollama-model>`, an installed local GGUF model chooses from the listed workflows. The draft is validated in the Python process. The router sends the task and catalogue choices to the loopback model.

Run `python -m unittest discover -s tests` from this directory to exercise the library. Dependencies and weights retain their respective upstream licenses.

A product adapter can add native tools to the same stdio server by passing a local callable as `main(root, catalog_path, register_tools=register_tools)`. The callable receives the FastMCP server during startup. Registration comes from the installed adapter code. Catalog files supply only workflow data.
