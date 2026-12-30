#!/usr/bin/env python3
"""Build an offline HTML/SVG report from every k6 request and Docker sample."""
import argparse
import html
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from audit import timestamp
from presentation import chart_model, relative_link, render_page

PERCENTILES = (0.5, 0.75, 0.9, 0.95, 0.99)


def quantile(values, p):
    if not values:
        return None
    return sorted_quantile(sorted(values), p)


def sorted_quantile(values, p):
    position = (len(values) - 1) * p
    low = math.floor(position)
    return values[low] + (values[math.ceil(position)] - values[low]) * (position - low)


def summary(values):
    if not values:
        return dict(count=0)
    values = sorted(values)
    return dict(count=len(values), min=values[0], max=values[-1], mean=statistics.mean(values),
                median=statistics.median(values), **{f'p{int(p * 100)}': sorted_quantile(values, p) for p in PERCENTILES})


def svg(path, title, series, xlabel, ylabel, boundaries=(), bars=False):
    width, height, left, top, plot_w, plot_h = 900, 360, 80, 45, 770, 245
    points = [point for _, values in series for point in values
              if point[1] is not None and math.isfinite(point[1])]
    if not points:
        return
    xmax = max(1, max(p[0] for p in points) + (points[1][0] - points[0][0] if bars and len(points) > 1 else 0))
    xmin = min(0, min(p[0] for p in points))
    def px(value):
        return left + (value - xmin) / (xmax - xmin) * plot_w
    ymax = max(1, max(p[1] for p in points)) * 1.05
    colors = ('#2563eb', '#d97706', '#dc2626', '#15803d', '#7e22ce')
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<g font-family="sans-serif" font-size="12" fill="#111827">',
             f'<text x="{left}" y="22" font-size="16">{html.escape(title)}</text>']
    for i in range(6):
        x, y = left + plot_w * i / 5, top + plot_h - plot_h * i / 5
        parts.extend([f'<path d="M {left} {y} H {left + plot_w}" stroke="#e5e7eb"/>',
                      f'<text x="{left - 8}" y="{y + 4}" text-anchor="end">{ymax * i / 5:.3g}</text>',
                      f'<text x="{x}" y="{top + plot_h + 18}" text-anchor="middle">{xmin + (xmax - xmin) * i / 5:.3g}</text>'])
    for seconds, label in boundaries:
        x = px(seconds)
        if 0 <= seconds <= xmax:
            parts.extend([f'<path d="M {x} {top} V {top + plot_h}" stroke="#9ca3af" stroke-dasharray="4 4"/>',
                          f'<text x="{x + 3}" y="{top + 8}" transform="rotate(90 {x + 3} {top + 8})" font-size="10">{html.escape(label)}</text>'])
    for i, (name, values) in enumerate(series):
        color = colors[i % len(colors)]
        if bars:
            bar_width = plot_w / max(1, len(values)) * 0.9
            for x, y in values:
                if y is None:
                    continue
                py = top + plot_h - y / ymax * plot_h
                parts.append(f'<rect x="{px(x)}" y="{py}" width="{bar_width}" height="{top + plot_h - py}" fill="{color}"/>')
        else:
            commands, connected = [], False
            for x, y in values:
                if y is None:
                    connected = False
                    continue
                commands.append(f'{"L" if connected else "M"}{px(x):.2f},{top + plot_h - y / ymax * plot_h:.2f}')
                connected = True
            parts.append(f'<path d="{" ".join(commands)}" stroke="{color}" stroke-width="2" fill="none"/>')
        parts.append(f'<text x="{left + i * 155}" y="{height - 8}" fill="{color}">{html.escape(name)}</text>')
    parts.extend([f'<text x="{left + plot_w / 2}" y="{height - 29}" text-anchor="middle">{html.escape(xlabel)}</text>',
                  f'<text x="12" y="35">{html.escape(ylabel)}</text>', '</g></svg>'])
    path.write_text('\n'.join(parts))


