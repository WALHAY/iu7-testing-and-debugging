"""Offline load-test report, with an overview and drill-down into saved runs."""
import html
import json
import math
import os
from pathlib import Path
from string import Template
from urllib.parse import quote

SCENARIOS = {'ramp': 'Рост нагрузки', 'stress': 'Стресс и восстановление',
             'soak': 'Постоянная нагрузка · 0%', 'soak10': 'Постоянная нагрузка · 10%',
             'soak20': 'Постоянная нагрузка · 20%'}


def relative_link(path, output):
    return quote(os.path.relpath(path, output), safe='/')


def distribution(values):
    values = sorted(values)
    if not values:
        return dict(curve=[], histogram=[])
    curve = []
    for p in range(101):
        rank = (len(values) - 1) * p / 100
        low, high = math.floor(rank), math.ceil(rank)
        curve.append([p, values[low] + (values[high] - values[low]) * (rank - low)])
    step = max(values[-1] / 30, 1e-9)
    counts = [0] * 30
    for value in values:
        counts[min(29, int(value / step))] += 1
    return dict(curve=curve, histogram=[[i * step, (i + 1) * step, count]
                                      for i, count in enumerate(counts)])


def chart_model(result, latencies, resources, source, output, name=None):
    populations = {'all': [v for _, v, _ in latencies],
                   'valid': [v for _, v, t in latencies if t.get('invalid') == 'false'],
                   'invalid': [v for _, v, t in latencies if t.get('invalid') == 'true']}
    resource_keys = ('cpu_percent', 'ram_bytes', 'disk_read_bytes_per_second', 'disk_write_bytes_per_second')
    return dict(name=name or source.name, result=result,
        distributions={key: distribution(values) for key, values in populations.items()},
        rps_distribution=distribution([b['rps'] for b in result['timeline']
                                      if b['start'] >= result['phases'][0]['end']]),
        resource_points={component: [[r['elapsed'], *(r.get(key) for key in resource_keys)] for r in rows
                                    if 0 <= r['elapsed'] < result['planned_duration_seconds']]
                         for component, rows in resources.items()},
        files={p.name: relative_link(p, output) for p in source.iterdir() if p.is_file()
               and p.name in ('run.json', 'requests.json', 'resources.jsonl', 'k6-summary.json',
                              'k6.log', 'app.log', 'postgres.log', 'redis.log', 'seaweedfs.log')},
        report=relative_link(output / 'index.html', output),
        summary=relative_link(output / 'summary.json', output),
        svg_files={p.stem: relative_link(p, output) for p in output.glob('*.svg')})


def cell(value):
    if value is None:
        return '—'
    if isinstance(value, int):
        return f'{value:,}'.replace(',', '\u202f')
    if isinstance(value, float):
        return f'{value:,.3f}'.replace(',', '\u202f').replace('.', ',')
    return html.escape(str(value))


def scenario_overview(models):
    """Show ranges across full repetitions; never average their percentiles."""
    rows = []
    for scenario, label in SCENARIOS.items():
        runs = [m for m in models if m['result']['run']['plan']['name'] == scenario]
        if not runs:
            continue
        complete = [m for m in runs if m['result']['run']['status'] == 'completed'
                    and m['result']['run']['plan']['scale'] == 1]
        latest = (complete or runs)[-1]
        values = [len(complete), sum(m['result']['latency_ms']['all']['count'] for m in complete)]
        for section, key in [('latency_ms', 'p95'), ('success_rps', 'mean')]:
            samples = [(m['result'][section]['all'] if section == 'latency_ms' else m['result'][section]).get(key)
                       for m in complete]
            samples = [value for value in samples if value is not None]
            values.append('—' if not samples else cell(min(samples)) if min(samples) == max(samples)
                          else f'{cell(min(samples))}–{cell(max(samples))}')
        rows.append('<tr><th scope="row"><a href="#filters" data-run="' +
                    html.escape(latest['name'], quote=True) + '">' + html.escape(label) + '</a></th>' +
                    ''.join(f'<td>{cell(v)}</td>' for v in values) + '</tr>')
    return ''.join(rows)


