import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { promisify } from 'node:util';
import { runAgent } from './agent.mjs';
import { preparePilotQuote, savePilotQuote } from './pilot-quote.mjs';

const example = JSON.parse(await readFile(new URL('pilot.example.json', import.meta.url)));
const quote = changes => preparePilotQuote({ ...example, ...changes });
const sha = value => createHash('sha256').update(value).digest('hex');
async function directory(t) {
  const folder = await mkdtemp(join(tmpdir(), 'pilot-quote-'));
  t.after(() => rm(folder,{recursive:true,force:true}));
  return folder;
}
test('the customer files share exact prices and terms while unit costs and estimates stay in the owner receipt', () => {
  const packet = quote();
  assert.deepEqual(packet.summary, {status:'quoted',reference:example.reference,currency:'AUD',items:2,subtotal:'118.00',taxAmount:'11.80',total:'129.80'});
  const receipt = JSON.parse(packet.owner);
  assert.equal(receipt.costs.variableCost,'35.90');
  assert.equal(receipt.costs.contribution,'82.10');
  assert.equal(receipt.costs.afterFixedCost,'57.10');
  for (const [name, data] of Object.entries(packet.files)) {
    assert.ok(data.includes('129.80') && data.includes(example.reference) && data.includes(example.acceptance[0]));
    assert.doesNotMatch(data,/unitCost|fixedCost|14\.25|7\.40|35\.90|82\.10|57\.10/);
    assert.equal(receipt.customerFileSha256[name],sha(data));
  }
  assert.equal(packet.revision,sha(packet.owner));
});
test('missing tax only produces an indicative document and an explicit zero produces a valid total', () => {
  const estimate = quote({taxAmount:null});
  assert.equal(estimate.summary.status,'indicative'); assert.equal(estimate.summary.total,null);
  assert.deepEqual(Object.keys(estimate.files),['quotation.html']);
  assert.match(estimate.files['quotation.html'], /Pending tax amount/);
  const explicit = quote({taxAmount:0});
  assert.equal(explicit.summary.total,'118.00');
  assert.match(explicit.files['quotation.xml'], /<cbc:TaxAmount currencyID="AUD">0.00</);
  assert.notEqual(explicit.revision,estimate.revision);
});
test('fractional quantities round each line in the specified currency and preserve negative contribution', () => {
  const line = { description:'One service', quantity:'1.250', unit:'hour', unitPrice:'1.02', unitCost:'2.00' };
  const packet = quote({items:[line,line],taxAmount:'0.00',fixedCost:'0'});
  assert.equal(packet.summary.total,'2.56');
  assert.equal(JSON.parse(packet.owner).costs.afterFixedCost,'-2.44');
  assert.match(packet.files['quotation.xml'], /unitCode="HUR">1.25</);
  for (const [currency,price,total] of [['JPY','101.00','126'],['KWD','1.234','1.543']]) {
    const result = quote({currency,items:[{...line,unitPrice:price,unitCost:null}],taxAmount:0,fixedCost:null});
    assert.equal(result.summary.total,total);
    assert.equal(JSON.parse(result.owner).costs.variableCost,null);
  }
});
test('unrecorded variable or fixed costs remain unknown without changing the customer price', () => {
  const originals = quote();
  for (const changes of [{fixedCost:null},{items:example.items.map(i=>({...i,unitCost:null}))}]) {
    const packet=quote(changes), costs=JSON.parse(packet.owner).costs;
    assert.equal(costs.afterFixedCost,null);
    assert.deepEqual(packet.files,originals.files);
    assert.notEqual(packet.revision,originals.revision);
  }
});
test('internal cost and quantity calculations stay exact beyond the JavaScript safe-integer range', () => {
  const packet=quote({items:[{description:'Bulk units',quantity:'100000000000',unitPrice:'123456789.12'}],taxAmount:'0.01'});
  assert.equal(packet.summary.total,'12345678912000000000.01');
});
test('Unicode and literal markup round trip as text and invalid commercial inputs are identified', () => {
  const packet=quote({seller:'Atelier <A> & B',buyer:'Café “Eight”',terms:'A\r\nB'});
  for (const content of Object.values(packet.files)) {
    assert.ok(content.includes('Atelier &lt;A&gt; &amp; B') && content.includes('Café “Eight”') && content.includes('A\nB'));
  }
  for (const changes of [{validUntil:'2026-01-01'},{issueDate:'2027-02-29'},{currency:'QQQ'},{taxAmount:'11.801'},
    {scope:'text\u0000'},{acceptance:7},{items:[]},{items:[{description:'A',quantity:0,unitPrice:1}]},
    {items:[{description:'A',quantity:1,unitPrice:1,unit:'invalid'}]},{taxRtae:'0'}]) assert.throws(()=>quote(changes));
});
test('concurrent or repeated exports reuse complete files and preserve later owner edits', async t => {
  const dir=await directory(t), packet=quote();
  const saved=await Promise.all(Array.from({length:6},()=>savePilotQuote(packet,dir)));
  assert.equal(saved.filter(s=>s.status==='created').length,1);
  assert.equal(new Set(saved.map(s=>s.revision)).size,1);
  const first=saved[0];
  assert.deepEqual((await readdir(first.customer)).sort(),['quotation.html','quotation.xml']);
  assert.equal((await readdir(dir)).length,1);
  await writeFile(join(first.customer,'quotation.html'),'edited by owner');
  await assert.rejects(savePilotQuote(packet,dir),/edited/);
  assert.equal(await readFile(join(first.customer,'quotation.html'),'utf8'),'edited by owner');
  assert.notEqual((await savePilotQuote(quote({terms:'Revised terms'}),dir)).revision,first.revision);
});
test('the normal CLI prepares the supplied brief and exposes only quoted figures in its tool observation', async t=>{
  const root=await directory(t);
  const {stdout}=await promisify(execFile)(process.execPath,['agent.mjs','--quote','pilot.example.json','--out',root],{cwd:new URL('.',import.meta.url)});
  const result=JSON.parse(stdout), observation=result.observations.find(o=>o.tool==='prepare_pilot_quote');
  assert.equal(result.mode,'offline'); assert.equal(observation.selection,'operator');
  assert.deepEqual(observation.result,result.quotation);
  assert.equal(result.files.status,'created');
  assert.ok((await readFile(result.files.owner,'utf8')).includes('57.10'));
});
test('a local completion model can select the bound quote through a constrained operation list',async()=>{
  const packet=quote();
  const replies=[{details:{format:'gguf'},capabilities:['completion']},{message:{content:'{"operations":["prepare_pilot_quote"]}'}}];
  const seen=[];
  const result=await runAgent({task:'Prepare the quote',playbooks:[],model:'fixture',quote:packet.summary,
    request:async(url,init)=>{assert.equal(new URL(url).hostname,'127.0.0.1');seen.push(JSON.parse(init.body));return Response.json(replies.shift());}});
  assert.ok(seen[1].format.properties.operations);
  assert.equal(result.routing,'structured');assert.equal(result.observations[0].selection,'local_model');
  assert.equal(result.observations[0].result.total,'129.80');
  assert.ok(!JSON.stringify(seen).includes(example.buyer));
});
test('a model cannot choose unregistered operations or substitute its own price',async()=>{
  const packet=quote();
  for(const [caps,message] of [[['completion'],{content:'{"operations":["discard_files"]}'}],
    [['completion','tools'],{role:'assistant',tool_calls:[{function:{name:'prepare_pilot_quote',arguments:{unitPrice:'0.01'}}}]}]]) {
    const replies=[{details:{format:'gguf'},capabilities:caps},{message}];
    await assert.rejects(runAgent({task:'Prepare',playbooks:[],model:'fixture',quote:packet.summary,request:async()=>Response.json(replies.shift())}));
  }
});
