# Local agent starter

Run a project playbook, estimate unit economics, or let an installed local model choose tools. The offline workflow runs on Node.js 22+ with no package installation, account or API key.

```sh
node agent.mjs "prepare a paid pilot" --price 49 --cost 14.25 --fixed 100
node --test agent.test.mjs
```

With those example inputs, a sale contributes 34.75 in the chosen currency and three sales cover the fixed cost. Use the same currency for every amount. The result includes the playbook steps and the inputs behind the estimate.

Edit `playbooks.json` to add project-specific tasks. Give each playbook a stable ID, search keywords, concrete steps and a source a person can check. Search works offline and returns up to three matches.

## Local model mode

With Ollama running on this computer and a tool-capable GGUF model already installed, supply the model name shown by `ollama list`:

```sh
node agent.mjs --model YOUR_LOCAL_MODEL "Find the pilot playbook and calculate break-even" --price 49 --cost 14.25 --fixed 100
```

The model can request a playbook lookup or a calculation using the figures you supplied. The agent returns tool observations with the answer and limits each run to five model turns and eight calls. The endpoint is fixed to the loopback address; cloud-backed models are rejected before the task is sent. Model downloads and local compute have separate hardware and licence requirements. [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling)

The starter code uses the MIT licence.

## Source-grounded workflows

The [workflow tools](workflow_tools/README.md) give local agents a searchable catalogue, field-level draft validation and a Model Context Protocol server. Try the included example with `uv run --project workflow_tools python workflow_tools/examples/run.py verify`.

## Work across local projects

The [portfolio agent](workflow_tools/PORTFOLIO.md) can find source-backed workflows across checkouts and use one product’s actual output as input to another. It supports record reviews and local document generation. A job can run with no model, or an installed Ollama model can choose among compatible project tools.
