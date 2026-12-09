import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { economics, runAgent, searchPlaybooks } from './agent.mjs';

const playbooks = JSON.parse(await readFile(new URL('./playbooks.json', import.meta.url)));
const task = 'Design a paid pilot offer';
const figures = economics({ price: '49.00', cost: '14.25', fixed: '100' });

test('the offline agent matches a playbook and computes from supplied figures without a network', async () => {
  const result = await runAgent({ task, figures, playbooks, request: assert.fail });
  assert.equal(result.observations[0].result[0].id, 'pilot-offer');
  assert.deepEqual(result.nextSteps, playbooks.find((book) => book.id === 'pilot-offer').steps);
  assert.equal(result.observations[1].result.contributionPerSaleCents, 3475);
  assert.equal(result.observations[1].result.breakEvenSales, 3);
});
test('unknown topics produce no invented matches', () => assert.deepEqual(searchPlaybooks(playbooks, 'xylophonic'), []));
test('cost assumptions must be explicit and loss-making sales cannot recover fixed costs', () => {
  assert.equal(economics({}), null);
  for (const price of ['2e2', '-1', '10x', '1.234']) assert.throws(() => economics({ price, cost: '1' }));
  assert.throws(() => economics({ price: '10' }));
  assert.equal(economics({ price: '2', cost: '3', fixed: '9' }).breakEvenSales, null);
});
const metadata = { details: { format: 'gguf' }, capabilities: ['tools'] };
function localModel(replies, seen) {
  return async (url, options) => {
    assert.equal(new URL(url).hostname, '127.0.0.1');
    seen.push(JSON.parse(options.body));
    return Response.json(replies.shift());
  };
}
const toolCall = (name, args) => ({ message: { role: 'assistant', content: '', tool_calls: [{ function: { name, arguments: args } }] } });
test('the model receives the actual tool result before its final answer', async () => {
  const seen = [];
  const result = await runAgent({ task, playbooks, figures, model: 'fixture', request: localModel([
    metadata, toolCall('estimate_unit_economics', {}), { message: { role: 'assistant', content: 'Three sales.' } },
  ], seen) });
  assert.equal(result.answer, 'Three sales.');
  assert.equal(JSON.parse(seen.at(-1).messages.at(-1).content).breakEvenSales, 3);
});
test('a cloud model is rejected before it receives the task', async () => {
  const seen = [];
  await assert.rejects(runAgent({ task, playbooks, model: 'fixture', request: localModel([{ ...metadata, remote_host: 'cloud' }], seen) }), /local GGUF/);
  assert.equal(seen.length, 1);
  assert.deepEqual(seen[0], { model: 'fixture' });
});
test('unknown tools cannot execute', async () => {
  await assert.rejects(runAgent({ task, playbooks, model: 'fixture', request: localModel([metadata, toolCall('run_command', {})], []) }), /Unknown tool/);
});
test('a model can recover from invalid arguments but cannot replace the operator’s price', async () => {
  const result = await runAgent({ task, figures, playbooks, model: 'fixture', request: localModel([
    metadata, toolCall('estimate_unit_economics', { price: 999 }), toolCall('estimate_unit_economics', {}),
    { message: { role: 'assistant', content: 'Three sales.' } },
  ], []) });
  assert.ok(result.observations[0].result.error);
  assert.equal(result.observations[1].result.unitPriceCents, 4900);
});
test('the agent stops when a model keeps calling tools', async () => {
  await assert.rejects(runAgent({ task, playbooks, model: 'fixture', request: localModel([
    metadata, ...Array(5).fill(toolCall('search_playbooks', { query: 'pilot' })),
  ], []) }), /tool budget/);
});
