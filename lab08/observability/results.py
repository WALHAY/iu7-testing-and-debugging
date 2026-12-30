"""Create comparison tables and link trace visualization to Grafana."""
import argparse
import html
import json
import re
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path



def timestamp(value):
    # k6 emits nanoseconds; Python 3.9 accepts only 3 or 6 fractional digits.
    value = re.sub(r'\.(\d+)', lambda match: '.' + (match[1] + '000000')[:6], value)
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def interpolate(rows, boundary):
    before = [r for r in rows if r['time'] <= boundary]
    after = [r for r in rows if r['time'] >= boundary]
    if not before or not after:
        raise ValueError('Resource samples do not bracket the measured interval')
    left, right = before[-1], after[0]
    if left['time'] == right['time']:
        return left['cpu_seconds']
    fraction = (boundary - left['time']) / (right['time'] - left['time'])
    return left['cpu_seconds'] + fraction * (right['cpu_seconds'] - left['cpu_seconds'])


def resource_summary(rows, start, end):
    if end <= start:
        raise ValueError('Measurement end must be after its start')
    rows = sorted(rows, key=lambda row: row['time'])
    selected = [row for row in rows if start <= row['time'] <= end]
    if len(selected) < 2:
        raise ValueError('Need at least two resource samples during the measured interval')
    before = [row for row in rows if row['time'] <= start]
    after = [row for row in rows if row['time'] >= end]
    if not before or not after:
        raise ValueError('Resource samples do not bracket the measured interval')
    bracketed = [row for row in rows if before[-1]['time'] <= row['time'] <= after[0]['time']]
    if any(right['cpu_seconds'] < left['cpu_seconds'] for left, right in zip(bracketed, bracketed[1:])):
        raise ValueError('CPU counter reset during measurement')
    cpu = interpolate(rows, end) - interpolate(rows, start)
    memory_key = 'ram_bytes' if 'ram_bytes' in selected[0] else 'peak_rss_bytes'
    return dict(cpu_seconds=cpu, mean_cpu_percent=100 * cpu / (end - start),
                mean_ram_mib=statistics.mean(r[memory_key] for r in selected) / 2**20 if memory_key == 'ram_bytes' else None,
                peak_ram_mib=max(r[memory_key] for r in selected) / 2**20,
                samples=len(selected), memory_metric='cgroup_working_set' if memory_key == 'ram_bytes' else 'process_peak_rss')


def analyze(folder):
    record = json.loads((folder / 'run.json').read_text())
    if record['status'] != 'completed':
        return dict(**record, resources={}, quality='failed')
    durations, failures, origin, expected = [], 0, None, 0
    warmup = record['plan']['phases'][0]['seconds']
    total = sum(phase['seconds'] for phase in record['plan']['phases'])
    with (folder / 'requests.json').open() as stream:
        for line in stream:
            point = json.loads(line)
            if point.get('type') != 'Point':
                continue
            data = point['data']
            if origin is None and point['metric'] == 'scenario_elapsed_seconds':
                origin = timestamp(data['time']) - data['value']
            if point['metric'] == 'operation_latency':
                # The first clock is emitted before any operation by the shared k6 scenario.
                if origin is None:
                    raise ValueError('Missing k6 clock before HTTP operations')
                elapsed = timestamp(data['time']) - origin
                if warmup <= elapsed < total:
                    durations.append(data['value'])
                    outcome = data.get('tags', {}).get('outcome')
                    failures += outcome == 'failure'
                    expected += outcome == 'rejected'
    if origin is None or not durations:
        raise ValueError('No measured HTTP operations')
    rows = defaultdict(list)
    for line in (folder / 'resources.jsonl').read_text().splitlines():
        row = json.loads(line)
        rows[row['component']].append(row)
    resources = {name:resource_summary(sorted(values, key=lambda r:r['time']), origin + warmup, origin + total)
                 for name, values in rows.items()}
    monitor = json.loads((folder / 'resources.summary.json').read_text())
    if monitor['errors']:
        raise ValueError('Resource monitor reported errors')
    ordered = sorted(durations)
    p95 = ordered[round((len(ordered) - 1) * .95)]
    for values in resources.values():
        values['cpu_seconds_per_1000_operations'] = values['cpu_seconds'] / len(durations) * 1000
    return dict(scenario=record['scenario'], mode=record['mode'], repeat=record['repeat'],
                folder=folder.name, status=record['status'], quality='short' if record['plan']['scale'] != 1 else 'full',
                measured_seconds=total - warmup, operations=len(durations), failures=failures,
                expected_rejections=expected, unexpected_failure_rate=failures / len(durations),
                expected_rejection_rate=expected / len(durations), operations_per_second=len(durations)/(total-warmup),
                p95_ms=p95, resources=resources, tracing=record.get('tracing', {}),
                log_bytes=(folder / 'app.log').stat().st_size,
                trace_bytes=(folder / 'traces/traces.jsonl.gz').stat().st_size if record['traced'] else 0,
                monitor_total=monitor, plan=record['plan'])


