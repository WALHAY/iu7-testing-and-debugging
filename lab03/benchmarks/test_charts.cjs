/* Data and selector tests without a browser; the DOM double does not verify layout. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {mergeHistograms, percentile, histogramBins, preparePanel, mount} = require('./report_charts.js');
const levels = [50, 75, 90, 95, 99];

function groups() {
  return {
    jpa: [
      {trial: 1, minutes: 0, histogram: [[100_000, 94], [1_000_000, 5], [90_000_000, 1]]},
      {trial: 2, minutes: 4, histogram: [[200_000, 2], [2_000_000, 1]]},
    ],
    sql: [{trial: 1, minutes: 1, histogram: [[50_000, 1], [500_000, 2]]}],
  };
}

test('weighted nearest rank includes p75, small samples and the long tail', () => {
  assert.deepEqual(levels.map((p) => percentile([[100, 94], [1000, 5], [10000, 1]], p)),
    [100, 100, 100, 1000, 1000]);
  assert.equal(percentile([[30, 1], [10, 1], [20, 1]], 75), 30);
  assert.equal(percentile([[100, 94], [1000, 5], [10000, 1]], 100), 10000);
  assert.throws(() => percentile([], 50));
});

test('pooled results use sample frequencies from every trial', () => {
  const model = preparePanel(groups(), levels);
  const jpa = model.series[0];
  assert.deepEqual(mergeHistograms([{histogram: [[20, 2], [10, 1]]}, {histogram: [[10, 3]]}]), [[10, 4], [20, 2]]);
  assert.deepEqual(levels.map((p) => jpa.percentiles[p]), [100_000, 100_000, 100_000, 1_000_000, 2_000_000]);
  assert.deepEqual(jpa.ecdf.at(-1), [90_000_000, 100]);
  assert.equal(jpa.total, 103);
  assert.ok(model.extent >= 90_000_000);
});

test('shared histogram bins conserve frequencies including zero and the upper boundary', () => {
  const bins = histogramBins([[0, 2], [25, 3], [100, 1]], 100, 4);
  assert.deepEqual(bins.map((b) => b.count), [2, 3, 0, 1]);
  assert.ok(Math.abs(bins.reduce((n, b) => n + b.percent, 0) - 100) < 1e-10);
  const model = preparePanel(groups(), levels);
  assert.deepEqual(model.series[0].bins.map((b) => b.upper), model.series[1].bins.map((b) => b.upper));
  for (const s of model.series) assert.equal(s.bins.reduce((n, b) => n + b.count, 0), s.total);
});

test('one observation and a zero latency still produce a finite chart domain', () => {
  const sample = [{trial: 1, minutes: 0, histogram: [[0, 1]]}];
  const model = preparePanel({jpa: sample, sql: sample}, levels);
  assert.ok(model.extent > 0);
  assert.equal(model.series[0].percentiles[99], 0);
  assert.equal(model.series[0].bins[0].percent, 100);
});

class NodeDouble {
  constructor(tag = 'div') {
    this.tag = tag;
    this.attributes = {};
    this.dataset = {};
    this.children = [];
    this.events = {};
    this.clientWidth = 480;
    this.classList = {toggle: (name, enabled) => {
      const names = new Set((this.attributes.class || '').split(' ').filter(Boolean));
      if (enabled) names.add(name); else names.delete(name);
      this.attributes.class = [...names].join(' ');
    }};
  }
  setAttribute(key, value) {
    this.attributes[key] = String(value);
    if (key.startsWith('data-')) this.dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
  }
  getAttribute(key) { return this.attributes[key]; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return (this.text || '') + this.children.map((c) => c.textContent).join(''); }
  addEventListener(name, callback) { (this.events[name] ||= []).push(callback); }
  fire(name) { for (const callback of this.events[name] || []) callback(); }
  querySelectorAll(selector) {
    const matches = (n) => selector.startsWith('.') ? (n.attributes.class || '').split(' ').includes(selector.slice(1))
      : selector.startsWith('[') ? Object.hasOwn(n.attributes, selector.slice(1, -1)) : n.tag === selector;
    return this.children.flatMap((n) => [...(matches(n) ? [n] : []), ...n.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}

function page() {
  const doc = new NodeDouble('document');
  doc.createElement = (tag) => new NodeDouble(tag);
  doc.createElementNS = (_, tag) => new NodeDouble(tag);
  const ids = {};
  doc.getElementById = (id) => ids[id];
  const make = (tag, attributes = {}) => {
    const node = new NodeDouble(tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    return node;
  };
  for (const id of ['scenario', 'size', 'percentile', 'show-all', 'shown', 'chart-data']) {
    ids[id] = make('div', {id}); doc.append(ids[id]);
  }
  ids.scenario.value = 'search'; ids.size.value = '1000'; ids.percentile.value = '95';
  ids['show-all'].setAttribute('aria-pressed', 'false');
  const payload = {percentiles: levels, panels: {}};
  for (const scenario of ['search', 'detail']) for (const size of ['1000', '10000']) {
    const key = `${scenario}-${size}`;
    payload.panels[key] = groups();
    const panel = make('section', {class: 'result-panel', 'data-scenario': scenario, 'data-size': size, 'data-chart': key});
    panel.append(make('p', {class: 'selected-summary'}), make('div', {class: 'chart-grid'}));
    for (const p of levels) for (let i = 0; i < 3; i++) panel.append(make('td', {'data-percentile': p}));
    doc.append(panel);
  }
  ids['chart-data'].textContent = JSON.stringify(payload);
  const win = new NodeDouble('window');
  win.setTimeout = (fn) => fn(); win.clearTimeout = () => {};
  return {doc, win, ids, panels: doc.querySelectorAll('.result-panel')};
}

test('all five selections change the bar values and distribution; tables and histogram are retained', () => {
  const {doc, win, ids, panels} = page();
  mount(doc, win);
  const panel = panels[0];
  assert.deepEqual(panels.map((p) => p.hidden), [false, true, true, true]);
  const expected = [100_000, 100_000, 100_000, 1_000_000, 2_000_000];
  const binPath = () => panel.querySelectorAll('figure')[2].querySelector('path').getAttribute('d');
  const originalHistogram = binPath();
  for (const [i, p] of levels.entries()) {
    ids.percentile.value = String(p); ids.percentile.fire('change');
    assert.equal(panel.dataset.renderedPercentile, String(p));
    const bars = panel.querySelectorAll('[data-value-ns]');
    assert.equal(Number(bars[0].getAttribute('data-value-ns')), expected[i]);
    const figures = panel.querySelectorAll('figure');
    assert.deepEqual(figures.map((figure) => figure.dataset.kind), ['comparison', 'distribution', 'histogram']);
    assert.match(figures[1].textContent, new RegExp(`p${p}`));
    assert.equal(panel.querySelectorAll('[data-percentile]').length, 15);
    assert.equal(panel.querySelectorAll('.selected-percentile').length, 3);
    assert.equal(binPath(), originalHistogram);
    for (const path of panel.querySelectorAll('path')) assert.doesNotMatch(path.getAttribute('d'), /NaN|Infinity|undefined/);
  }
});

test('scenario, size, show all, resizing and printing preserve the selected percentile', () => {
  const {doc, win, ids, panels} = page();
  mount(doc, win);
  ids.percentile.value = '75'; ids.percentile.fire('change');
  ids.size.value = '10000'; ids.size.fire('change');
  assert.deepEqual(panels.map((p) => p.hidden), [true, false, true, true]);
  ids.scenario.value = 'detail'; ids.scenario.fire('change');
  assert.deepEqual(panels.map((p) => p.hidden), [true, true, true, false]);
  ids['show-all'].fire('click');
  assert.ok(panels.every((p) => !p.hidden && p.dataset.renderedPercentile === '75'));
  ids.percentile.value = '99'; ids.percentile.fire('change');
  assert.ok(panels.every((p) => p.dataset.renderedPercentile === '99'));
  ids['show-all'].fire('click');
  win.fire('resize'); win.fire('beforeprint'); win.fire('afterprint');
  assert.ok(panels.every((p) => p.dataset.renderedPercentile === '99'));
  assert.deepEqual(panels.map((p) => p.hidden), [true, true, true, false]);
});

test('standalone script mounts without Node globals or external resources', () => {
  const {doc, win, panels} = page();
  vm.runInNewContext(fs.readFileSync(`${__dirname}/report_charts.js`, 'utf8'), {document: doc, window: win});
  assert.equal(panels[0].querySelectorAll('svg').length, 3);
  assert.equal(panels[0].dataset.renderedPercentile, '95');
});
