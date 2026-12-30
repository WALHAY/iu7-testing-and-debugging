/* Embedded by report.py. Native SVG, no network requests or external libraries. */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const MS = 1_000_000;
  const BACKENDS = ['jpa', 'sql'];
  const COLORS = {jpa: '#2463a5', sql: '#bf521c'};
  const format = (value) => value.toLocaleString('ru-RU', {maximumFractionDigits: 3});
  const tickFormat = (value) => value.toLocaleString('ru-RU', {maximumSignificantDigits: 3});

  function mergeHistograms(trials) {
    const counts = new Map();
    for (const trial of trials) {
      for (const [value, count] of trial.histogram) {
        counts.set(value, (counts.get(value) || 0) + count);
      }
    }
    return Array.from(counts).sort((a, b) => a[0] - b[0]);
  }

  function percentile(histogram, percent) {
    const total = histogram.reduce((sum, pair) => sum + pair[1], 0);
    if (total <= 0 || !(percent > 0 && percent <= 100)) {
      throw new Error('Перцентилю нужна непустая выборка и уровень от 0 до 100.');
    }
    // Weighted nearest rank, identical to results.py; never average trial percentiles.
    const rank = Math.max(1, Math.ceil(total * percent / 100));
    let cumulative = 0;
    for (const [value, count] of [...histogram].sort((a, b) => a[0] - b[0])) {
      cumulative += count;
      if (cumulative >= rank) return value;
    }
  }

  function niceMaximum(value) {
    if (!(value > 0)) return 1;
    const power = 10 ** Math.floor(Math.log10(value / 4));
    const fraction = value / 4 / power;
    const step = [1, 2, 5, 10].find((n) => n >= fraction) * power;
    return Math.ceil(value / step) * step;
  }

  function histogramBins(histogram, maximum, count = 40) {
    const total = histogram.reduce((sum, pair) => sum + pair[1], 0);
    if (!(maximum > 0) || total <= 0) throw new Error('Нет данных для гистограммы.');
    const bins = Array.from({length: count}, (_, i) => ({
      lower: maximum * i / count, upper: maximum * (i + 1) / count, count: 0,
    }));
    for (const [value, frequency] of histogram) {
      const index = Math.min(count - 1, Math.floor(value / maximum * count));
      bins[index].count += frequency; // The last interval includes its right boundary.
    }
    return bins.map((bin) => ({...bin, percent: bin.count / total * 100}));
  }

  function preparePanel(groups, levels) {
    const quantiles = (histogram) => Object.fromEntries(levels.map((p) => [p, percentile(histogram, p)]));
    const series = BACKENDS.map((backend) => {
      const histogram = mergeHistograms(groups[backend]);
      const total = histogram.reduce((sum, pair) => sum + pair[1], 0);
      let cumulative = 0;
      return {
        backend, histogram, total, percentiles: quantiles(histogram),
        ecdf: histogram.map(([value, count]) => [value, (cumulative += count) / total * 100]),
      };
    });
    const maximum = Math.max(...series.map((s) => s.histogram.at(-1)[0]));
    const extent = niceMaximum(maximum / MS) * MS;
    for (const s of series) s.bins = histogramBins(s.histogram, extent);
    return {series, extent};
  }

  function mount(doc, win) {
    const data = JSON.parse(doc.getElementById('chart-data').textContent);
    const scenario = doc.getElementById('scenario');
    const size = doc.getElementById('size');
    const selector = doc.getElementById('percentile');
    const button = doc.getElementById('show-all');
    const panels = Array.from(doc.querySelectorAll('.result-panel'));
    const models = new Map();

    function element(tag, attributes = {}, text = null, svg = false) {
      const node = svg ? doc.createElementNS(NS, tag) : doc.createElement(tag);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      if (text !== null) node.textContent = text;
      return node;
    }

    function add(parent, tag, attributes = {}, text = null) {
      const node = element(tag, attributes, text, true);
      parent.append(node);
      return node;
    }

    function tooltip(node, text, focusable = false) {
      add(node, 'title', {}, text);
      if (focusable) {
        node.setAttribute('tabindex', '0');
        node.setAttribute('role', 'img');
        node.setAttribute('aria-label', text);
      }
    }

    function line(svg, x1, y1, x2, y2, attributes = {}) {
      return add(svg, 'line', {x1, y1, x2, y2, stroke: '#dfe6ec', ...attributes});
    }

    function marker(chart, backend, x, y, title) {
      const attributes = {fill: COLORS[backend], stroke: 'white', 'stroke-width': 1.5};
      const node = backend === 'jpa'
        ? add(chart.svg, 'circle', {cx: x, cy: y, r: 5, ...attributes})
        : add(chart.svg, 'rect', {x: x - 5, y: y - 5, width: 10, height: 10, ...attributes});
      tooltip(node, title, true);
    }

    function path(chart, backend, points) {
      return add(chart.svg, 'path', {
        d: points.map(([x, y], i) => `${i ? 'L' : 'M'}${chart.x(x)},${chart.y(y)}`).join(' '),
        fill: 'none', stroke: COLORS[backend], 'stroke-width': 2,
        'stroke-dasharray': backend === 'sql' ? '6 4' : 'none',
      });
    }

    function chart(grid, kind, title, description, xMax, yMax, xLabel, yLabel, options = {}) {
      const card = element('figure', {class: 'chart-card', 'data-kind': kind});
      const caption = element('figcaption');
      caption.append(element('h3', {}, title), element('p', {}, description));
      const host = element('div', {class: 'chart-host'});
      card.append(caption, host);
      grid.append(card);
      const width = Math.max(300, host.clientWidth || 540);
      const height = 310;
      const box = {left: 64, right: width - 22, top: 30, bottom: height - 56};
      const svg = element('svg', {viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': title}, null, true);
      host.append(svg);
      add(svg, 'title', {}, title);
      add(svg, 'desc', {}, description);
      const x = (value) => box.left + value / xMax * (box.right - box.left);
      const y = (value) => box.bottom - value / yMax * (box.bottom - box.top);
      for (let i = 0; i <= 4; i++) {
        const value = yMax * i / 4;
        line(svg, box.left, y(value), box.right, y(value));
        add(svg, 'text', {x: box.left - 9, y: y(value) + 4, 'text-anchor': 'end'},
          tickFormat(value) + (options.percent ? '%' : ''));
        if (!options.categories) {
          const position = xMax * i / 4;
          add(svg, 'text', {x: x(position), y: box.bottom + 23, 'text-anchor': 'middle'}, tickFormat(position));
        }
      }
      line(svg, box.left, box.bottom, box.right, box.bottom, {stroke: '#8291a2'});
      add(svg, 'text', {x: box.left, y: 15, class: 'axis-label'}, yLabel);
      add(svg, 'text', {x: (box.left + box.right) / 2, y: height - 9, 'text-anchor': 'middle', class: 'axis-label'}, xLabel);
      return {svg, x, y, box};
    }

    function comparison(grid, model, percent) {
      const maximum = Math.max(...model.series.map((s) => s.percentiles[percent] / MS));
      const c = chart(grid, 'comparison', `p${percent}: сравнение JPA и SQL`,
        `${percent}% выборок не превышают эту задержку. Ниже — быстрее.`,
        2, niceMaximum(maximum * 1.15), '', 'Задержка, мс', {categories: true});
      for (const [i, s] of model.series.entries()) {
        const value = s.percentiles[percent] / MS;
        const center = c.x(i + 0.5);
        const width = Math.min(80, (c.box.right - c.box.left) / 4);
        const bar = add(c.svg, 'rect', {
          x: center - width / 2, y: c.y(value), width, height: c.y(0) - c.y(value),
          fill: COLORS[s.backend], 'data-backend': s.backend, 'data-value-ns': s.percentiles[percent],
        });
        tooltip(bar, `${s.backend.toUpperCase()} · p${percent} = ${format(value)} мс`, true);
        add(c.svg, 'text', {x: center, y: c.y(value) - 9, 'text-anchor': 'middle', class: 'value-label'}, format(value));
        add(c.svg, 'text', {x: center, y: c.box.bottom + 23, 'text-anchor': 'middle'}, s.backend.toUpperCase());
      }
    }

    function distribution(grid, model, percent) {
      const c = chart(grid, 'distribution', 'Какая доля операций успела завершиться',
        `Накопленное распределение. Пунктирный уровень — ${percent}%, метки — p${percent} каждой реализации.`,
        model.extent / MS, 100, 'Задержка, мс', 'Доля измеренных операций', {percent: true});
      line(c.svg, c.box.left, c.y(percent), c.box.right, c.y(percent), {stroke: '#68788c', 'stroke-dasharray': '3 4'});
      for (const s of model.series) {
        const points = [[0, 0]];
        let previous = 0;
        for (const [ns, cumulative] of s.ecdf) {
          points.push([ns / MS, previous], [ns / MS, cumulative]);
          previous = cumulative;
        }
        points.push([model.extent / MS, 100]);
        path(c, s.backend, points);
        const ns = s.percentiles[percent];
        const cumulative = s.ecdf.find(([value]) => value === ns)[1];
        line(c.svg, c.x(ns / MS), c.y(0), c.x(ns / MS), c.y(cumulative),
          {stroke: COLORS[s.backend], 'stroke-dasharray': '3 4', opacity: 0.65});
        marker(c, s.backend, c.x(ns / MS), c.y(cumulative),
          `${s.backend.toUpperCase()} · p${percent} = ${format(ns / MS)} мс · завершились ${format(cumulative)}% выборок`);
      }
    }

    function histogram(grid, model) {
      const maxPercent = Math.max(...model.series.flatMap((s) => s.bins.map((bin) => bin.percent)));
      const c = chart(grid, 'histogram', 'Как часто встречалась каждая задержка',
        'Все выборки в 40 общих интервалах, включая редкие долгие операции. Не зависит от выбранного перцентиля.',
        model.extent / MS, niceMaximum(maxPercent), 'Задержка, мс', 'Доля выборок в интервале', {percent: true});
      for (const s of model.series) {
        const points = [[0, 0]];
        for (const bin of s.bins) points.push([bin.lower / MS, bin.percent], [bin.upper / MS, bin.percent]);
        points.push([model.extent / MS, 0]);
        path(c, s.backend, points);
      }
      // One hover target per interval shows both implementations, even if their lines overlap.
      for (let i = 0; i < model.series[0].bins.length; i++) {
        const bin = model.series[0].bins[i];
        const target = add(c.svg, 'rect', {
          x: c.x(bin.lower / MS), y: c.box.top, width: c.x(bin.upper / MS) - c.x(bin.lower / MS),
          height: c.box.bottom - c.box.top, fill: 'transparent',
        });
        tooltip(target, `${format(bin.lower / MS)}–${format(bin.upper / MS)} мс; ` +
          model.series.map((s) => `${s.backend.toUpperCase()}: ${format(s.bins[i].percent)}% (${s.bins[i].count} выборок)`).join('; '));
      }
    }

    function renderPanel(panel, percent) {
      const identity = panel.dataset.chart;
      if (!models.has(identity)) models.set(identity, preparePanel(data.panels[identity], data.percentiles));
      const model = models.get(identity);
      const grid = panel.querySelector('.chart-grid');
      grid.replaceChildren();
      comparison(grid, model, percent);
      distribution(grid, model, percent);
      histogram(grid, model);
      panel.querySelector('.selected-summary').textContent = `Выбран p${percent}: ${percent}% выборок уложились в ` +
        model.series.map((s) => `${format(s.percentiles[percent] / MS)} мс для ${s.backend.toUpperCase()}`).join(' и ') + '.';
      for (const cell of panel.querySelectorAll('[data-percentile]')) {
        cell.classList.toggle('selected-percentile', Number(cell.dataset.percentile) === percent);
      }
      panel.dataset.renderedPercentile = String(percent);
    }

    function update() {
      const percent = Number(selector.value);
      const all = button.getAttribute('aria-pressed') === 'true';
      let visible = 0;
      for (const panel of panels) {
        panel.hidden = !(all || (panel.dataset.scenario === scenario.value && panel.dataset.size === size.value));
        if (!panel.hidden) { renderPanel(panel, percent); visible++; }
      }
      button.textContent = all ? 'Показать выбранное сравнение' : 'Показать все сравнения';
      doc.getElementById('shown').textContent = `Показано сравнений: ${visible} из ${panels.length}. Выбран p${percent} (${percent}% операций).`;
    }

    for (const input of [scenario, size]) input.addEventListener('change', () => {
      button.setAttribute('aria-pressed', 'false'); update();
    });
    selector.addEventListener('change', update);
    button.addEventListener('click', () => {
      button.setAttribute('aria-pressed', button.getAttribute('aria-pressed') === 'true' ? 'false' : 'true');
      update();
    });
    let resizeTimer;
    win.addEventListener('resize', () => {
      win.clearTimeout(resizeTimer);
      resizeTimer = win.setTimeout(update, 120);
    });
    // Hidden panels are rendered lazily; printing must include all of them.
    win.addEventListener('beforeprint', () => panels.forEach((panel) => renderPanel(panel, Number(selector.value))));
    win.addEventListener('afterprint', update);
    update();
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {mergeHistograms, percentile, histogramBins, preparePanel, mount};
  } else {
    mount(document, window);
  }
})();
