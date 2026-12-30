"""Convert laboratory artifacts into Grafana's Prometheus and Tempo data sources."""
import gzip
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from results import analyze, timestamp
from tracing import spans


def origin(folder):
    with (folder / 'requests.json').open() as stream:
        for line in stream:
            item = json.loads(line)
            if item.get('type') == 'Point' and item['metric'] == 'scenario_elapsed_seconds':
                return timestamp(item['data']['time']) - item['data']['value']
    raise ValueError('No k6 clock for Grafana time alignment')


def metric(name, labels, value, seconds):
    if not math.isfinite(value):
        raise ValueError('A Grafana metric must be finite')
    encoded = ','.join(f'{key}={json.dumps(str(val), ensure_ascii=False)}' for key,val in sorted(labels.items()))
    return f'{name}{{{encoded}}} {value:.12g} {round(seconds * 1000)}\n'


def quantile(values, fraction):
    ordered = sorted(values)
    point = (len(ordered) - 1) * fraction
    low = math.floor(point)
    return ordered[low] + (ordered[math.ceil(point)] - ordered[low]) * (point - low)


def resource_metrics(rows, labels, start, anchor, duration):
    previous, initial = {}, {}
    for row in sorted(rows, key=lambda r:r['time']):
        component = row['component']
        if component not in initial or row['time'] <= start:
            initial[component] = row['cpu_seconds']
        before = previous.get(component)
        previous[component] = row
        elapsed = row['time'] - start
        if not 0 <= elapsed <= duration:
            continue
        tags = dict(labels, component=component)
        cpu = max(0, row['cpu_seconds'] - initial[component])
        yield metric('lab06_cpu_seconds_total', tags, cpu, anchor + elapsed)
        if before and row['time'] > before['time']:
            percent = max(0, row['cpu_seconds'] - before['cpu_seconds']) / (row['time'] - before['time']) * 100
            yield metric('lab06_cpu_percent', tags, percent, anchor + elapsed)
        key = 'ram_bytes' if 'ram_bytes' in row else 'peak_rss_bytes'
        yield metric('lab06_memory_bytes', dict(tags, memory_metric='working_set' if key == 'ram_bytes' else 'peak_rss'), row[key], anchor + elapsed)


