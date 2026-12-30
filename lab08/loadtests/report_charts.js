/* Embedded offline; saved measurements, native SVG and report navigation. */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const COLORS = ['#2563eb', '#d97706', '#0d9488', '#9333ea', '#be185d'];
  const COMPONENT_NAMES = {app: 'Приложение', postgres: 'PostgreSQL', redis: 'Redis', seaweedfs: 'SeaweedFS', k6: 'Генератор k6'};
  const RESOURCE_KEYS = ['cpu_percent', 'ram_bytes', 'disk_read_bytes_per_second', 'disk_write_bytes_per_second'];
  const RESOURCE_NAMES = ['CPU', 'RAM', 'Чтение диска', 'Запись диска'];
  const RESOURCE_UNITS = ['% одного ядра', 'MiB', 'KiB/s', 'KiB/s'];
  const RESOURCE_DIVISORS = [1, 1024 ** 2, 1024, 1024];
  const format = value => value == null ? '—' : typeof value === 'number'
    ? value.toLocaleString('ru-RU', {maximumFractionDigits: 3}) : String(value);
  const tick = value => value.toLocaleString('ru-RU', {maximumSignificantDigits: 3});
  const full = model => model.result.run.status === 'completed' && model.result.run.plan.scale === 1;
  const dash = index => ['none', '7 4', '2 4'][index % 3];
  const phaseName = phase => phase.name.startsWith('hold-') ? `${phase.vus} VU` :
    ({warmup: 'Прогрев', baseline: 'Норма', overload: 'Перегруз', recovery: 'Восстановление',
      steady: 'Постоянная нагрузка'}[phase.name] || 'Переход');
  const timeLabel = seconds => `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, '0')}`;

  function mount(doc, win) {
    const data = JSON.parse(doc.getElementById('chart-data').textContent);
    const controls = Object.fromEntries(['scenario', 'trial', 'population', 'percentile']
      .map(key => [key, doc.getElementById(key)]));
    const tooltip = doc.getElementById('tooltip');
    const header = doc.querySelector('.report-header');
    if (header && win.ResizeObserver) {
      const updateHeaderHeight = () => doc.documentElement.style.setProperty('--header-height', `${header.offsetHeight}px`);
      updateHeaderHeight();
      new win.ResizeObserver(updateHeaderHeight).observe(header);
    }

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
    function showTip(node, text, event) {
      tooltip.textContent = text;
      tooltip.hidden = false;
      const box = node.getBoundingClientRect();
      const x = event.clientX ?? box.left + box.width / 2;
      const y = event.clientY ?? box.top;
      tooltip.style.left = `${Math.max(8, Math.min(x + 12, win.innerWidth - tooltip.offsetWidth - 12))}px`;
      tooltip.style.top = `${Math.max(8, Math.min(y + 12, win.innerHeight - tooltip.offsetHeight - 12))}px`;
    }
    function tip(node, text) {
      // The page uses a custom tooltip; native SVG titles would show a second one.
      node.setAttribute('tabindex', '0');
      node.setAttribute('role', 'img');
      node.setAttribute('aria-label', text);
      for (const event of ['pointerenter', 'focus']) node.addEventListener(event, e => showTip(node, text, e));
      for (const event of ['pointerleave', 'blur']) node.addEventListener(event, () => { tooltip.hidden = true; });
    }
    function line(svg, x1, y1, x2, y2, attributes = {}) {
      return add(svg, 'line', {x1, y1, x2, y2, stroke: '#dfe6ec', ...attributes});
    }
    function card(grid, kind, title, description) {
      const figure = element('figure', {id: `chart-${kind}`, class: 'chart-card', 'data-kind': kind});
      const caption = element('figcaption');
      caption.append(element('h3', {}, title), element('p', {}, description));
      const host = element('div', {class: 'chart-host'});
      figure.append(caption, host);
      grid.append(figure);
      return {figure, host};
    }
    function exportButton(figure, svg, name) {
      const button = element('button', {type: 'button', class: 'export'}, 'Сохранить SVG');
      button.addEventListener('click', () => {
        const copy = svg.cloneNode(true);
        copy.setAttribute('xmlns', NS);
        // Standalone SVG has no custom tooltip, so restore native descriptions on export.
        for (const node of [copy, ...copy.querySelectorAll('[aria-label]')]) {
          node.prepend(element('title', {}, node.getAttribute('aria-label'), true));
        }
        // Export includes typography and legend, independent of the page stylesheet.
        const style = element('style', {}, 'text{font:14px system-ui,sans-serif;fill:#52647c}.axis-label{font-size:13px}', true);
        copy.prepend(style);
        const blob = new win.Blob([new win.XMLSerializer().serializeToString(copy)], {type: 'image/svg+xml'});
        const url = win.URL.createObjectURL(blob);
        const anchor = element('a', {href: url, download: `lab04-${name}.svg`});
        doc.body.append(anchor); anchor.click(); anchor.remove();
        win.setTimeout(() => win.URL.revokeObjectURL(url), 1000);
      });
      figure.append(button);
    }
    function plot(grid, kind, title, description, series, xLabel, yLabel, options = {}) {
      const {figure, host} = card(grid, kind, title, description);
      const points = series.flatMap(s => s.points).filter(p => Number.isFinite(p[0]) && Number.isFinite(p[1]));
      if (!points.length) {
        host.append(element('p', {class: 'note'}, 'Нет измерений для выбранного прогона или группы операций.'));
        return;
      }
      const width = Math.max(options.minWidth || 640, host.clientWidth || 1000);
      const legendColumns = width < 460 ? 1 : 2;
      const height = 420 + Math.ceil(series.length / legendColumns) * 22;
      const box = {left: 76, right: width - 30, top: 64, bottom: 330};
      const maxX = options.xMax || Math.max(1, ...points.map(p => p[0]));
      const minX = Math.min(0, ...points.map(p => p[0]));
      const peak = Math.max(1, ...points.map(p => p[1]), options.threshold || 0);
      const magnitude = 10 ** Math.floor(Math.log10(peak / 4));
      const step = [1, 2, 2.5, 5, 10].map(v => v * magnitude).find(v => v >= peak / 4);
      const maxY = options.logY ? 10 ** Math.ceil(Math.log10(peak + 1)) : Math.ceil(peak * 1.04 / step) * step;
      const minY = Math.min(0, ...points.map(p => p[1]));
      const x = value => box.left + (value - minX) / (maxX - minX) * (box.right - box.left);
      const y = value => box.bottom - (options.logY ? Math.log10(1 + value) / Math.log10(1 + maxY)
        : (value - minY) / (maxY - minY)) * (box.bottom - box.top);
      const svg = element('svg', {viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': title}, null, true);
      host.append(svg);
      add(svg, 'rect', {width: '100%', height: '100%', fill: 'white'});
      add(svg, 'desc', {}, description);
      const ticks = options.logY ? [0, ...Array.from({length: Math.round(Math.log10(maxY)) + 1}, (_, i) => 10 ** i)]
        : Array.from({length: Math.round(maxY / step) + 1}, (_, i) => i * step);
      for (const value of ticks) {
        line(svg, box.left, y(value), box.right, y(value));
        add(svg, 'text', {x: box.left - 8, y: y(value) + 4, 'text-anchor': 'end'}, tick(value));
      }
      for (let i = 0; i <= 5; i++) {
        const position = minX + (maxX - minX) * i / 5;
        add(svg, 'text', {x: x(position), y: box.bottom + 25, 'text-anchor': 'middle'},
          options.time ? timeLabel(position) : tick(position));
      }
      add(svg, 'text', {x: box.left, y: 19, class: 'axis-label'}, yLabel);
      add(svg, 'text', {x: (box.left + box.right) / 2, y: 387, 'text-anchor': 'middle', class: 'axis-label'}, xLabel);
      for (const boundary of options.boundaries || []) {
        const start = Math.max(minX, boundary.start), end = Math.min(maxX, boundary.end);
        if (end <= start) continue;
        const shade = boundary.name === 'overload' ? '#fce7df' : phaseName(boundary) === 'Переход' ? '#e9edf1' : '#e9f1f8';
        const strip = add(svg, 'rect', {x: x(start), y: 30, width: Math.max(0, x(end) - x(start) - 1), height: 24, fill: shade});
        const label = phaseName(boundary);
        const description = boundary.name.startsWith('hold-') ? label : `${label} · ${boundary.vus} VU`;
        tip(strip, `${description}: ${timeLabel(start)}–${timeLabel(end)}`);
        line(svg, x(boundary.start), box.top, x(boundary.start), box.bottom,
          {stroke: '#dfe6ec', 'stroke-dasharray': '3 5'});
        if (x(end) - x(start) > label.length * 8 + 10) {
          add(svg, 'text', {x: (x(start) + x(end)) / 2, y: 47, 'text-anchor': 'middle'}, label);
        }
      }
      if (options.threshold != null) {
        line(svg, box.left, y(options.threshold), box.right, y(options.threshold),
          {stroke: '#913d2b', 'stroke-dasharray': '5 5'});
        add(svg, 'text', {x: box.right - 4, y: y(options.threshold) - 6, 'text-anchor': 'end'},
          options.thresholdLabel || `SLA ${format(options.threshold)} мс`);
      }
      series.forEach((s, index) => {
        const color = s.color || COLORS[index % COLORS.length];
        const pattern = s.dash || 'none';
        const labelX = box.left + (index % legendColumns) * ((width - box.left) / legendColumns);
        const labelY = 414 + Math.floor(index / legendColumns) * 22;
        line(svg, labelX, labelY - 4, labelX + 18, labelY - 4,
          {stroke: color, 'stroke-width': 2, 'stroke-dasharray': pattern});
        add(svg, 'text', {x: labelX + 23, y: labelY}, s.name);
        if (options.bars) {
          for (const [px, value, message, upper] of s.points) {
            if (!Number.isFinite(value)) continue;
            const barWidth = options.categories ? 25 : Math.max(1, x(upper) - x(px));
            const node = add(svg, 'rect', {x: x(px) - (options.categories ? barWidth / 2 : 0),
              y: y(value), width: barWidth, height: y(0) - y(value), fill: color,
              opacity: series.length > 1 ? 0.55 : 0.9});
            tip(node, message || `${s.name}: ${format(value)} ${yLabel}`);
            if (options.categories) add(svg, 'text', {x: x(px), y: box.bottom + 23, 'text-anchor': 'middle'}, s.category || s.name);
          }
        } else {
          let connected = false;
          const d = [];
          for (const [px, value] of s.points) {
            if (!Number.isFinite(value)) { connected = false; continue; }
            d.push(`${connected ? 'L' : 'M'}${x(px)},${y(value)}`); connected = true;
          }
          add(svg, 'path', {d: d.join(' '), fill: 'none', stroke: color, 'stroke-width': 2,
            'stroke-dasharray': pattern});
          // Smaller hit targets expose exact values without hiding neighbouring points.
          for (const [px, value, message] of s.points) {
            if (!Number.isFinite(value)) continue;
            const node = add(svg, 'circle', {cx: x(px), cy: y(value), r: 5, fill: color,
              'fill-opacity': s.points.length > 50 ? 0 : 0.8});
            tip(node, message || `${s.name}\n${format(px)} ${xLabel}: ${format(value)} ${yLabel}`);
          }
        }
      });
      exportButton(figure, svg, kind);
    }
    function table(host, caption, headers, rows, percent = null) {
      const node = element('table');
      node.append(element('caption', {}, caption));
      const head = element('thead'), tr = element('tr');
      headers.forEach(header => tr.append(element('th', {scope: 'col',
        ...(header === `p${percent}` ? {class: 'selected-percentile'} : {})}, header)));
      head.append(tr); node.append(head);
      const body = element('tbody');
      rows.forEach(row => {
        const tr = element('tr');
        row.forEach((value, index) => {
          const tag = index === 0 ? 'th' : 'td';
          const attrs = index === 0 ? {scope: 'row'} : {};
          if (headers[index] === `p${percent}`) attrs.class = 'selected-percentile';
          tr.append(element(tag, attrs, format(value)));
        });
        body.append(tr);
      });
      node.append(body); host.append(node);
    }
    function seriesFor(models, getter) {
      return models.map((m, i) => ({name: m.name, points: getter(m), color: COLORS[i % COLORS.length], dash: dash(i)}));
    }
    function resourcesSeries(models, metric) {
      const rows = [];
      for (const [i, m] of models.entries()) {
        for (const [key, samples] of Object.entries(m.resource_points)) {
          rows.push({name: `${m.name} · ${COMPONENT_NAMES[key] || key}`,
            color: COLORS[Object.keys(COMPONENT_NAMES).indexOf(key)] || COLORS[rows.length % COLORS.length], dash: dash(i),
            points: samples.map(row => [row[0], row[metric + 1] == null ? null : row[metric + 1] / RESOURCE_DIVISORS[metric]])});
        }
      }
      return rows;
    }
    function drawMain(models, p, population) {
      const grid = doc.getElementById('charts'); grid.replaceChildren();
      if (!models.length) return;
      const m = models[0], boundaries = m.result.phases;
      const statKey = {all: 'latency_ms', valid: 'valid_latency_ms', invalid: 'invalid_latency_ms'}[population];
      const timeOptions = {boundaries, time: true, xMax: boundaries.at(-1)?.end};
      const timeSeries = (getter, name) => [{name, points: m.result.timeline.map(b => [b.start, getter(b),
        `${timeLabel(b.start)}–${timeLabel(b.end)}: ${format(getter(b))}`])}];
      const percentile = m.result.latency_ms[population][`p${p}`];
      plot(grid, 'latency-time', `1. Задержка во времени · p${p}`,
        `П. 6.a. X — время от старта; Y — задержка в мс. Одна точка = p${p} запросов за ${m.result.run.plan.bucket_seconds || 10} с. ` +
        `Чем выше линия, тем медленнее ответы. ${p === 95 ? 'Пунктир — порог SLA; выше него задержка не удовлетворяет критерию.' : 'Для проверки SLA выберите p95.'} Пустые окна показаны разрывами.`,
        timeSeries(b => b[statKey]?.[`p${p}`] ?? null, `p${p}`), 'Время от старта, мин:с', 'Задержка, мс',
        {...timeOptions, threshold: p === 95 ? m.result.run.plan.sla_ms : null});
      plot(grid, 'latency-percentiles', '2. Распределение по перцентилям запросов',
        `П. 6.b. X — доля запросов, Y — задержка, в которую они уложились. ` +
        (percentile == null ? 'Для выбранной группы нет запросов. ' : `Например, ${p}% запросов заняли не более ${format(percentile)} мс. `) +
        'Резкий подъём справа означает медленные запросы в хвосте. Прогрев и завершение исключены.',
        [{name: 'Все перцентили выбранных операций', points: m.distributions[population].curve}],
        'Доля запросов, %', 'Задержка, мс', {xMax: 100});
      plot(grid, 'latency-histogram', '3. Гистограмма задержек',
        'П. 6.c. X — диапазон задержки; высота столбца — число запросов в нём. Шкала Y логарифмическая, log₁₀(1 + N): ' +
        'метки 0, 1, 10, 100, 1000; так видны и редкие медленные ответы. Сравнивайте числа на оси, а не отношения высот. Все выбросы сохранены.',
        [{name: 'Число запросов в каждом интервале', points: m.distributions[population].histogram.map(([low, high, count]) =>
          [low, count, `${format(low)}–${format(high)} мс: ${format(count)} запросов`, high])}],
        'Задержка, мс', 'Число запросов · логарифмическая шкала', {bars: true, logY: true,
          xMax: Math.max(1, ...m.distributions[population].histogram.map(b => b[1]))});
      const total = timeSeries(b => b.rps, 'Все HTTP');
      const useful = timeSeries(b => b.success_rps, 'Успешные валидные HTTP');
      useful[0].color = COLORS[1]; useful[0].dash = '7 4';
      const sameRps = m.result.timeline.every(b => b.rps === b.success_rps);
      plot(grid, 'throughput', '4. Пропускная способность · RPS',
        'Пп. 3 и 7. X — время, Y — завершённые запросы в секунду. Выше — больше обработанных запросов. ' +
        (sameRps ? 'Все запросы успешны: общий и полезный RPS совпадают, показана одна линия.' :
          'Синяя линия — все ответы; оранжевый пунктир — успешные валидные. Разница состоит из отказов и ожидаемых 4xx.'),
        sameRps ? [{...total[0], name: 'Общий = полезный RPS'}] : [...total, ...useful],
        'Время от старта, мин:с', 'Запросов/с', timeOptions);
      plot(grid, 'failures', '5. Неожиданные отказы',
        'П. 3.a–b. X — время, Y — процент неуспешных запросов в окне. Ноль — отказов нет, 100% — ни один запрос не выполнен. ' +
        'Ожидаемые 400/401/404 от ошибочных действий исключены. Пунктир — допустимый 1%.',
        timeSeries(b => b.unexpected_failure_rate == null ? null : b.unexpected_failure_rate * 100, 'Неожиданные отказы'),
        'Время от старта, мин:с', 'Отказы, %', {...timeOptions, threshold: 1, thresholdLabel: 'Порог 1%'});
      const help = [
        '100% означает занятое целиком выделенное ядро. Длительное плато около 100% указывает на насыщение CPU.',
        'Показан рабочий набор контейнера. Сравнивайте начало и конец постоянной нагрузки; рост сам по себе не доказывает утечку.',
        'Скорость чтения с диска между отсчётами. Ноль возможен при чтении из кэша или отсутствии дисковых операций.',
        'Скорость записи на диск между отсчётами. Отдельные пики могут соответствовать сбросу данных на диск.'
      ];
      RESOURCE_KEYS.forEach((key, metric) => plot(grid, `resource-${key}`,
        `${6 + metric}. ${RESOURCE_NAMES[metric]} · все компоненты`,
        `П. 8. X — время, Y — ${RESOURCE_UNITS[metric]}. ${help[metric]} Каждый отсчёт docker stats сохранён, усреднения для графика нет.`,
        resourcesSeries(models, metric), 'Время от старта, мин:с', RESOURCE_UNITS[metric], timeOptions));
    }
    function drawStatistics(models, p, population) {
      const kpis = doc.getElementById('run-kpis'); kpis.replaceChildren();
      const statistics = doc.getElementById('run-statistics'); statistics.replaceChildren();
      const phases = doc.getElementById('phase-table'); phases.replaceChildren();
      if (!models.length) return;
      const r = models[0].result;
      const measured = r.phases.filter(phase => phase.name !== 'warmup');
      const failures = measured.every(phase => Number.isFinite(phase.unexpected_failures))
        ? measured.reduce((total, phase) => total + phase.unexpected_failures, 0) : null;
      const duration = r.duration_seconds ?? measured.reduce((total, phase) => total + phase.end - phase.start, 0);
      const populationName = {all: 'всех операций', valid: 'валидных операций', invalid: 'ошибочных операций'}[population];
      const metrics = [
        [r.latency_ms[population].count, `запросов · ${populationName}`],
        [r.success_rps.mean, 'полезных запросов/с · среднее'],
        [failures, 'неожиданных отказов · все операции'],
        [timeLabel(duration), 'измерение без прогрева · мин:с']
      ];
      for (const [value, label] of metrics) {
        const metric = element('div');
        metric.append(element('strong', {}, format(value)), element('span', {}, label));
        kpis.append(metric);
      }
      table(statistics, 'После прогрева: задержки в миллисекундах, пропускная способность в запросах/с. Выборка — число запросов или временных окон.',
        ['Метрика', 'Выборка', 'Среднее', 'Min', 'Max', 'p50', 'p75', 'p90', 'p95', 'p99'],
        [['Задержка · все операции', r.latency_ms.all], ['Задержка · валидные', r.latency_ms.valid],
          ['Задержка · ошибочные', r.latency_ms.invalid], ['Общий RPS', r.rps], ['Полезный RPS', r.success_rps]]
          .map(([name, s]) => [name, s.count, ...['mean', 'min', 'max', 'p50', 'p75', 'p90', 'p95', 'p99'].map(key => s[key])]), p);
      table(phases, `Порог: p95 ≤ ${format(r.run.plan.sla_ms)} мс; неожиданные отказы ≤ ${format((r.run.plan.max_failure_rate ?? 0.01) * 100)}%.`,
        ['Этап', 'VU', 'Длительность, с', 'Запросы', 'p95, мс', 'Полезный RPS', 'Отказы, %', 'SLA'],
        r.phases.map(phase => [phaseName(phase), phase.vus, phase.end - phase.start, phase.requests,
          phase.latency_ms.p95, phase.success_rps, phase.failure_rate == null ? null : phase.failure_rate * 100,
          phase.stable === true ? 'Соблюдён' : phase.stable === false ? 'Нарушен' : 'Не оценён']));
    }
    function drawDetails(models, p) {
      const host = doc.getElementById('details');
      const opened = host.querySelector('details')?.getAttribute('open') != null;
      host.replaceChildren();
      for (const m of models) {
        const r = m.result;
        const details = element('details', opened ? {open: ''} : {});
        details.append(element('summary', {}, `${m.name} · ${r.run.status}`));
        table(details, 'Все перцентили по операциям после прогрева', ['Операция', 'N', 'p50', 'p75', 'p90', 'p95', 'p99'],
          Object.entries(r.operations).map(([key, s]) => [key, s.count, ...[50, 75, 90, 95, 99].map(p => s[`p${p}`])]), p);
        table(details, 'Постоянные фазы и переходы', ['Фаза', 'VU', 'N', 'RPS', 'Полезный RPS', 'Отказы, %', 'Ошибочные HTTP, %', 'p50', 'p75', 'p90', 'p95', 'p99', 'SLA'],
          r.phases.map(b => [b.name, b.vus, b.requests, b.rps, b.success_rps,
            b.failure_rate == null ? null : b.failure_rate * 100, b.invalid_http_fraction == null ? null : b.invalid_http_fraction * 100,
            ...[50, 75, 90, 95, 99].map(p => b.latency_ms[`p${p}`]), b.stable === true ? 'подтверждён' : b.stable === false ? 'нарушен' : 'не оценён']), p);
        table(details, 'Распределение пропускной способности после прогрева', ['RPS', 'N окон', 'min', 'max', 'mean', 'median', 'p75', 'p90', 'p95', 'p99'],
          [['все HTTP', r.rps], ['полезный RPS', r.success_rps]].map(([name, s]) =>
            [name, s.count, ...['min', 'max', 'mean', 'median', 'p75', 'p90', 'p95', 'p99'].map(k => s[k])]), p);
        const resourceRows = [];
        for (const [component, stats] of Object.entries(r.measurement_resources)) {
          RESOURCE_KEYS.forEach((key, index) => {
            const s = stats[key];
            resourceRows.push([component, `${RESOURCE_NAMES[index]}, ${RESOURCE_UNITS[index]}`, s.count,
              ...['min', 'max', 'mean', 'median'].map(k => s[k] == null ? null : s[k] / RESOURCE_DIVISORS[index])]);
          });
        }
        table(details, 'Ресурсы после прогрева, без завершения', ['Компонент', 'Ресурс', 'N', 'min', 'max', 'mean', 'median'], resourceRows);
        if (r.steady_analysis) {
          const {start, end} = r.steady_analysis;
          const rows = [['Все операции · p95, мс', start.latency_ms.p95, end.latency_ms.p95],
            ['Валидные операции · p95, мс', start.valid_latency_ms.p95, end.valid_latency_ms.p95],
            ['Полезный RPS', start.success_rps, end.success_rps]];
          for (const component of Object.keys(start.resources)) RESOURCE_KEYS.forEach((key, i) =>
            rows.push([`${component} · ${RESOURCE_NAMES[i]}, ${RESOURCE_UNITS[i]}`,
              start.resources[component][key].mean == null ? null : start.resources[component][key].mean / RESOURCE_DIVISORS[i],
              end.resources[component][key].mean == null ? null : end.resources[component][key].mean / RESOURCE_DIVISORS[i]]));
          table(details, `Начало/конец постоянной фазы: ${format(start.end - start.start)} с в каждой трети`,
            ['Показатель', 'Первая треть', 'Последняя треть'], rows);
        }
        const files = element('p');
        for (const [name, href] of [['Итог JSON', m.summary], ...Object.entries(m.files)]) {
          files.append(element('a', {href}, name), doc.createTextNode(' · '));
        }
        details.append(files);
        const svgs = element('p');
        svgs.append(doc.createTextNode('Отдельные SVG: '));
        for (const [name, href] of Object.entries(m.svg_files)) svgs.append(element('a', {href}, name), doc.createTextNode(' · '));
        if (Object.keys(m.svg_files).length) details.append(svgs); host.append(details);
      }
    }
    function drawComparison(p) {
      const section = doc.getElementById('comparison');
      const models = data.runs.filter(m => full(m) && ['soak', 'soak10', 'soak20'].includes(m.result.run.plan.name));
      section.hidden = !models.length;
      if (!models.length) return;
      const steady = m => m.result.phases.find(b => b.name === 'steady');
      const host = doc.getElementById('comparison-table'); host.replaceChildren();
      table(host, 'Фактическая доля ошибочных HTTP и скорость валидных действий',
        ['Прогон', 'Ошибочные HTTP, %', 'N валидных', `p${p} валидных, мс`, `p${p} ошибочных, мс`, 'Общий RPS', 'Полезный RPS', 'Отказы, %'],
        models.map(m => {
          const b = steady(m);
          return [m.name, b.invalid_http_fraction == null ? null : b.invalid_http_fraction * 100,
            b.valid_latency_ms.count, b.valid_latency_ms[`p${p}`], b.invalid_latency_ms[`p${p}`], b.rps, b.success_rps,
            b.failure_rate == null ? null : b.failure_rate * 100];
        }));
      const components = [...new Set(models.flatMap(m => Object.keys(m.result.steady_resources || {})))];
      for (const component of components) {
        table(host, `Ресурсы на постоянной фазе · ${COMPONENT_NAMES[component] || component} · среднее по отсчётам`,
          ['Прогон', ...RESOURCE_NAMES.map((name, i) => `${name}, ${RESOURCE_UNITS[i]}`)],
          models.map(m => [m.name, ...RESOURCE_KEYS.map((key, i) => {
            const mean = m.result.steady_resources?.[component]?.[key]?.mean;
            return mean == null ? null : mean / RESOURCE_DIVISORS[i];
          })]));
      }
    }
    function updateTrials() {
      const models = data.runs.filter(m => m.result.run.plan.name === controls.scenario.value);
      controls.trial.replaceChildren();
      models.forEach(m => controls.trial.append(element('option', {value: m.name},
        `${m.name}${full(m) ? '' : ' · проверка / не завершён'}`)));
      const complete = models.filter(full);
      controls.trial.value = (complete.at(-1) || models.at(-1))?.name || '';
    }
    function update() {
      tooltip.hidden = true;
      const p = Number(controls.percentile.value), population = controls.population.value;
      const models = data.runs.filter(m => m.result.run.plan.name === controls.scenario.value &&
        controls.trial.value === m.name);
      const fullRepeats = data.runs.filter(m => m.result.run.plan.name === controls.scenario.value && full(m)).length;
      doc.getElementById('shown').textContent = `Показано прогонов: ${models.length}. ` +
        (models.some(m => !full(m)) ? 'Короткие и незавершённые прогоны не подтверждают производительность.' :
          `Полных повторов сценария: ${fullRepeats}. Фильтр операций меняет задержки и число запросов; RPS, отказы и ресурсы относятся ко всему прогону.`);
      const host = doc.getElementById('percentile-table'); host.replaceChildren();
      table(host, 'Сравнение повторов · все пять перцентилей выбранных операций · мс', ['Прогон', 'N', 'p50', 'p75', 'p90', 'p95', 'p99'],
        data.runs.filter(m => m.result.run.plan.name === controls.scenario.value && full(m)).map(m => { const s = m.result.latency_ms[population]; return [m.name, s.count, ...[50, 75, 90, 95, 99].map(p => s[`p${p}`])]; }), p);
      doc.getElementById('selected-summary').textContent = models.length
        ? `Выбран p${p}: ` + models.map(m => `${m.name} — ${format(m.result.latency_ms[population][`p${p}`])} мс`).join('; ')
        : 'Нет измерений для выбранного набора прогонов.';
      const conclusions = doc.getElementById('conclusions');
      const previous = conclusions.querySelector('details');
      const opened = !previous || previous.getAttribute('open') != null;
      conclusions.replaceChildren();
      models.forEach(m => {
        const block = element('details', opened ? {open: ''} : {});
        const heading = {ramp: 'Граница устойчивой работы', stress: 'Перегрузка и восстановление'}[m.result.run.plan.name] || 'Итоги длительной нагрузки';
        block.append(element('summary', {}, `${heading} · ${m.name}`));
        m.result.conclusions.forEach(text => block.append(element('p', {}, text)));
        if (!m.result.conclusions.length) block.append(element('p', {}, 'Оцените постоянную фазу и ресурсы в подробностях прогона.'));
        conclusions.append(block);
      });
      drawStatistics(models, p, population); drawMain(models, p, population); drawDetails(models, p); drawComparison(p);
    }
    function updateAtCurrentPosition() {
      const x = win.scrollX || 0, y = win.scrollY || 0;
      const top = header?.getBoundingClientRect().bottom || 0;
      const views = Array.from(doc.querySelectorAll('[id]'))
        .filter(node => !['top', 'charts', 'chart-data', 'tooltip', ...Object.keys(controls)].includes(node.getAttribute('id')))
        .map(node => ({id: node.getAttribute('id'), rect: node.getBoundingClientRect(),
          left: node.scrollLeft || 0, top: node.scrollTop || 0,
          chartLeft: node.querySelector('.chart-host')?.scrollLeft || 0}));
      const visible = views.filter(({rect}) => rect.height > 0 && rect.bottom > top && rect.top < win.innerHeight);
      const anchor = visible.filter(({rect}) => rect.top <= top).sort((a, b) => a.rect.height - b.rect.height)[0]
        || visible.sort((a, b) => a.rect.top - b.rect.top)[0];
      update();
      for (const view of views) {
        const node = doc.getElementById(view.id);
        if (!node) continue;
        node.scrollLeft = view.left; node.scrollTop = view.top;
        const chart = node.querySelector('.chart-host');
        if (chart) chart.scrollLeft = view.chartLeft;
      }
      // Keep the same visible content in place even when earlier charts become empty.
      const target = anchor && doc.getElementById(anchor.id);
      win.scrollTo?.({left: x, top: target ? (win.scrollY || 0) + target.getBoundingClientRect().top - anchor.rect.top : y,
        behavior: 'instant'});
    }
    const scenarios = Object.keys(data.scenarios).filter(key => data.runs.some(m => m.result.run.plan.name === key));
    scenarios.forEach(key => controls.scenario.append(element('option', {value: key}, data.scenarios[key])));
    controls.scenario.value = scenarios.includes('ramp') ? 'ramp' : scenarios[0] || '';
    controls.scenario.addEventListener('change', () => { updateTrials(); updateAtCurrentPosition(); });
    for (const key of ['trial', 'population', 'percentile']) controls[key].addEventListener('change', updateAtCurrentPosition);
    for (const link of doc.querySelectorAll('[data-run]')) link.addEventListener('click', () => {
      const model = data.runs.find(m => m.name === link.dataset.run);
      if (!model) return;
      controls.scenario.value = model.result.run.plan.name;
      updateTrials(); controls.trial.value = model.name; update();
    });
    doc.addEventListener('keydown', event => { if (event.key === 'Escape') tooltip.hidden = true; });
    let resizeTimer;
    win.addEventListener?.('resize', () => {
      win.clearTimeout(resizeTimer);
      resizeTimer = win.setTimeout(update, 150);
    });
    updateTrials(); update();
  }
  if (typeof module !== 'undefined') module.exports = {mount, format, full};
  if (typeof document !== 'undefined') mount(document, window);
})();