def render_page(models, output, title, manifest=None, pooled=None, links=(), audit=None):
    full = [m for m in models if m['result']['run']['status'] == 'completed'
            and m['result']['run']['plan']['scale'] == 1]
    total = sum(m['result']['latency_ms']['all']['count'] for m in full)
    rows = []
    for model in models:
        result = model['result']
        stats = result['latency_ms']['all']
        status = result['run']['status']
        if result['run']['plan']['scale'] != 1:
            status += ' · короткая проверка'
        values = [status, stats['count'], *(stats.get(f'p{p}') for p in (50, 75, 90, 95, 99)),
                  result['success_rps'].get('median'), result['recovery']['seconds']]
        rows.append('<tr><th scope="row"><a href="#filters" data-run="' + html.escape(model['name'], quote=True) + '">' +
                    html.escape(model['name']) + '</a></th>' + ''.join(f'<td>{cell(v)}</td>' for v in values) + '</tr>')
    cpu_note = ('macOS: контейнеры используют разные виртуальные CPU Docker. '
                'Привязка к разным физическим ядрам не гарантируется; мониторинг на хосте без закрепления.'
                if (manifest or {}).get('cpu_isolation') == 'docker-vm-vcpu' or
                any(m['result']['run'].get('cpu_isolation') == 'docker-vm-vcpu' for m in models) else '')
    payload = json.dumps(dict(runs=models, scenarios=SCENARIOS, pooled=pooled or {}),
                         ensure_ascii=False, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c')
    measurement_seconds = round(sum(m['result'].get('duration_seconds', 0) for m in full))
    hours, remainder = divmod(measurement_seconds, 3600)
    duration = f'{hours} ч {remainder // 60:02d} мин' if hours else f'{remainder // 60} мин {remainder % 60:02d} с'
    if audit and audit.get('passed'):
        audit_badge = '<span class="status ok">Данные проверены</span>'
        audit_note = (f'Источник: {audit["experiment"]}. Проверены все {len(audit["runs"])} прогонов: '
                      'счётчики и перцентили исходных запросов совпали с итогами k6; мониторинг всех пяти компонентов покрывает нагрузку. '
                      'Короткий и остановленный эксперименты исключены. Отсчёты после окончания плана не входят в графики ресурсов.')
    else:
        audit_badge = '<span class="status bad">Аудит не пройден</span>' if audit else '<span class="status">Сохранённые измерения</span>'
        audit_note = ('Проверка исходных данных выявила ошибки. Подробности — в audit.json.' if audit else
                      'Результаты рассчитаны по сохранённым запросам и отсчётам ресурсов.')
    created = (manifest or {}).get('created_utc', '')
    date = '.'.join(reversed(created[:10].split('-'))) if created else 'Дата в конфигурации прогона'
    assignment = Path(__file__).resolve().parent.parent / 'lab04.pdf'
    pdf_reference = ('<a href="' + relative_link(assignment, output) + '">Задание · lab04.pdf</a>'
                     if assignment.is_file() else 'Лабораторная работа №4 · пункты 6 и 8')
    template = Template(Path(__file__).with_name('report_template.html').read_text(encoding='utf-8'))
    page = template.substitute(title=html.escape(title), count=len(full), samples=cell(total),
        scenario_count=len({m['result']['run']['plan']['name'] for m in full}),
        measurement_time=duration, overview_rows=scenario_overview(models),
        audit_note=html.escape(audit_note), audit_badge=audit_badge, date=html.escape(date),
        attempts=len(models), rows=''.join(rows), cpu_note=html.escape(cpu_note),
        links=' · '.join(f'<a href="{html.escape(href, quote=True)}">{html.escape(label)}</a>' for label, href in links),
        environment=html.escape(json.dumps(manifest or {}, ensure_ascii=False, indent=2)),
        pdf_reference=pdf_reference,
        chart_data=payload, chart_script=Path(__file__).with_name('report_charts.js').read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=True)
    (output / 'index.html').write_text(page, encoding='utf-8')