def workload_metrics(folder, labels, start, anchor, duration):
    buckets = defaultdict(list)
    with (folder / 'requests.json').open() as stream:
        for line in stream:
            item = json.loads(line)
            if item.get('type') != 'Point':
                continue
            data = item['data']
            elapsed = timestamp(data['time']) - start
            if not 0 <= elapsed < duration:
                continue
            if item['metric'] == 'vus':
                yield metric('lab06_vus', labels, data['value'], anchor + elapsed)
            if item['metric'] == 'operation_latency':
                bucket = int(elapsed // 2)
                buckets[(bucket, 'all')].append(data)
                buckets[(bucket, data['tags']['operation'])].append(data)
    for (bucket, operation), samples in sorted(buckets.items()):
        width = min(2, duration - bucket * 2)
        moment = anchor + bucket * 2 + width / 2
        tags = dict(labels, operation=operation)
        yield metric('lab06_operations_per_second', tags, len(samples) / width, moment)
        durations = [sample['value'] for sample in samples]
        for fraction in (.50, .95, .99):
            yield metric('lab06_latency_ms', dict(tags, quantile=f'{fraction:.2f}'), quantile(durations, fraction), moment)
        for outcome, name in [('failure', 'lab06_unexpected_failure_ratio'), ('rejected', 'lab06_expected_rejection_ratio')]:
            yield metric(name, tags, sum(s['tags'].get('outcome') == outcome for s in samples)/len(samples), moment)


def export_traces(folder, labels, output, sample_limit=6):
    record = json.loads((folder / 'run.json').read_text())
    minimum = int((record['measurement_start'] + record['plan']['phases'][0]['seconds']) * 1e9)
    chosen, routes, example = set(), set(), None
    for span in spans(folder / 'traces/traces.jsonl'):
        if span.get('kind') == 2 and int(span['startTimeUnixNano']) >= minimum and span['name'] not in routes:
            chosen.add(span['traceId'])
            routes.add(span['name'])
            if 'games' in span['name']:
                example=span['traceId']
            if len(chosen) == sample_limit:
                break
    batch, count = [], 0
    attributes = [dict(key='service.name', value=dict(stringValue='modweave'))]
    attributes += [dict(key='lab06.' + key, value=dict(stringValue=str(value))) for key,value in labels.items()]
    def write():
        if batch:
            payload = dict(resourceSpans=[dict(resource=dict(attributes=attributes), scopeSpans=[dict(scope=dict(name='lab06-artifact-replay'), spans=batch)])])
            output.write(json.dumps(payload, ensure_ascii=False) + '\n')
            batch.clear()
    for span in spans(folder / 'traces/traces.jsonl'):
        if span['traceId'] in chosen:
            batch.append(span)
            count += 1
            if len(batch) >= 128:
                write()
    write()
    return dict(trace_ids=sorted(chosen), spans=count,example_trace_id=example or next(iter(chosen),None))


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace('+00:00','Z')


def dashboard(info):
    datasource = dict(type='prometheus', uid='lab06-metrics')
    selector = 'experiment="$experiment",scenario="$scenario",mode=~"$mode",repeat=~"$repeat"'
    resources = selector + ',component=~"$component"'
    http = selector + ',operation="$operation"'
    panels = []
    def panel(title, expr, unit, description, kind='timeseries', legend='{{mode}} · {{component}} · r{{repeat}}', width=12):
        index = len(panels)
        settings = dict(unit=unit, min=0, thresholds=dict(mode='absolute', steps=[dict(color='green',value=None)]))
        if unit == 'percent':
            settings['thresholds']['steps'] += [dict(color='orange',value=80),dict(color='red',value=100)]
        if unit == 'percentunit':
            settings['max']=1
            settings['thresholds']['steps'] += [dict(color='orange',value=.01),dict(color='red',value=.1)]
        panels.append(dict(id=index+1,title=title,type=kind,description=description,datasource=datasource,
            gridPos=dict(x=(index % 2)*12,y=(index//2)*9,w=width,h=9),
            targets=[dict(refId='A',expr=expr,legendFormat=legend,range=kind=='timeseries',instant=kind!='timeseries')],
            fieldConfig=dict(defaults=settings,overrides=[]),
            options=dict(legend=dict(displayMode='table',placement='bottom',calcs=['lastNotNull','max']),
                         tooltip=dict(mode='multi',sort='desc'),reduceOptions=dict(calcs=['lastNotNull'],fields='',values=False))))
    panel('CPU: доля одного ядра', f'lab06_cpu_percent{{{resources}}}', 'percent', '100% = одно ядро. Начало всех режимов совмещено; исходный UTC сохранён в raw artifacts.')
    panel('Память контейнеров / peak RSS монитора', f'lab06_memory_bytes{{{resources}}}', 'bytes', 'Working set без inactive file cache; для Python monitor используется peak RSS.')
    panel('CPU: накопленное процессорное время', f'lab06_cpu_seconds_total{{{resources}}}', 's', 'Накопленные CPU-секунды после начала нагрузки, включая прогрев.')
    panel('CPU на 1000 операций после прогрева', f'lab06_summary_cpu_per_1000{{{resources}}}', 's', 'Нормирование учитывает различный достигнутый throughput.', 'bargauge')
    panel('Средняя память после прогрева', f'lab06_summary_mean_memory_bytes{{{resources},component!="monitor"}}', 'bytes', 'Средняя sampled RAM; peak RSS не трактуется как средняя память.', 'bargauge')
    panel('Peak память после прогрева', f'lab06_summary_peak_memory_bytes{{{resources}}}', 'bytes', 'Максимальный отсчёт рабочего набора либо peak RSS отдельного монитора.', 'bargauge')
    panel('Скорость HTTP-операций', f'lab06_operations_per_second{{{http}}}', 'ops', 'Двухсекундные окна, включая успешные операции и ожидаемые отказы.', legend='{{mode}} · r{{repeat}}')
    panel('HTTP-задержка: p95', f'lab06_latency_ms{{{http},quantile="0.95"}}', 'ms', 'p95 отдельных двухсекундных окон; перцентили повторов не усредняются.', legend='{{mode}} · r{{repeat}}')
    panel('Неожиданные ошибки HTTP', f'lab06_unexpected_failure_ratio{{{http}}}', 'percentunit', 'Сеть, таймауты и несовпадение ожидаемого ответа. Плановый SLA — не более 1%.', legend='{{mode}} · r{{repeat}}')
    panel('Ожидаемые отказы неправильных запросов', f'lab06_expected_rejection_ratio{{{http}}}', 'percentunit', 'Для soak10 / soak20 ожидаются около 10% / 20% всех операций.', legend='{{mode}} · r{{repeat}}')
    panel('Фактическая нагрузка: активные пользователи', f'lab06_vus{{{selector}}}', 'short', 'Ступени, всплеск и восстановление из общего сценария ЛР4.', legend='{{mode}} · r{{repeat}}')
    panel('CPU сборщика трасс', f'lab06_cpu_percent{{{selector},component="collector"}}', 'percent', 'Collector существует только в режимах tracing и tracing-logging.', legend='{{mode}} · r{{repeat}}')
    panel('Память сборщика трасс', f'lab06_memory_bytes{{{selector},component="collector"}}', 'bytes', 'Working set OpenTelemetry Collector отдельно от JVM приложения.', legend='{{mode}} · r{{repeat}}')
    panel('CPU Collector на 1000 HTTP-операций', f'lab06_summary_cpu_per_1000{{{selector},component="collector"}}', 's', 'Нормированные затраты экспорта трасс после прогрева.', 'bargauge', legend='{{mode}} · r{{repeat}}')
    panel('Мониторинг Grafana / VictoriaMetrics / Tempo: CPU', 'lab06_cpu_percent{experiment="$experiment",scenario="monitoring-replay"}', 'percent', 'Отдельное измерение при импорте артефактов и запросах дашборда, после приложения.', legend='{{component}}')
    panel('Мониторинг Grafana / VictoriaMetrics / Tempo: память', 'lab06_memory_bytes{experiment="$experiment",scenario="monitoring-replay"}', 'bytes', 'Working set каждого сервиса и peak RSS процесса измерения.', legend='{{component}}')
    variables = []
    definitions = [('experiment','Эксперимент',info['experiment'],False),('scenario','Сценарий',info.get('default_scenario','soak'),False),
                   ('mode','Режим','$__all',True),('repeat','Повтор','$__all',True),('component','Компонент','app',True),('operation','HTTP-операция','all',False)]
    for name, label, default, multiple in definitions:
        metric_name = 'lab06_operations_per_second' if name == 'operation' else 'lab06_cpu_percent'
        scope='experiment="$experiment",scenario!="monitoring-replay"'
        if name not in ('experiment','scenario'):
            scope+=',scenario="$scenario"'
        query = f'label_values({metric_name}{{{scope}}}, {name})' if name != 'experiment' else 'label_values(lab06_cpu_percent, experiment)'
        display='All' if default=='$__all' else default
        variables.append(dict(name=name,label=label,type='query',datasource=datasource,query=query,refresh=1,
                              multi=multiple,includeAll=multiple,allValue='.*' if multiple else None,
                              current=dict(text=[display] if multiple else display,value=[default] if multiple else default,selected=True)))
    return dict(uid='modweave-lab06',title='ЛР6 · ModWeave · трассировка и логирование',schemaVersion=41,
                version=1,editable=False,timezone='utc',refresh='',tags=['lab06','opentelemetry'],
                description='Графики построены в Grafana. Все режимы выровнены по началу нагрузки; короткий набор не заменяет полную длительность ЛР4.',
                time={'from':iso(info['anchor']),'to':iso(info['anchor']+info['duration'])},
                templating=dict(list=variables),panels=panels,links=[])


def trace_dashboard(info):
    choices=[]
    for folder,entry in info['traces'].items():
        for identifier in entry['trace_ids']:
            choices.append(dict(text=f'{folder} / {identifier[:10]}',value=identifier,selected=False))
    first=next(entry.get('example_trace_id') or entry['trace_ids'][0] for entry in info['traces'].values() if entry['trace_ids'])
    selected=next(option for option in choices if option['value']==first)
    selected['selected']=True
    datasource=dict(type='tempo',uid='lab06-tempo')
    return dict(uid='modweave-lab06-traces',title='ЛР6 · ModWeave · дерево трасс',schemaVersion=41,
                version=1,editable=False,timezone='utc',tags=['lab06','tempo'],
                time={'from':iso(info['wall_start']-300),'to':'now'},
                templating=dict(list=[dict(name='trace_id',label='Трасса / сценарий / режим',type='custom',
                  query=', '.join(f'{option["text"]} : {option["value"]}' for option in choices),
                  options=choices,current=dict(text=selected['text'],value=first),multi=False,includeAll=False)]),
                panels=[dict(id=1,title='HTTP, JDBC и Redis: дерево вызовов и длительности',type='traces',datasource=datasource,
                             gridPos=dict(x=0,y=0,w=24,h=30),
                             targets=[dict(refId='A',datasource=datasource,queryType='traceql',query='$trace_id')],
                             options=dict(showTraceSummary=True,spanBarType='Duration'),
                             fieldConfig=dict(defaults={},overrides=[]))],links=[])


def export(experiment, output):
    output.mkdir(parents=True,exist_ok=True)
    manifest=json.loads((experiment/'experiment.json').read_text())
    folders=[experiment/name for name in manifest['runs'] if json.loads((experiment/name/'run.json').read_text())['status']=='completed']
    if not folders:
        raise ValueError('No completed runs for Grafana')
    starts={folder:origin(folder) for folder in folders}
    anchor=min(starts.values())
    duration=max(sum(p['seconds'] for p in json.loads((folder/'run.json').read_text())['plan']['phases']) for folder in folders)
    info=dict(experiment=experiment.name,anchor=anchor,duration=duration,wall_start=min(starts.values()),
              wall_end=max(json.loads((folder/'run.json').read_text())['measurement_end'] for folder in folders),traces={})
    scenarios=[json.loads((folder/'run.json').read_text())['scenario'] for folder in folders]
    info['default_scenario']='soak' if 'soak' in scenarios else scenarios[0]
    with gzip.open(output/'metrics.prom.gz','wt',compresslevel=1) as metrics, gzip.open(output/'trace-samples.jsonl.gz','wt',compresslevel=1) as traces:
        for folder in folders:
            record=json.loads((folder/'run.json').read_text())
            labels=dict(experiment=experiment.name,scenario=record['scenario'],mode=record['mode'],repeat=record['repeat'],run=folder.name)
            total=sum(phase['seconds'] for phase in record['plan']['phases'])
            rows=[json.loads(line) for line in (folder/'resources.jsonl').read_text().splitlines()]
            metrics.writelines(resource_metrics(rows,labels,starts[folder],anchor,total))
            metrics.writelines(workload_metrics(folder,labels,starts[folder],anchor,total))
            summary=analyze(folder)
            for component, values in summary['resources'].items():
                tags=dict(labels,component=component)
                for moment in (anchor,anchor+duration):
                    metrics.write(metric('lab06_summary_cpu_per_1000',tags,values['cpu_seconds_per_1000_operations'],moment))
                    if component!='monitor':
                        metrics.write(metric('lab06_summary_mean_memory_bytes',tags,values['mean_ram_mib']*2**20,moment))
                    metrics.write(metric('lab06_summary_peak_memory_bytes',tags,values['peak_ram_mib']*2**20,moment))
            if record['traced']:
                info['traces'][folder.name]=export_traces(folder,labels,traces)
    board=dashboard(info)
    (output/'grafana').mkdir(exist_ok=True)
    (output/'grafana/dashboard.json').write_text(json.dumps(board,ensure_ascii=False,indent=2)+'\n')
    (output/'grafana/traces.json').write_text(json.dumps(trace_dashboard(info),ensure_ascii=False,indent=2)+'\n')
    (output/'grafana-data.json').write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n')
    return info
