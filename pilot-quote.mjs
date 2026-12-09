import { createHash } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

const units = { each: 'C62', hour: 'HUR', day: 'DAY' };
const currencies = new Set(Intl.supportedValuesOf('currency'));
const hash = value => createHash('sha256').update(value).digest('hex');
const xmlCharacters = /^[\u0009\u000A\u000D\u0020-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]*$/u;

function field(value, label, limit = 500) {
  if (typeof value !== 'string' || !value.trim() || value.length > limit || !xmlCharacters.test(value)) {
    throw new Error('Supply valid text for ' + label + ' (up to ' + limit + ' characters).');
  }
  return value.trim().replace(/\r\n?/g, '\n');
}

function record(value, keys, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Supply an object for ' + label + '.');
  for (const key of Object.keys(value)) {
    if (!keys.includes(key)) throw new Error('Unrecognised field in ' + label + ': ' + key);
  }
}

function date(value, label) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) {
    throw new Error('Use YYYY-MM-DD for ' + label + '.');
  }
  const day = new Date(value + 'T00:00:00Z');
  if (!Number.isFinite(day.getTime()) || day.toISOString().slice(0, 10) !== value) throw new Error('Invalid ' + label + '.');
  return value;
}

// Keep amounts in integer minor units, with quantities scaled to thousandths.
function scaled(value, places, label) {
  if (!['number', 'string'].includes(typeof value)) throw new Error('Supply ' + label + ' as a decimal amount.');
  const match = /^(\d{1,12})(?:\.(\d+))?$/.exec(String(value));
  const fraction = (match?.[2] ?? '').replace(/0+$/, '');
  if (!match || fraction.length > places) {
    throw new Error(label + ' must be nonnegative with at most ' + places + ' decimal places.');
  }
  return BigInt(match[1] + fraction.padEnd(places, '0'));
}

function decimal(value, places) {
  if (value === null) return null;
  if (value < 0n) return '-' + decimal(-value, places);
  if (!places) return value.toString();
  const digits = value.toString().padStart(places + 1, '0');
  return digits.slice(0, -places) + '.' + digits.slice(-places);
}