STYLE = '''body{font:15px system-ui,sans-serif;max-width:1200px;margin:35px auto;padding:0 20px;color:#17202a;background:#f8fafc}h1{font-size:28px}h2{margin-top:32px}table{border-collapse:collapse;width:100%;background:white;margin:18px 0}th,td{padding:9px;border:1px solid #d8dee7;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#eaf0f7}a{color:#075ea8}.note{background:#fff4d6;padding:16px;border-left:4px solid #d48c00}select{padding:8px;max-width:100%}.bar{height:12px;background:#2563eb;border-radius:2px}.error{background:#dc2626}code{overflow-wrap:anywhere}'''


def page(title, body):
    return f'<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{html.escape(title)}</title><style>{STYLE}</style><body>{body}</body></html>'


def write_report(experiment, output):
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((experiment / 'experiment.json').read_text())
    runs, errors = [], []
    for name in manifest['runs']:
        folder = experiment / name
        try:
            runs.append(analyze(folder))
        except (OSError, ValueError, KeyError) as failure:
            errors.append(dict(folder=name, error=str(failure)))
    report_status = 'failed' if errors or any(r['status'] != 'completed' for r in runs) else manifest['status']
    summary = dict(experiment=experiment.name, status=report_status, scale=manifest['scale'],
                   repeats=manifest['repeats'], cpu_isolation=manifest['cpu_isolation'], runs=runs, errors=errors,
                   agent_sha256=manifest['agent_sha256'], images=manifest.get('images', {}),
                   source_sha256=manifest['source_sha256'])
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    body = '<h1>ЛР №6: ресурсы трассировки и логирования ModWeave</h1>'
    body += f'<p>Эксперимент <code>{html.escape(experiment.name)}</code>. Состояние: {report_status}. Повторов: {manifest["repeats"]}. Изоляция CPU: {manifest["cpu_isolation"]}.</p>'
    if manifest['scale'] != 1:
        body += '<p class="note">Короткий эксперимент с сокращёнными фазами. Значения показывают измеренные ресурсы этого запуска; они не заменяют длительное испытание ЛР №4 и не доказывают статистически значимые накладные расходы.</p>'
    body += '<p>Во всех режимах одна версия приложения, БД и нагрузки. Прогрев и завершение исключены. CPU — разность накопленных cgroup CPU-секунд; 100% означает одно ядро. RAM — рабочий набор контейнера без inactive file cache. Для мониторинга показан peak RSS отдельного Python-процесса. CPU на 1000 операций позволяет учитывать разную достигнутую пропускную способность.</p><p><a href="traces.html">Просмотр трасс</a> · <a href="summary.json">Машинная сводка</a></p>'
    body += '<p>plain и tracing используют штатное логирование приложения. logging и tracing-logging дополнительно включают DEBUG для Spring Web. Трассировка включена в tracing и tracing-logging. В нагрузке ЛР №4 первый запрос заменён refresh после настоящего входа с двумя факторами до измерений; пять остальных действий и доли неправильных запросов сохранены.</p>'
    completed = [r for r in runs if r['status'] == 'completed']
    for scenario in dict.fromkeys(r['scenario'] for r in completed):
        body += f'<h2>{html.escape(scenario)}</h2><table><thead><tr><th>Режим / повтор</th><th>Операции</th><th>ops/s</th><th>p95, ms</th><th>Ошибки</th><th>Ожидаемые отказы</th><th>Spans</th><th>Логи, MiB</th></tr></thead><tbody>'
        selected = sorted([r for r in completed if r['scenario'] == scenario], key=lambda r:(r['repeat'], r['mode']))
        for r in selected:
            body += f'<tr><td>{r["mode"]} / {r["repeat"]}</td><td>{r["operations"]}</td><td>{r["operations_per_second"]:.1f}</td><td>{r["p95_ms"]:.2f}</td><td>{r["unexpected_failure_rate"]:.2%}</td><td>{r["expected_rejection_rate"]:.2%}</td><td>{r["tracing"].get("spans",0)}</td><td>{r["log_bytes"]/2**20:.2f}</td></tr>'
        body += '</tbody></table><table><thead><tr><th>Режим / компонент</th><th>CPU, s</th><th>CPU, %</th><th>CPU s / 1000 ops</th><th>RAM сред., MiB</th><th>RAM peak, MiB</th><th>Δ CPU s / 1000 ops</th></tr></thead><tbody>'
        for r in selected:
            baseline = next((b for b in selected if b['mode'] == 'plain' and b['repeat'] == r['repeat']), None)
            for component, resource in r['resources'].items():
                original = baseline['resources'].get(component) if baseline else None
                delta = resource['cpu_seconds_per_1000_operations'] - original['cpu_seconds_per_1000_operations'] if original else None
                delta_text = f'{delta:+.3f}' if delta is not None else '—'
                mean_ram = f'{resource["mean_ram_mib"]:.1f}' if component != 'monitor' else '— (peak RSS)'
                body += f'<tr><td>{r["mode"]} / {component} / {r["repeat"]}</td><td>{resource["cpu_seconds"]:.3f}</td><td>{resource["mean_cpu_percent"]:.2f}</td><td>{resource["cpu_seconds_per_1000_operations"]:.3f}</td><td>{mean_ram}</td><td>{resource["peak_ram_mib"]:.1f}</td><td>{delta_text}</td></tr>'
        body += '</tbody></table>'
        body += '<table><thead><tr><th>Сравнение / повтор</th><th>Δ CPU приложения s / 1000 ops</th><th>Δ RAM приложения, MiB</th><th>CPU Collector s / 1000 ops</th><th>Peak RAM Collector, MiB</th></tr></thead><tbody>'
        pairs = [('tracing','plain'), ('logging','plain'), ('tracing-logging','logging'), ('tracing-logging','tracing')]
        for repeat in sorted({r['repeat'] for r in selected}):
            by_mode = {r['mode']:r for r in selected if r['repeat'] == repeat}
            for current, original in pairs:
                if current not in by_mode or original not in by_mode:
                    continue
                a, b = by_mode[current]['resources'], by_mode[original]['resources']
                cpu = a['app']['cpu_seconds_per_1000_operations'] - b['app']['cpu_seconds_per_1000_operations']
                ram = a['app']['mean_ram_mib'] - b['app']['mean_ram_mib']
                collector_cpu = f'{a["collector"]["cpu_seconds_per_1000_operations"]:.3f}' if 'collector' in a and 'collector' not in b else '—'
                collector_ram = f'{a["collector"]["peak_ram_mib"]:.1f}' if 'collector' in a and 'collector' not in b else '—'
                body += f'<tr><td>{current} − {original} / {repeat}</td><td>{cpu:+.3f}</td><td>{ram:+.1f}</td><td>{collector_cpu}</td><td>{collector_ram}</td></tr>'
        body += '</tbody></table>'
    if errors or any(r['status'] != 'completed' for r in runs):
        body += '<h2>Незавершённые проверки</h2><pre>' + html.escape(json.dumps(errors + [r for r in runs if r['status'] != 'completed'], ensure_ascii=False, indent=2)) + '</pre>'
    body += '<p>RAM не вычитается для получения размера агента: сравниваются полные JVM при одинаковом Xmx. Издержки Docker daemon и виртуальной машины отдельно не измеряются. Ресурсы collector входят только в режимы с трассировкой; process monitor измерен во всех режимах. Объём логов и spans включает запуск и остановку, таблица CPU/RAM относится только к нагрузке после прогрева.</p>'
    (output / 'index.html').write_text(page('Ресурсы ЛР6', body))
    (output / 'traces.html').write_text(page('Трассы в Grafana Tempo', '<h1>Трассы в Grafana Tempo</h1><p>Дерево вызовов и временная шкала строятся в Grafana. Запустите <code>python3 observability/grafana.py up docs/lab06</code>.</p>'))
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment', type=Path)
    parser.add_argument('--output', type=Path, default=Path('docs/lab06'))
    args = parser.parse_args()
    write_report(args.experiment.resolve(), args.output.resolve())