def analyze(folder):
    run = json.loads((folder / 'run.json').read_text())
    plan = run['plan']
    points = defaultdict(list)
    with (folder / 'requests.json').open() as stream:
        for line in stream:
            item = json.loads(line)
            if item.get('type') == 'Point' and item['metric'] in (
                    'operation_latency', 'vus', 'scenario_elapsed_seconds'):
                data = item['data']
                points[item['metric']].append((timestamp(data['time']), data['value'], data.get('tags', {})))
    if not points['scenario_elapsed_seconds']:
        raise ValueError('No scenario clock; k6 did not execute the scenario')
    origin = points['scenario_elapsed_seconds'][0][0] - points['scenario_elapsed_seconds'][0][1]
    for name in points:
        points[name] = [(t - origin, v, tags) for t, v, tags in points[name]]
    phases, cursor = [], 0
    for p in plan['phases']:
        phases.append(dict(p, start=cursor, end=cursor + p['seconds']))
        cursor += p['seconds']
    width = plan['bucket_seconds']
    observed_end = max(t for values in points.values() for t, _, _ in values)
    timeline_end = cursor if run['status'] == 'completed' else min(cursor, max(1, math.ceil(observed_end)))
    by_bucket, by_phase = defaultdict(list), defaultdict(list)
    vus_by_bucket = defaultdict(list)
    for point in points['operation_latency']:
        by_bucket[math.floor(point[0] / width)].append(point)
        by_phase[point[2].get('phase')].append(point)
    for t, v, _ in points['vus']:
        vus_by_bucket[math.floor(t / width)].append(v)
    # Warmup, transitions and graceful termination do not enter plateau conclusions.
    latencies = [(t, v, tags) for t, v, tags in points['operation_latency']
                 if tags.get('phase') not in ('warmup', 'grace')]
    total_duration = cursor - plan['phases'][0]['seconds']
    buckets = []
    for start in range(0, timeline_end, width):
        end = min(timeline_end, start + width)
        events = [point for point in by_bucket[start // width] if point[0] < end]
        selected = [v for _, v, _ in events]
        ops = [tag for _, _, tag in events]
        errors = sum(tag['outcome'] == 'failure' for tag in ops)
        expected = sum(tag['outcome'] == 'rejected' for tag in ops)
        count = len(ops)
        buckets.append(dict(start=start, end=end, count=count, latency_ms=summary(selected),
                            valid_latency_ms=summary([v for _, v, tag in events if tag.get('invalid') == 'false']),
                            invalid_latency_ms=summary([v for _, v, tag in events if tag.get('invalid') == 'true']),
                            rps=count / (end - start), success_rps=(count - errors - expected) / (end - start),
                            unexpected_failure_rate=errors / count if count else None,
                            expected_rejections=expected,
                            vus=max(vus_by_bucket[start // width], default=0)))
    phase_results = []
    for phase in phases:
        name = phase['name']
        events = by_phase[name]
        latency = [v for _, v, _ in events]
        operations = [tag for _, _, tag in events]
        count = len(operations)
        errors = sum(tag['outcome'] == 'failure' for tag in operations)
        expected = sum(tag['outcome'] == 'rejected' for tag in operations)
        action_count = sum(tag.get('operation') != 'login' for tag in operations)
        invalid_count = sum(tag.get('invalid') == 'true' for tag in operations)
        full = [b for b in buckets if b['start'] >= phase['start'] and b['end'] <= phase['end']]
        stats = summary(latency)
        stable = None
        plateau = name.startswith('hold-') or name in ('baseline', 'overload', 'recovery', 'steady')
        if plateau and stats['count'] >= plan['minimum_samples'] and plan['scale'] == 1 and run['status'] == 'completed':
            stable = (stats['p95'] <= plan['sla_ms'] and errors / max(1, count) <= plan['max_failure_rate'])
        phase_results.append(dict(phase, latency_ms=stats, requests=count, rps=count / phase['seconds'],
                                  valid_latency_ms=summary([v for _, v, tag in events if tag.get('invalid') == 'false']),
                                  invalid_latency_ms=summary([v for _, v, tag in events if tag.get('invalid') == 'true']),
                                  success_rps=(count - errors - expected) / phase['seconds'],
                                  rps_distribution=summary([b['rps'] for b in full]),
                                  success_rps_distribution=summary([b['success_rps'] for b in full]),
                                  unexpected_failures=errors, failure_rate=errors / count if count else None,
                                  expected_rejections=expected, user_actions=action_count,
                                  invalid_actions=invalid_count,
                                  invalid_action_fraction=invalid_count / action_count if action_count else None,
                                  invalid_http_fraction=invalid_count / count if count else None,
                                  stable=stable))
    operations = sorted(set(tag['operation'] for _, _, tag in latencies))
    by_operation = {name: summary([v for _, v, tag in latencies if tag['operation'] == name]) for name in operations}
    populations = {name: summary([v for _, v, tag in latencies if predicate(tag)]) for name, predicate in (
        ('all', lambda tag: True), ('valid', lambda tag: tag.get('invalid') == 'false'),
        ('invalid', lambda tag: tag.get('invalid') == 'true'))}
    resource_points = defaultdict(list)
    resource_file = folder / 'resources.jsonl'
    if resource_file.exists():
        for line in resource_file.read_text().splitlines():
            row = json.loads(line)
            row['elapsed'] = row['time'] - origin
            resource_points[row['component']].append(row)
    resources = {}
    measurement_resources = {}
    resource_keys = ('cpu_percent', 'ram_bytes', 'disk_read_bytes', 'disk_write_bytes',
                     'disk_read_bytes_per_second', 'disk_write_bytes_per_second')
    def resource_summary(rows):
        return {key: summary([row[key] for row in rows if key in row]) for key in resource_keys}
    for component, rows in resource_points.items():
        resources[component] = resource_summary(rows)
        measurement_resources[component] = resource_summary(
            [r for r in rows if phases[0]['end'] <= r['elapsed'] < cursor])
    steady_analysis = None
    steady_resources = {}
    steady = next((p for p in phases if p['name'] == 'steady'), None)
    if steady:
        steady_resources = {c: resource_summary([r for r in rows if steady['start'] <= r['elapsed'] < steady['end']])
                            for c, rows in resource_points.items()}
        third = steady['seconds'] / 3
        steady_analysis = {}
        for label, start, end in (('start', steady['start'], steady['start'] + third),
                                  ('end', steady['end'] - third, steady['end'])):
            events = [point for point in by_phase['steady'] if start <= point[0] < end]
            tags = [tag for _, _, tag in events]
            steady_analysis[label] = dict(start=start, end=end, requests=len(events),
                latency_ms=summary([v for _, v, _ in events]),
                valid_latency_ms=summary([v for _, v, tag in events if tag.get('invalid') == 'false']),
                rps=len(events) / third,
                success_rps=sum(t['outcome'] == 'success' for t in tags) / third,
                resources={c: resource_summary([r for r in rows if start <= r['elapsed'] < end])
                           for c, rows in resource_points.items()})
    valid_buckets = [b for b in buckets if b['start'] >= plan['phases'][0]['seconds']]
    conclusions = []
    recovery = dict(overload_observed=False, recovered=False, seconds=None)
    if plan['scale'] != 1:
        conclusions.append('Укороченный проверочный прогон: выводы о производительности не подтверждены.')
    if run['status'] != 'completed':
        conclusions.append('Прогон не завершён: частичные данные сохранены, SLA и восстановление не подтверждаются.')
    if plan['name'] == 'ramp':
        holds = [p for p in phase_results if p['name'].startswith('hold-')]
        stable = [p['vus'] for p in holds if p['stable']]
        bad = [p['vus'] for p in holds if p['stable'] is False]
        conclusions.append(f'Устойчивые ступени по SLA p95 ≤ {plan["sla_ms"]} мс и отказам ≤ 1%: {stable or "не подтверждены"}.')
        conclusions.append(f'Ступени, нарушающие SLA или порог отказов: {bad or "не обнаружены; граница отказа не установлена"}.')
    if plan['name'] == 'stress':
        by_phase = {p['name']: p for p in phase_results}
        baseline, overload = by_phase['baseline'], by_phase['overload']
        base_p95 = baseline['latency_ms'].get('p95')
        overload_p95 = overload['latency_ms'].get('p95')
        if (baseline['stable'] and overload['requests'] >= plan['minimum_samples']
                and base_p95 is not None and overload_p95 is not None):
            recovery['overload_observed'] = bool(overload['failure_rate'] > 0.01 or
                                                overload_p95 > max(plan['sla_ms'], base_p95 * 2))
            candidates = [b for b in buckets if b['start'] >= by_phase['recovery']['start']
                          and b['end'] <= by_phase['recovery']['end'] and b['end'] - b['start'] == width]
            for i in range(len(candidates) - 2):
                window = candidates[i:i + 3]
                if all(b['count'] >= 10 and b['latency_ms']['p95'] <= max(base_p95 * 1.2, base_p95 + 20)
                       and b['unexpected_failure_rate'] <= 0.01
                       and b['success_rps'] >= baseline['success_rps'] * 0.8 for b in window):
                    recovery.update(recovered=True, seconds=window[0]['start'] - overload['end'],
                                    confirmed_after_seconds=window[-1]['end'] - overload['end'])
                    break
        if not recovery['overload_observed']:
            conclusions.append('Перегруз по p95/отказам не подтверждён; увеличьте --stress-vus. Время восстановления не установлено.')
            recovery.update(recovered=False, seconds=None)
        elif recovery['recovered']:
            conclusions.append(f'Восстановление: {recovery["seconds"]} с после завершения перегруза; критерий удержан три окна подряд.')
        else:
            conclusions.append('Перегруз наблюдался; восстановление в пределах периода наблюдения не подтверждено.')
    for p in phase_results:
        if p['requests'] < plan['minimum_samples'] and (p['name'].startswith('hold-') or
                p['name'] in ('baseline', 'overload', 'recovery', 'steady')):
            conclusions.append(f'{p["name"]}: {p["requests"]} запросов — недостаточно для уверенного вывода (минимум {plan["minimum_samples"]}).')
    if steady_analysis:
        first, last = steady_analysis['start'], steady_analysis['end']
        if first['requests'] and last['requests']:
            conclusions.append(f'Постоянная нагрузка: p95 в первой/последней трети '
                               f'{first["latency_ms"]["p95"]:.1f}/{last["latency_ms"]["p95"]:.1f} мс; '
                               f'полезный RPS {first["success_rps"]:.2f}/{last["success_rps"]:.2f}.')
    missing = set(run.get('containers', {})) - set(resources)
    if missing or run.get('monitor_errors'):
        conclusions.append(f'Мониторинг неполон: отсутствуют {sorted(missing)}; ошибки: {run.get("monitor_errors", [])}.')
    result = dict(run=run, origin=origin, duration_seconds=total_duration,
                  observed_duration_seconds=observed_end, planned_duration_seconds=cursor,
                  latency_ms=populations, operations=by_operation,
                  rps=summary([b['rps'] for b in valid_buckets]),
                  success_rps=summary([b['success_rps'] for b in valid_buckets]),
                  phases=phase_results, timeline=buckets, resources=resources,
                  measurement_resources=measurement_resources, steady_analysis=steady_analysis,
                  steady_resources=steady_resources,
                  recovery=recovery, conclusions=conclusions)
    return result, latencies, resource_points


def write_report(folder, output=None):
    folder = Path(folder).resolve()
    output = Path(output).resolve() if output is not None else folder
    output.mkdir(parents=True, exist_ok=True)
    result, latencies, resource_points = analyze(folder)
    (output / 'summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    boundaries = [(p['start'], p['name']) for p in result['phases']]
    timeline = result['timeline']
    svg(output / 'latency-time.svg', 'Задержка HTTP во времени',
        [(f'p{p}', [(b['start'], b['latency_ms'].get(f'p{p}')) for b in timeline]) for p in (50, 75, 90, 95, 99)],
        'секунды', 'мс', boundaries)
    values = [v for _, v, _ in latencies]
    svg(output / 'latency-percentiles.svg', 'Перцентили по всем запросам после прогрева',
        [(label, [(p, sorted_quantile(sample, p / 100)) for p in range(101)]) for label, sample in (
            ('все', sorted(values)), ('валидные', sorted(v for _, v, tag in latencies if tag.get('invalid') == 'false')),
            ('ошибочные', sorted(v for _, v, tag in latencies if tag.get('invalid') == 'true'))) if sample],
        'перцентиль, % запросов', 'мс')
    if values:
        bins = 30
        step = max(values) / bins or 1
        counts = [0] * bins
        for value in values:
            counts[min(bins - 1, int(value / step))] += 1
        svg(output / 'latency-histogram.svg', 'Гистограмма задержки: все запросы',
            [('запросы', [(i * step, count) for i, count in enumerate(counts)])], 'задержка, мс', 'число', bars=True)
    svg(output / 'throughput.svg', 'Пропускная способность во времени',
        [('все HTTP', [(b['start'], b['rps']) for b in timeline]),
         ('успешные 2xx', [(b['start'], b['success_rps']) for b in timeline])], 'секунды', 'RPS', boundaries)
    svg(output / 'failures.svg', 'Неожиданные отказы (ожидаемые 4xx исключены)',
        [('отказы, %', [(b['start'], 100 * b['unexpected_failure_rate'] if b['unexpected_failure_rate'] is not None else None)
                       for b in timeline])],
        'секунды', '%', boundaries)
    svg(output / 'vus.svg', 'Число виртуальных пользователей',
        [('VU', [(b['start'], b['vus']) for b in timeline])], 'секунды', 'VU', boundaries)
    rps_values = [b['rps'] for b in timeline if b['start'] >= result['phases'][0]['end']]
    svg(output / 'rps-percentiles.svg', 'Распределение RPS по временным окнам (включая нулевые)',
        [('RPS', [(p, quantile(rps_values, p / 100)) for p in range(101)])], 'перцентиль, % окон', 'RPS')
    for key, title, unit, divisor in (
        ('cpu_percent', 'CPU', '% одного ядра', 1), ('ram_bytes', 'RAM', 'MiB', 1024**2),
        ('disk_read_bytes_per_second', 'Чтение диска', 'KiB/s', 1024),
        ('disk_write_bytes_per_second', 'Запись диска', 'KiB/s', 1024)):
        name = 'resource-' + key
        svg(output / f'{name}.svg', title,
            [(component, [(r['elapsed'], r[key] / divisor) for r in rows if key in r])
             for component, rows in resource_points.items()], 'секунды', unit, boundaries)
    model = chart_model(result, latencies, resource_points, folder, output)
    (output / 'charts.json').write_text(json.dumps(model, ensure_ascii=False, allow_nan=False) + '\n')
    render_page([model], output, 'Нагрузочное тестирование · ' + result['run']['plan']['name'],
                manifest=result['run'], links=[('Итог JSON', 'summary.json'),
                                               ('Все точки k6', model['files']['requests.json'])])
    return result


def write_experiment(folder, output=None):
    """Pool full repetitions by raw requests; keep every trial independently reviewable."""
    folder = Path(folder).resolve()
    output = Path(output).resolve() if output is not None else folder
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((folder / 'experiment.json').read_text())
    models, combined, links = [], defaultdict(list), []
    for name in manifest['runs']:
        source, target = folder / name, output / name
        if not (source / 'run.json').exists():
            links.append((name + ' · нет конфигурации', relative_link(source, output)))
            continue
        if not (source / 'requests.json').exists():
            links.append((name + ' · нет измерений k6', relative_link(source / 'run.json', output)))
            continue
        if not (target / 'charts.json').exists():
            try:
                write_report(source, target)
            except ValueError as error:
                # An interrupted run without a scenario clock remains a diagnostic record.
                links.append((name + ' · ' + str(error), relative_link(source / 'run.json', output)))
                continue
        model = json.loads((target / 'charts.json').read_text())
        model['name'] = name
        model['report'] = relative_link(target / 'index.html', output)
        model['summary'] = relative_link(target / 'summary.json', output)
        model['files'] = {key: relative_link(source / key, output) for key in model['files']}
        model['svg_files'] = {key: relative_link(target / (key + '.svg'), output) for key in model['svg_files']}
        models.append(model)
        result = model['result']
        if result['run']['status'] == 'completed' and result['run']['plan']['scale'] == 1:
            combined[result['run']['plan']['name']].append((source, result))
    pooled = {}
    for scenario, runs in combined.items():
        values, valid, invalid = [], [], []
        steady_values, steady_valid, steady_invalid = [], [], []
        for source, _ in runs:
            with (source / 'requests.json').open() as stream:
                for line in stream:
                    item = json.loads(line)
                    if item.get('type') != 'Point' or item['metric'] != 'operation_latency':
                        continue
                    tags, value = item['data']['tags'], item['data']['value']
                    if tags.get('phase') in ('warmup', 'grace'):
                        continue
                    values.append(value)
                    (invalid if tags.get('invalid') == 'true' else valid).append(value)
                    if tags.get('phase') == 'steady':
                        steady_values.append(value)
                        (steady_invalid if tags.get('invalid') == 'true' else steady_valid).append(value)
        pooled[scenario] = dict(completed_full_runs=len(runs), latency_ms=summary(values),
            valid_latency_ms=summary(valid), invalid_latency_ms=summary(invalid),
            steady=dict(latency_ms=summary(steady_values), valid_latency_ms=summary(steady_valid),
                        invalid_latency_ms=summary(steady_invalid)))
    for model in models:
        pooled.setdefault(model['result']['run']['plan']['name'],
                          dict(completed_full_runs=0, latency_ms=summary([])))
    (output / 'summary.json').write_text(json.dumps(pooled, ensure_ascii=False, indent=2) + '\n')
    (output / 'charts.json').write_text(json.dumps(models, ensure_ascii=False, allow_nan=False) + '\n')
    links.extend([('Конфигурация эксперимента', relative_link(folder / 'experiment.json', output)),
                  ('Объединённые задержки', 'summary.json')])
    render_page(models, output, 'Нагрузочное тестирование HTTP API', manifest, pooled, links)
    return models, pooled


def build_reports(source, output):
    """Rebuild in a separate directory without changing any original results."""
    source, output = source.resolve(), output.resolve()
    if (source / 'run.json').exists():
        write_report(source, output)
    elif (source / 'experiment.json').exists():
        manifest = json.loads((source / 'experiment.json').read_text())
        for name in manifest['runs']:
            if not (source / name / 'requests.json').exists():
                continue
            print('Отчёт: ' + name, flush=True)
            try:
                write_report(source / name, output / name)
            except ValueError as error:
                print(f'{name}: {error}; исходные данные сохранены.', flush=True)
        write_experiment(source, output)
    else:
        experiments = sorted(source.glob('experiment-*/experiment.json'))
        if not experiments:
            raise ValueError('Не найдены run.json или experiment.json')
        latest_models, latest_pooled, latest_manifest = [], {}, {}
        links = []
        for path in experiments:
            print('Эксперимент: ' + path.parent.name, flush=True)
            target = output / path.parent.name
            build_reports(path.parent, target)
            models = json.loads((target / 'charts.json').read_text())
            pooled = json.loads((target / 'summary.json').read_text())
            if any(m['result']['run']['status'] == 'completed' and m['result']['run']['plan']['scale'] == 1
                   for m in models) or not latest_models:
                latest_models, latest_pooled = models, pooled
                latest_manifest = json.loads(path.read_text())
                for m in latest_models:
                    for key in ('report', 'summary'):
                        m[key] = relative_link(target / m[key], output)
                    for key in ('files', 'svg_files'):
                        m[key] = {name: relative_link(target / href, output) for name, href in m[key].items()}
            links.append((path.parent.name, relative_link(target / 'index.html', output)))
        render_page(latest_models, output, 'Нагрузочное тестирование HTTP API',
                    latest_manifest, latest_pooled, links)


def write_latest_report(source, output):
    """One HTML page, only the latest complete experiment passing the raw-data audit."""
    from audit import audit_experiment, SCENARIOS
    source, output = source.resolve(), output.resolve()
    paths = [source / 'experiment.json'] if (source / 'experiment.json').exists() else list(source.glob('experiment-*/experiment.json'))
    candidates = sorted(((json.loads(p.read_text()), p.parent) for p in paths),
                        key=lambda pair: timestamp(pair[0]['created_utc']), reverse=True)
    rejected = []
    for manifest, folder in candidates:
        try:
            records = [json.loads((folder / name / 'run.json').read_text()) for name in manifest['runs']]
            if (not records or any(r.get('status') != 'completed' or r['plan']['scale'] != 1 for r in records)
                    or {r['plan']['name'] for r in records} != SCENARIOS):
                rejected.append(dict(experiment=folder.name, reason='Короткий, незавершённый или неполный набор сценариев'))
                continue
            audit = audit_experiment(folder)
        except (OSError, ValueError, KeyError) as error:
            rejected.append(dict(experiment=folder.name, reason=str(error)))
            continue
        if audit['passed']:
            break
        rejected.append(audit)
    else:
        raise ValueError('Нет полного эксперимента, прошедшего проверку исходных данных: ' +
                         json.dumps(rejected, ensure_ascii=False))
    if output == source or output == folder or output in folder.parents or folder in output.parents:
        raise ValueError('Для --latest укажите отдельный каталог --output вне исходного эксперимента')
    output.mkdir(parents=True, exist_ok=True)
    models, summaries = [], {}
    for name in manifest['runs']:
        print('Пересчёт отчёта: ' + name, flush=True)
        result, latencies, resources = analyze(folder / name)
        model = chart_model(result, latencies, resources, folder / name, output, name=name)
        model.update(report='#filters', summary='summary.json', svg_files={})
        models.append(model)
        summaries[name] = result
    audit['rejected_newer_experiments'] = rejected
    (output / 'experiment.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    (output / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n')
    (output / 'summary.json').write_text(json.dumps(summaries, ensure_ascii=False, indent=2) + '\n')
    (output / 'charts.json').write_text(json.dumps(models, ensure_ascii=False, allow_nan=False) + '\n')
    render_page(models, output, 'Нагрузочное тестирование HTTP API', manifest,
                links=[('Проверка исходных данных', 'audit.json'), ('Статистика всех прогонов', 'summary.json'),
                       ('Конфигурация эксперимента', 'experiment.json')], audit=audit)
    return audit


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_directory', type=Path, help='Прогон, эксперимент или каталог build/lab04')
    parser.add_argument('--output', type=Path, help='Отдельный каталог отчёта; исходные файлы остаются на месте')
    parser.add_argument('--latest', action='store_true', help='Один HTML: последний полный проверенный эксперимент, все пять сценариев по ≥3 повтора')
    args = parser.parse_args()
    try:
        if args.latest:
            if args.output is None:
                parser.error('--latest требует отдельный каталог --output')
            write_latest_report(args.run_directory, args.output)
        else:
            build_reports(args.run_directory, args.output or args.run_directory)
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f'Не удалось создать отчёт: {error}\n')
    print((args.output or args.run_directory) / 'index.html')
