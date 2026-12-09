# Local agent starter

Run a project playbook, estimate unit economics, or let an installed local model choose tools. The offline workflow runs on Node.js 22+ with no package installation, account or API key.

```sh
node agent.mjs "prepare a paid pilot" --price 49 --cost 14.25 --fixed 100
node --test agent.test.mjs
```

With those example inputs, a sale contributes 34.75 in the chosen currency and three sales cover the fixed cost. Use the same currency for every amount. The result includes the playbook steps and the inputs behind the estimate.

Edit `playbooks.json` to add project-specific tasks. Give each playbook a stable ID, search keywords, concrete steps and a source a person can check. Search works offline and returns up to three matches.

## Prepare a customer quotation

Copy `pilot.example.json` and replace its fictional parties, dates, scope, line items and acceptance criteria. From the checkout, run:

```sh
node agent.mjs --quote pilot.example.json --out ./quotes
node --test agent.test.mjs pilot-quote.test.mjs
```

Open `customer/quotation.html` in the returned folder to read or print the quotation. The adjacent `quotation.xml` uses OASIS UBL 2.1 for purchasing systems. Only the `customer` directory is intended for the buyer. The separate `owner.json` contains internal costs, estimated contribution and checksums for the customer files. Generation is local. Sending the files, acceptance and payment are separate business events. [UBL Quotation specification](https://docs.oasis-open.org/ubl/os-UBL-2.1/UBL-2.1.html)

Unit prices exclude tax. Enter the seller’s total tax amount in `taxAmount`, including an explicit zero when applicable. If the amount is unknown, omit it to produce an indicative HTML estimate with the final total pending. Quantities may include three decimal places. Each line rounds to the currency’s minor unit. Missing unit costs or fixed costs remain unknown in the owner record.

Omit `--out` for a preview, or use `--quote -` to read JSON from standard input. Repeating the same brief reuses its files. Changed terms create another revision. A saved file edited by hand is preserved.

## Local model mode

With Ollama running on this computer and a tool-capable GGUF model already installed, supply the model name shown by `ollama list`:

```sh
node agent.mjs --model YOUR_LOCAL_MODEL "Find the pilot playbook and calculate break-even" --price 49 --cost 14.25 --fixed 100
```

The model can select playbook search, unit economics or the supplied quotation. Add `--model YOUR_LOCAL_MODEL` to the quote command to use local routing. An installed completion model without native tools can select operations through a constrained JSON response. If model routing fails during an explicitly requested quote, the agent reports the fallback and prepares the supplied figures directly. The endpoint is loopback and the agent checks that the model is a local GGUF before sending the task. Model downloads and hardware have their own requirements. [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling) · [Structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

The starter code uses the MIT licence.

## Source-grounded workflows

The [workflow tools](workflow_tools/README.md) give local agents a searchable catalogue, field-level draft validation and a Model Context Protocol server. Try the included example with `uv run --project workflow_tools python workflow_tools/examples/run.py verify`.

## Work across local projects

The [portfolio agent](workflow_tools/PORTFOLIO.md) can find source-backed workflows across checkouts and use one product’s actual output as input to another. It supports record reviews and local document generation. A job can run with no model, or an installed Ollama model can choose among compatible project tools.

For an MCP client, set `HERM_STARTER_PROJECTS` to a local JSON map such as `{"studio":"/path/to/trusted/agent-checkout"}` and set `HERM_QUOTE_OUTBOX` to the directory for private output. Start `uv run --project /path/to/herm/workflow_tools herm-starter-mcp`. The default outbox is `~/.local/share/hermetica/pilot-quotes`. The tools `list_quote_starters` and `prepare_pilot_quote` run the selected checkout’s actual agent. Pass its alias and the contents of your brief. The response includes the price and local file paths.
