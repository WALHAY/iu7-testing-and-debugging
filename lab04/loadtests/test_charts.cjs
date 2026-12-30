/* Interaction checks with a DOM double.
   These tests check behaviour and SVG data, not browser layout. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {mount} = require('./report_charts.js');

class NodeDouble {
  constructor(tag = 'div') {
    this.tag = tag; this.attributes = {}; this.dataset = {}; this.children = [];
    this.events = {}; this.style = {}; this.offsetWidth = 180; this.offsetHeight = 60;
  }
  setAttribute(key, value) {
    this.attributes[key] = String(value);
    if (key.startsWith('data-')) this.dataset[key.slice(5)] = String(value);
  }
  getAttribute(key) { return this.attributes[key]; }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return (this.text || '') + this.children.map(c => c.textContent).join(''); }
  addEventListener(event, callback) { (this.events[event] ||= []).push(callback); }
  fire(event, values = {}) { for (const callback of this.events[event] || []) callback(values); }
  getBoundingClientRect() { return {left: 20, top: 20, width: 10, height: 10}; }
  remove() { this.removed = true; }
  click() { this.fire('click'); }
  cloneNode(deep) {
    const copy = new NodeDouble(this.tag);
    for (const [key, value] of Object.entries(this.attributes)) copy.setAttribute(key, value);
    copy.text = this.text;
    if (deep) copy.children = this.children.map(n => n.cloneNode(true));
    return copy;
  }
  querySelectorAll(selector) {
    const matches = n => selector.startsWith('.') ? (n.attributes.class || '').split(' ').includes(selector.slice(1))
      : selector.startsWith('[') ? Object.hasOwn(n.attributes, selector.slice(1, -1)) : n.tag === selector;
    return this.children.flatMap(n => [...(matches(n) ? [n] : []), ...n.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}

function stats(value = 100) {
  return {count: 200, min: 0, max: value * 2, mean: value, median: value,
    p50: value * 0.5, p75: value * 0.75, p90: value * 0.9, p95: value * 0.95, p99: value * 0.99};
}
function model(name, scenario, scale = 1, status = 'completed') {
  const s = stats(), empty = {count: 0};
  const errors = {soak10: 10, soak20: 20}[scenario] || 0;
  const phase = {name: scenario.startsWith('soak') ? 'steady' : 'baseline', start: 10, end: 40,
    vus: 10, requests: 200, rps: 20, success_rps: 18, failure_rate: 0, invalid_http_fraction: errors / 100,
    latency_ms: s, valid_latency_ms: s, invalid_latency_ms: errors ? stats(5) : empty, stable: scale === 1};
  const resources = {app: Object.fromEntries(['cpu_percent', 'ram_bytes', 'disk_read_bytes_per_second', 'disk_write_bytes_per_second']
    .map(key => [key, stats(key === 'ram_bytes' ? 800 * 1024 ** 2 : 50)]))};
  const curve = [[0, 0], [50, 50], [75, 75], [90, 90], [95, 95], [99, 99], [100, 200]];
  const distribution = {curve, histogram: [[0, 100, 190], [100, 200, 10]]};
  return {name, result: {run: {status, plan: {name: scenario, scale, sla_ms: 1000, error_percent: errors}},
    latency_ms: {all: s, valid: s, invalid: errors ? stats(5) : empty}, phases: [phase],
    timeline: [0, 10, 20].map((start, index) => ({start, end: start + 10, vus: 10, rps: index === 1 ? 0 : 20,
      success_rps: index === 1 ? 0 : 18, unexpected_failure_rate: index === 1 ? null : 0,
      latency_ms: index === 1 ? empty : s, valid_latency_ms: index === 1 ? empty : s,
      invalid_latency_ms: errors && index !== 1 ? stats(5) : empty})),
    operations: {login: s}, rps: s, success_rps: s, measurement_resources: resources,
    steady_resources: resources, steady_analysis: null, recovery: {seconds: null}, conclusions: ['Fixture conclusion']},
    distributions: {all: distribution, valid: distribution, invalid: errors ? distribution : {curve: [], histogram: []}},
    rps_distribution: distribution, resource_points: {app: [[0, 40, 800 * 1024 ** 2, null, null], [10, 50, 810 * 1024 ** 2, 0, 10]]},
    files: {'requests.json': '../raw/requests.json'}, report: `${name}/index.html`, summary: `${name}/summary.json`, svg_files: {}};
}
function page(runs = null) {
  const doc = new NodeDouble('document'), ids = {};
  doc.createElement = tag => new NodeDouble(tag);
  doc.createElementNS = (_, tag) => new NodeDouble(tag);
  doc.createTextNode = text => {const n = new NodeDouble('#text'); n.textContent = text; return n;};
  doc.getElementById = id => ids[id] || doc.querySelectorAll('[id]').find(node => node.getAttribute('id') === id);
  doc.body = new NodeDouble('body');
  const keys = ['scenario', 'trial', 'population', 'percentile', 'tooltip', 'charts',
    'shown', 'percentile-table', 'selected-summary', 'conclusions', 'details', 'comparison',
    'comparison-table', 'comparison-charts', 'chart-data', 'run-kpis', 'run-statistics', 'phase-table'];
  for (const key of keys) { ids[key] = new NodeDouble(); doc.append(ids[key]); }
  ids.population.value = 'all'; ids.percentile.value = '95';
  const scenarios = Object.fromEntries(['ramp', 'stress', 'soak', 'soak10', 'soak20'].map(k => [k, k]));
  if (!runs) {
    runs = Object.keys(scenarios).flatMap(s => [model(`${s}-01`, s), model(`${s}-02`, s)]);
    runs.push(model('soak-short', 'soak', 0.02), model('soak-incomplete', 'soak', 1, 'running'));
  }
  ids['chart-data'].textContent = JSON.stringify({runs, scenarios});
  const exports = [];
  const win = {innerWidth: 1280, innerHeight: 800, scrollX: 0, scrollY: 0,
    scrollTo({left, top}) { this.scrollX = left; this.scrollY = top; }, setTimeout: fn => fn(), Blob,
    XMLSerializer: class {serializeToString(node) {return JSON.stringify(node, (key, v) => key === 'events' ? undefined : v);}},
    URL: {createObjectURL: blob => {exports.push(blob); return 'blob:fixture';}, revokeObjectURL: () => {}}};
  return {doc, win, ids, exports};
}

test('scenario, trial and all five percentiles update tables and retain histogram counts', () => {
  const {doc, win, ids} = page(); mount(doc, win);
  assert.match(ids.shown.textContent, /прогонов: 1/);
  for (const p of [50, 75, 90, 95, 99]) {
    ids.percentile.value = String(p); ids.percentile.fire('change');
    assert.match(ids['selected-summary'].textContent, new RegExp(`p${p}`));
    assert.equal(ids['percentile-table'].querySelectorAll('.selected-percentile').length, 3);
    assert.equal(ids.charts.querySelectorAll('figure').length, 9);
    const histogram = ids.charts.querySelectorAll('figure').find(n => n.dataset.kind === 'latency-histogram');
    const bar = histogram.querySelectorAll('rect').find(n => /190 запросов/.test(n.getAttribute('aria-label')));
    bar.fire('pointerenter');
    assert.match(ids.tooltip.textContent, /190 запросов/);
    bar.fire('pointerleave');
    assert.equal(ids.tooltip.hidden, true);
    for (const path of ids.charts.querySelectorAll('path')) assert.doesNotMatch(path.getAttribute('d'), /NaN|Infinity|undefined/);
  }
  ids.scenario.value = 'stress'; ids.scenario.fire('change');
  assert.match(ids['selected-summary'].textContent, /stress-02/);
  ids.trial.value = 'stress-01'; ids.trial.fire('change');
  assert.match(ids.shown.textContent, /прогонов: 1/);
  assert.doesNotMatch(ids['selected-summary'].textContent, /stress-02/);
});

test('empty invalid population, missing resources and partial runs remain explicit', () => {
  const run = model('soak-incomplete', 'soak', 1, 'running');
  run.resource_points = {};
  const {doc, win, ids} = page([run]); mount(doc, win);
  ids.population.value = 'invalid'; ids.population.fire('change');
  assert.match(ids.charts.textContent, /Нет измерений/);
  assert.doesNotMatch(ids.charts.textContent, /NaN|Infinity/);
  const resources = ids.charts.querySelectorAll('figure').filter(n => n.dataset.kind.startsWith('resource-'));
  assert.equal(resources.length, 4);
  for (const figure of resources) assert.match(figure.textContent, /Нет измерений/);
  assert.match(ids.shown.textContent, /прогонов: 1/);
  assert.match(ids.shown.textContent, /не подтверждают/);
});

test('zero RPS survives and empty latency windows break paths', () => {
  const {doc, win, ids} = page(); mount(doc, win);
  const figures = ids.charts.querySelectorAll('figure');
  const latency = figures.find(n => n.dataset.kind === 'latency-time');
  for (const path of latency.querySelectorAll('path')) assert.equal((path.getAttribute('d').match(/M/g) || []).length, 2);
  const rps = figures.find(n => n.dataset.kind === 'throughput');
  rps.querySelectorAll('circle')[1].fire('pointerenter');
  assert.match(ids.tooltip.textContent, /0:10–0:20: 0/);
});

test('comparison uses independent full steady runs and exposes valid latencies and useful RPS', () => {
  const {doc, win, ids} = page(); mount(doc, win);
  assert.equal(ids['comparison-table'].querySelectorAll('tbody')[0].children.length, 6);
  assert.doesNotMatch(ids['comparison-table'].textContent, /short|incomplete/);
  assert.equal(ids['comparison-charts'].querySelectorAll('figure').length, 0);
  ids.percentile.value = '75'; ids.percentile.fire('change');
  assert.match(ids['comparison-table'].textContent, /p75 валидных/);
  assert.match(ids['comparison-table'].textContent, /Ресурсы на постоянной фазе/);
});

test('focus reveals a tooltip, Escape dismisses it, and export includes SVG typography', () => {
  const {doc, win, ids, exports} = page(); mount(doc, win);
  assert.equal(ids.charts.querySelectorAll('title').length, 0);
  const circle = ids.charts.querySelector('circle'); circle.fire('focus');
  assert.equal(ids.tooltip.hidden, false);
  assert.ok(ids.tooltip.textContent.length > 0);
  doc.fire('keydown', {key: 'Escape'}); assert.equal(ids.tooltip.hidden, true);
  ids.charts.querySelector('.export').click();
  assert.equal(exports.length, 1);
  assert.equal(exports[0].type, 'image/svg+xml');
  assert.equal(doc.body.children[0].attributes.download, 'lab04-latency-time.svg');
});

test('embedded script works without Node globals or network requests', () => {
  const {doc, win, ids} = page();
  vm.runInNewContext(fs.readFileSync(`${__dirname}/report_charts.js`, 'utf8'), {document: doc, window: win});
  assert.equal(ids.charts.querySelectorAll('figure').length, 9);
});

test('generated report renders its real data for every selector', {skip: !process.env.LAB04_REPORT_PATH}, () => {
  const html = fs.readFileSync(process.env.LAB04_REPORT_PATH, 'utf8');
  const payload = JSON.parse(html.match(/<script id="chart-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
  const {doc, win, ids} = page(payload.runs);
  mount(doc, win);
  for (const scenario of ['ramp', 'stress', 'soak', 'soak10', 'soak20']) {
    ids.scenario.value = scenario; ids.scenario.fire('change');
    for (const population of ['all', 'valid', 'invalid']) {
      ids.population.value = population; ids.population.fire('change');
      assert.equal(ids.charts.querySelectorAll('figure').length, 9);
      for (const path of ids.charts.querySelectorAll('path')) assert.doesNotMatch(path.getAttribute('d'), /NaN|Infinity|undefined/);
    }
  }
  for (const p of [50, 75, 90, 95, 99]) {
    ids.percentile.value = String(p); ids.percentile.fire('change');
    assert.match(ids['selected-summary'].textContent, new RegExp(`p${p}`));
  }
  const selected = payload.runs.find(m => m.name === ids.trial.value);
  const resources = ids.charts.querySelectorAll('figure').filter(n => n.dataset.kind.startsWith('resource-'));
  for (const figure of resources) {
    assert.equal(figure.querySelectorAll('path').length, Object.keys(selected.resource_points).length);
    for (const name of ['Приложение', 'PostgreSQL', 'Redis', 'SeaweedFS', 'Генератор k6']) assert.ok(figure.textContent.includes(name));
  }
  assert.equal(ids['comparison-table'].querySelectorAll('tbody')[0].children.length, 9);
});


test('one latest repetition keeps histogram counts and shows available resource components', () => {
  const run = model('ramp-02', 'ramp');
  run.resource_points.postgres = [[0, 70, 100 * 1024 ** 2, 0, 0], [10, 75, 110 * 1024 ** 2, 10, 20]];
  const {doc, win, ids} = page([model('ramp-01', 'ramp'), run]); mount(doc, win);
  assert.equal(ids.scenario.value, 'ramp');
  assert.equal(ids.trial.value, 'ramp-02');
  assert.equal(ids.trial.children.some(n => ['all', 'full'].includes(n.attributes.value)), false);
  const figures = ids.charts.querySelectorAll('figure');
  const histogram = figures.find(n => n.dataset.kind === 'latency-histogram');
  assert.equal(histogram.querySelectorAll('rect').length, 3); // Background plus two bins, one run.
  assert.match(histogram.textContent, /логарифмическая/);
  const cpu = figures.find(n => n.dataset.kind === 'resource-cpu_percent');
  assert.equal(cpu.querySelectorAll('path').length, 2);
  assert.match(cpu.textContent, /Приложение/);
  assert.match(cpu.textContent, /PostgreSQL/);
  cpu.querySelectorAll('circle').at(-1).fire('focus');
  assert.match(ids.tooltip.textContent, /PostgreSQL/);
  assert.match(ids.tooltip.textContent, /75/);
  assert.ok(cpu.querySelector('svg').attributes.viewBox.includes('1000'));
  assert.equal(ids['percentile-table'].querySelector('tbody').children.length, 2);
});

test('overview and run links select the requested scenario and exact repetition', () => {
  const {doc, win, ids} = page();
  const links = ['stress-01', 'soak20-02'].map(name => {
    const link = doc.createElement('a'); link.setAttribute('data-run', name); doc.append(link); return link;
  });
  mount(doc, win);
  links[0].click();
  assert.equal(ids.scenario.value, 'stress');
  assert.equal(ids.trial.value, 'stress-01');
  assert.match(ids['selected-summary'].textContent, /stress-01/);
  links[1].click();
  assert.equal(ids.scenario.value, 'soak20');
  assert.equal(ids.trial.value, 'soak20-02');
  assert.match(ids['selected-summary'].textContent, /soak20-02/);
});

test('header changes keep the visible chart in place when earlier charts shrink and retain horizontal scroll', () => {
  const {doc, win, ids} = page();
  const create = doc.createElement;
  doc.createElement = tag => {
    const node = create(tag);
    if (tag === 'figure') {
      const offset = ids.population.value === 'invalid' ? 1200 : 2600;
      node.getBoundingClientRect = () => {
        const top = node.getAttribute('id') === 'chart-resource-cpu_percent' ? offset - win.scrollY : -1000;
        return {left: 0, top, bottom: top + 400, width: 1000, height: 400};
      };
    }
    return node;
  };
  mount(doc, win);
  win.scrollX = 37; win.scrollY = 2500;
  doc.getElementById('chart-resource-cpu_percent').querySelector('.chart-host').scrollLeft = 170;
  const replace = ids.charts.replaceChildren.bind(ids.charts);
  ids.charts.replaceChildren = (...nodes) => { replace(...nodes); win.scrollY = 100; };
  ids.population.value = 'invalid'; ids.population.fire('change');
  assert.equal(win.scrollX, 37);
  assert.equal(win.scrollY, 1100);
  assert.equal(doc.getElementById('chart-resource-cpu_percent').getBoundingClientRect().top, 100);
  assert.equal(doc.getElementById('chart-resource-cpu_percent').querySelector('.chart-host').scrollLeft, 170);
  ids.population.value = 'all'; ids.population.fire('change');
  assert.equal(win.scrollY, 2500);
  assert.equal(doc.getElementById('chart-resource-cpu_percent').getBoundingClientRect().top, 100);
});

test('header changes restore scroll without a visible anchor while run links keep normal navigation', () => {
  const {doc, win, ids} = page();
  const link = doc.createElement('a'); link.setAttribute('data-run', 'stress-01'); doc.append(link);
  mount(doc, win);
  const replace = ids.charts.replaceChildren.bind(ids.charts);
  ids.charts.replaceChildren = (...nodes) => { replace(...nodes); win.scrollY = 0; };
  for (const [key, value] of [['scenario', 'stress'], ['trial', 'stress-01'], ['population', 'valid'], ['percentile', '75']]) {
    win.scrollY = 2300;
    ids[key].value = value; ids[key].fire('change');
    assert.equal(win.scrollY, 2300, key);
  }
  link.click();
  assert.equal(win.scrollY, 0);
});

test('run metrics exclude warmup failures and keep whole-run metrics when the population changes', () => {
  const run = model('soak20-01', 'soak20');
  run.result.phases[0].unexpected_failures = 4;
  run.result.phases.unshift({...run.result.phases[0], name: 'warmup', start: 0, end: 10, unexpected_failures: 99, stable: null});
  run.result.duration_seconds = 30;
  run.result.latency_ms.invalid.count = 40;
  const {doc, win, ids} = page([run]); mount(doc, win);
  const values = () => ids['run-kpis'].querySelectorAll('strong').map(node => node.textContent);
  assert.deepEqual(values(), ['200', '100', '4', '0:30']);
  ids.population.value = 'invalid'; ids.population.fire('change');
  assert.deepEqual(values(), ['40', '100', '4', '0:30']);
  assert.match(ids['phase-table'].textContent, /Не оценён/);
  assert.match(ids['phase-table'].textContent, /Соблюдён/);
});
