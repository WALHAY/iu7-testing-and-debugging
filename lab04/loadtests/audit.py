"""Validate saved measurements against independent k6 counters and Docker samples."""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

SCENARIOS = {'ramp', 'stress', 'soak', 'soak10', 'soak20'}
COMPONENTS = {'app', 'postgres', 'redis', 'seaweedfs', 'k6'}


def read(path):
    return json.loads(path.read_text())


def timestamp(value):
    # k6 writes nanoseconds; Python 3.9 accepts only millisecond/microsecond ISO fractions.
    value = re.sub(r'\.(\d+)', lambda m: '.' + (m[1] + '000000')[:6], value)
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def audit_run(folder):
    record = read(folder / 'run.json')
    plan = record['plan']
    errors = []
    def check(condition, message):
        if not condition:
            errors.append(message)
    check(record.get('status') == 'completed' and plan.get('scale') == 1,
          'Нужен полный завершённый прогон')
    check(record.get('k6_exit_code') == 0, 'k6 завершился с ошибкой или без кода выхода')
    check(record.get('monitor_errors') == [], 'Ошибки мониторинга')
    check(record.get('cleanup_errors') == [], 'Ошибки очистки')
    phases = {p['name'] for p in plan['phases']} | {'grace'}
    counts, outcomes, statuses = Counter(), Counter(), Counter()
    values, clocks, vu_points = [], [], []
    steady_total = steady_invalid = invalid_tags = 0
    digest = hashlib.sha256()
    with (folder / 'requests.json').open('rb') as stream:
        for line in stream:
            digest.update(line)
            item = json.loads(line)
            if item.get('type') != 'Point':
                continue
            metric, data = item['metric'], item['data']
            counts[metric] += 1
            value, tags = data['value'], data.get('tags', {})
            if metric == 'operation_latency':
                values.append(value)
                outcomes[tags.get('outcome')] += 1
                invalid_tags += int(not (math.isfinite(value) and value >= 0
                    and tags.get('phase') in phases
                    and tags.get('invalid') in ('true', 'false')
                    and tags.get('outcome') in ('success', 'failure', 'rejected')
                    and tags.get('operation') in ('login', 'games', 'mods', 'detail', 'versions', 'profile')
                    and (tags.get('outcome') != 'rejected' or tags.get('invalid') == 'true')
                    and (tags.get('outcome') != 'success' or tags.get('invalid') == 'false')))
                if tags.get('phase') == 'steady':
                    steady_total += 1
                    steady_invalid += tags.get('invalid') == 'true'
            elif metric == 'http_reqs':
                statuses[tags.get('status')] += value
            elif metric in ('scenario_elapsed_seconds', 'vus'):
                when = timestamp(data['time'])
                (clocks if metric == 'scenario_elapsed_seconds' else vu_points).append((when, value))
    check(invalid_tags == 0, f'Некорректных значений/меток: {invalid_tags}')
    check(bool(values) and bool(clocks), 'Нет операций или часов сценария')
    if not values or not clocks:
        return dict(name=folder.name, errors=errors, passed=False)
    summary = read(folder / 'k6-summary.json')
    metrics = summary['metrics']
    count = len(values)
    for key in ('operations', 'http_reqs'):
        check(count == counts[key] == metrics[key]['values']['count'],
              f'Число operation_latency не совпало с {key}')
    check(count == counts['unexpected_failure'] == counts['checks'], 'Потеряны проверки исхода HTTP')
    check(outcomes['failure'] == metrics['unexpected_failure']['values']['passes']
          == metrics['checks']['values']['fails'], 'Не совпали счётчики неожиданных отказов')
    check(outcomes['rejected'] == metrics.get('expected_rejections', {}).get('values', {}).get('count', 0),
          'Не совпали ожидаемые отказы')
    values.sort()
    for label, q in [('med', .5), ('p(75)', .75), ('p(90)', .9), ('p(95)', .95), ('p(99)', .99)]:
        rank = (count - 1) * q
        value = values[math.floor(rank)] + (values[math.ceil(rank)] - values[math.floor(rank)]) * (rank % 1)
        check(math.isclose(value, metrics['operation_latency']['values'][label], abs_tol=1e-6),
              f'Перцентиль {label} не совпал с итогом k6')
    origin = clocks[0][0] - clocks[0][1]
    duration = sum(p['seconds'] for p in plan['phases'])
    clock_drift = max(abs(t - v - origin) for t, v in clocks)
    check(clock_drift < 1, 'Рассинхронизация часов более секунды')
    check(duration <= summary['state']['testRunDurationMs'] / 1000 <= duration + 15,
          'Фактическая длительность не соответствует плану')
    check(max((t - origin for t, _ in vu_points), default=0) >= duration - 2,
          'Временная шкала k6 обрывается до конца плана')
    actual_invalid = steady_invalid / steady_total if steady_total else None
    if actual_invalid is not None:
        check(abs(actual_invalid - plan['error_percent'] / 100) < .005,
              'Фактическая доля ошибочных операций отличается более чем на 0,5 п.п.')
    rows = defaultdict(list)
    with (folder / 'resources.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            rows[row['component']].append(row)
    check(set(rows) == COMPONENTS, 'Нет мониторинга одного из пяти компонентов')
    resources = {}
    teardown_resets = []
    for component, samples in rows.items():
        gaps = [b['time'] - a['time'] for a, b in zip(samples, samples[1:])]
        check(len(samples) > 2 and bool(gaps) and min(gaps) > 0 and max(gaps) < 15,
              f'{component}: разрыв мониторинга или нарушен порядок времени')
        check(samples[0]['time'] - origin < 10 and samples[-1]['time'] - origin > duration - 10,
              f'{component}: мониторинг не покрывает сценарий')
        bad_samples = 0
        for row in samples:
            bad_samples += any(not math.isfinite(v) or v < 0 for k, v in row.items() if k != 'component')
        for a, b in zip(samples, samples[1:]):
            for direction in ('read', 'write'):
                key = f'disk_{direction}_bytes'
                rate = (b[key] - a[key]) / (b['time'] - a['time'])
                if rate < 0:
                    if b['time'] - origin >= duration:
                        teardown_resets.append(dict(component=component, seconds=b['time'] - origin, counter=key))
                    else:
                        bad_samples += 1
                bad_samples += not math.isclose(max(0, rate), b[key + '_per_second'], abs_tol=1e-6)
        check(not bad_samples, f'{component}: некорректные значения ресурсов/скорости I/O')
        resources[component] = dict(samples=len(samples), max_gap_seconds=max(gaps, default=None),
                                    first_seconds=samples[0]['time'] - origin,
                                    last_seconds=samples[-1]['time'] - origin)
    return dict(name=folder.name, passed=not errors, errors=errors, requests=count,
                raw_sha256=digest.hexdigest(), outcomes=dict(outcomes), http_statuses=dict(statuses),
                clock_drift_seconds=clock_drift, steady_invalid_fraction=actual_invalid,
                resources=resources, teardown_counter_resets=teardown_resets)


def audit_experiment(folder):
    manifest = read(folder / 'experiment.json')
    errors, results, records = [], [], []
    for name in manifest['runs']:
        print('Проверка исходных данных: ' + name, flush=True)
        try:
            records.append(read(folder / name / 'run.json'))
            results.append(audit_run(folder / name))
        except (OSError, ValueError, KeyError, TypeError) as error:
            results.append(dict(name=name, passed=False, errors=[str(error)]))
    counts = Counter(r['plan']['name'] for r in records)
    if set(counts) != SCENARIOS or any(n < 3 for n in counts.values()):
        errors.append('Нужны все пять сценариев минимум по три полных повтора')
    limits, image_ids, identities, plans = {}, defaultdict(set), set(), {}
    for record in records:
        identity = (record['plan']['name'], record.get('repetition'))
        if identity in identities:
            errors.append('Повтор учтён дважды')
        identities.add(identity)
        scenario = record['plan']['name']
        if plans.setdefault(scenario, record['plan']) != record['plan']:
            errors.append('Разные планы повторов: ' + scenario)
        containers = record.get('containers', {})
        if set(containers) != COMPONENTS:
            errors.append('Неполная конфигурация контейнеров')
        for component, config in containers.items():
            if limits.setdefault(component, config['limits']) != config['limits']:
                errors.append('Разные лимиты: ' + component)
            image_ids[component].add(config['image_id'])
        cpus = [c['limits']['CpusetCpus'] for c in containers.values()]
        if len(set(cpus)) != len(cpus):
            errors.append('Совпадают CPU контейнеров')
    if any(len(ids) != len(records) for ids in image_ids.values()):
        errors.append('Образы не уникальны для каждого прогона')
    snapshot = folder / 'scenarios.js'
    if hashlib.sha256(snapshot.read_bytes()).hexdigest() != manifest['source_sha256']['loadtests/scenarios.js']:
        errors.append('Снимок сценария не соответствует хешу эксперимента')
    return dict(experiment=folder.name, passed=not errors and bool(results) and all(r['passed'] for r in results),
                errors=errors, runs=results, scenario_counts=dict(counts),
                limitations=['Docker на macOS: разделение физических ядер из п. 12 не подтверждено.',
                             'docker stats: округлённые отсчёты, ожидание 2 с плюс время команды; короткие пики между отсчётами не видны.',
                             'Задержка HTTP не включает установление соединения и ожидание свободного соединения.'])


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit_experiment(args.experiment)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    raise SystemExit(0 if result['passed'] else 1)