function quoteValues(input) {
  record(input, ['reference', 'issueDate', 'validUntil', 'seller', 'buyer', 'currency', 'scope', 'items', 'taxAmount', 'fixedCost', 'acceptance', 'terms'], 'brief');
  const currency = field(input.currency, 'currency', 3).toUpperCase();
  if (!currencies.has(currency)) throw new Error('Use a recognised three-letter currency code.');
  const places = new Intl.NumberFormat('en', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits;
  const money = value => decimal(value, places);
  const optionalMoney = (value, label) => value == null ? null : scaled(value, places, label);
  const issueDate = date(input.issueDate, 'issueDate'), validUntil = date(input.validUntil, 'validUntil');
  if (validUntil < issueDate) throw new Error('validUntil must be on or after issueDate.');
  if (!Array.isArray(input.items) || !input.items.length || input.items.length > 100) throw new Error('Supply 1 to 100 items.');
  const acceptance = input.acceptance ?? [];
  if (!Array.isArray(acceptance) || acceptance.length > 50) throw new Error('Supply acceptance as a list of up to 50 conditions.');
  const tax = optionalMoney(input.taxAmount, 'taxAmount'), fixed = optionalMoney(input.fixedCost, 'fixedCost');
  let subtotal = 0n, variable = 0n, completeCosts = true;
  const costLines = [];
  const lines = input.items.map((item, index) => {
    const label = 'item ' + (index + 1);
    record(item, ['description', 'quantity', 'unit', 'unitPrice', 'unitCost'], label);
    const quantity = scaled(item.quantity, 3, label + ' quantity');
    if (quantity === 0n) throw new Error(label + ' quantity must be positive.');
    const unit = item.unit ?? 'each';
    if (typeof unit !== 'string' || !Object.hasOwn(units, unit)) throw new Error(label + ' unit must be each, hour or day.');
    const price = scaled(item.unitPrice, places, label + ' unitPrice');
    const cost = optionalMoney(item.unitCost, label + ' unitCost');
    const extension = (amount) => (quantity * amount + 500n) / 1000n;
    const amount = extension(price);
    const lineCost = cost === null ? null : extension(cost);
    subtotal += amount;
    if (lineCost === null) completeCosts = false;
    else variable += lineCost;
    costLines.push({ item: index + 1, unitCost: money(cost), lineCost: money(lineCost) });
    return { description: field(item.description, label + ' description', 1000),
      quantity: decimal(quantity, 3).replace(/\.?0+$/, ''), unit, unitPrice: money(price), amount: money(amount) };
  });
  const quote = {
    reference: field(input.reference, 'reference', 120), issueDate, validUntil, currency,
    seller: field(input.seller, 'seller'), buyer: field(input.buyer, 'buyer'),
    scope: field(input.scope, 'scope', 4000), items: lines,
    subtotal: money(subtotal), taxAmount: money(tax), total: money(tax === null ? null : subtotal + tax),
    acceptance: acceptance.map((text, index) => field(text, 'acceptance ' + (index + 1), 1500)),
    terms: input.terms == null ? null : field(input.terms, 'terms', 4000),
  };
  const contribution = completeCosts ? subtotal - variable : null;
  const costs = { items: costLines, variableCost: money(completeCosts ? variable : null), fixedCost: money(fixed),
    contribution: money(contribution), afterFixedCost: money(contribution !== null && fixed !== null ? contribution - fixed : null) };
  return { quote, costs };
}

const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' };
const escape = text => String(text).replace(/[&<>"']/g, char => entities[char]);

function xmlQuote(q) {
  const basic = (tag, value, attributes = '') => '<cbc:' + tag + attributes + '>' + escape(value) + '</cbc:' + tag + '>';
  const aggregate = (tag, children) => '<cac:' + tag + '>' + children + '</cac:' + tag + '>';
  const money = (tag, amount) => basic(tag, amount, ' currencyID="' + q.currency + '"');
  const party = (tag, name) => aggregate(tag, aggregate('Party', aggregate('PartyName', basic('Name', name))));
  const notes = [q.scope, ...q.acceptance.map(t => 'Acceptance condition: ' + t), ...(q.terms ? [q.terms] : [])];
  const totals = money('LineExtensionAmount', q.subtotal) + money('TaxExclusiveAmount', q.subtotal)
    + money('TaxInclusiveAmount', q.total) + money('PayableAmount', q.total);
  const lines = q.items.map((item, index) => aggregate('QuotationLine', aggregate('LineItem',
    basic('ID', index + 1) + basic('Quantity', item.quantity, ' unitCode="' + units[item.unit] + '"')
    + money('LineExtensionAmount', item.amount) + aggregate('Price', money('PriceAmount', item.unitPrice))
    + aggregate('Item', basic('Description', item.description)))));
  return ['<?xml version="1.0" encoding="UTF-8"?>',
    '<Quotation xmlns="urn:oasis:names:specification:ubl:schema:xsd:Quotation-2" xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2" xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2">',
    basic('UBLVersionID','2.1'), basic('ID',q.reference), basic('IssueDate',q.issueDate), ...notes.map(n => basic('Note',n)),
    basic('PricingCurrencyCode',q.currency), aggregate('ValidityPeriod',basic('EndDate',q.validUntil)),
    party('SellerSupplierParty',q.seller), party('BuyerCustomerParty',q.buyer), aggregate('TaxTotal',money('TaxAmount',q.taxAmount)),
    aggregate('QuotedMonetaryTotal',totals), ...lines, '</Quotation>', ''].join('\n');
}

function htmlQuote(q) {
  const value = amount => escape(q.currency + ' ' + amount);
  const title = q.total === null ? 'Indicative estimate' : 'Quotation';
  const rows = q.items.map(i => '<tr><th scope="row">' + escape(i.description) + '</th><td>' + escape(i.quantity + ' ' + i.unit)
    + '</td><td>' + value(i.unitPrice) + '</td><td>' + value(i.amount) + '</td></tr>').join('\n');
  const tax = q.taxAmount === null ? 'To be confirmed' : value(q.taxAmount);
  const total = q.total === null ? 'Pending tax amount' : value(q.total);
  return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    + '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'">'
    + '<title>' + title + ' ' + escape(q.reference) + '</title><style>'
    + '@page{size:A4;margin:18mm}*{box-sizing:border-box}body{margin:38px auto;padding:0 24px;max-width:830px;color:#192721;background:#fff;font:16px/1.5 system-ui,sans-serif;overflow-wrap:anywhere}'
    + 'header{border-top:5px solid #357354;border-bottom:1px solid #b4c6bc;padding:18px 0}h1,h2{font-family:Georgia,serif;line-height:1.2}h1{font-size:clamp(30px,6vw,46px);margin:4px 0}h2{font-size:22px;margin:22px 0 6px}p{white-space:pre-line;margin:6px 0}'
    + 'dl{display:grid;grid-template-columns:9em 1fr;gap:3px 12px}dd{margin:0}table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{text-align:right;vertical-align:top;padding:8px 4px;border-bottom:1px solid #cdd8d1}tr>*:first-child{text-align:left;width:40%}thead{background:#edf2ef}tbody th{font-weight:500}.sum{margin-left:auto;width:max-content;max-width:100%}.sum div{display:flex;justify-content:space-between;gap:20px}.total{margin-top:6px;border-top:2px solid #357354;padding-top:6px;font-size:1.15em}li{white-space:pre-line}h2{break-after:avoid}tr,li{break-inside:avoid}'
    + '@media(max-width:480px){body{padding:0 12px;margin:20px auto}dl{grid-template-columns:6em 1fr}th,td{font-size:.85em;padding:6px 2px}}@media print{body{max-width:none;margin:0;padding:0;font-size:10.5pt}}</style></head><body>'
    + '<header><strong>' + escape(q.seller) + '</strong><h1>' + title + '</h1><p>' + escape(q.reference) + '</p></header><main>'
    + '<dl><dt>Prepared for</dt><dd>' + escape(q.buyer) + '</dd><dt>Issued</dt><dd>' + q.issueDate + '</dd><dt>Valid through</dt><dd>' + q.validUntil + '</dd></dl>'
    + '<h2>Scope</h2><p>' + escape(q.scope) + '</p><h2>Pricing</h2><table><thead><tr><th>Item</th><th>Quantity</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>'
    + rows + '</tbody></table><div class="sum"><div><span>Subtotal before tax</span><span>' + value(q.subtotal) + '</span></div><div><span>Tax</span><span>' + tax
    + '</span></div><div class="total"><strong>Quoted total</strong><strong>' + total + '</strong></div></div>'
    + (q.acceptance.length ? '<h2>Acceptance criteria</h2><ul>' + q.acceptance.map(c => '<li>' + escape(c) + '</li>').join('') + '</ul>' : '')
    + (q.terms ? '<h2>Terms</h2><p>' + escape(q.terms) + '</p>' : '') + '</main></body></html>\n';
}

export function preparePilotQuote(input) {
  const { quote, costs } = quoteValues(input);
  const files = { 'quotation.html': htmlQuote(quote) };
  if (quote.total !== null) files['quotation.xml'] = xmlQuote(quote);
  const summary = { status: quote.total === null ? 'indicative' : 'quoted', reference: quote.reference, currency: quote.currency,
    items: quote.items.length, subtotal: quote.subtotal, taxAmount: quote.taxAmount, total: quote.total };
  const filesSha256 = Object.fromEntries(Object.entries(files).map(([name, body]) => [name, hash(body)]));
  const receipt = { version: 1, ...summary, costs, customerFileSha256: filesSha256 };
  const owner = JSON.stringify(receipt, null, 2) + '\n';
  return { summary, files, owner, revision: hash(owner) };
}

async function verifySaved(destination, packet) {
  const customer = join(destination,'customer');
  if (!(await lstat(destination)).isDirectory() || !(await lstat(customer)).isDirectory()) throw new Error('The saved quotation folder differs from its receipt.');
  const expected = Object.keys(packet.files).sort();
  if (JSON.stringify((await readdir(customer)).sort()) !== JSON.stringify(expected)) throw new Error('The customer folder has changed.');
  const entries = [[join(destination,'owner.json'), packet.owner], ...expected.map(name => [join(customer,name), packet.files[name]])];
  for (const [path, body] of entries) {
    if (!(await lstat(path)).isFile() || !(await readFile(path)).equals(Buffer.from(body))) throw new Error('The saved quotation was edited. Its files were preserved.');
  }
}

export async function savePilotQuote(packet, outputRoot) {
  const root = resolve(outputRoot), destination = join(root, 'quote-' + packet.revision);
  await mkdir(root, { recursive: true, mode: 0o700 });
  const result = status => ({ status, revision: packet.revision, customer: join(destination,'customer'), owner: join(destination,'owner.json') });
  try {
    await lstat(destination);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    const temp = await mkdtemp(join(root, '.preparing-'));
    try {
      await mkdir(join(temp,'customer'), { mode: 0o700 });
      for (const [name, body] of Object.entries(packet.files)) await writeFile(join(temp,'customer',name), body, { mode: 0o600 });
      await writeFile(join(temp,'owner.json'), packet.owner, { mode: 0o600 });
      try {
        await rename(temp,destination);
        return result('created');
      } catch (err) {
        if (!['ENOTEMPTY','EEXIST','EPERM'].includes(err.code)) throw err;
      }
    } finally { await rm(temp, { recursive: true, force: true }); }
  }
  await verifySaved(destination,packet);
  return result('reused');
}
