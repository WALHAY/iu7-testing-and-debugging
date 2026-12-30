#!/usr/bin/env python3
"""Provision Grafana, replay laboratory artifacts, and verify every resource panel."""
import argparse
import base64
import gzip
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from grafana_data import export, resource_metrics,trace_dashboard
from results import resource_summary
from monitor import own_resources

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / 'observability/grafana/compose.yaml'


def request(url, data=None, headers=None):
    req=urllib.request.Request(url,data=data,headers=headers or {})
    with urllib.request.urlopen(req,timeout=30) as response:
        body=response.read()
        if not body:
            return None
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return body.decode()


def available_port(preferred):
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1',preferred))
        except OSError:
            probe.bind(('127.0.0.1',0))
        return probe.getsockname()[1]


def context(output, project, preferred=None):
    runtime=ROOT/'build/lab06-grafana'/project
    runtime.mkdir(parents=True,exist_ok=True)
    secret_file=runtime/'runtime.json'
    if secret_file.exists():
        settings=json.loads(secret_file.read_text())
        if preferred is not None and preferred!=settings['port']:
            settings['port']=available_port(preferred)
            secret_file.write_text(json.dumps(settings))
    else:
        settings=dict(admin_password=secrets.token_urlsafe(32),port=available_port(3000 if preferred is None else preferred))
        secret_file.write_text(json.dumps(settings))
        secret_file.chmod(0o600)
    env=dict(os.environ,GRAFANA_ADMIN_PASSWORD=settings['admin_password'],
             GRAFANA_PORT=str(settings['port']),LAB06_GRAFANA_REPORT=str(output))
    def compose(*args,check=True):
        return subprocess.run(['docker','compose','-p',project,'-f',str(COMPOSE),*args],
                              env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=check)
    credentials=base64.b64encode(('admin:'+settings['admin_password']).encode()).decode()
    return compose, runtime, settings, dict(Authorization='Basic '+credentials)


def wait(url,headers=None):
    for _ in range(120):
        try:
            return request(url,headers=headers)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f'Grafana monitoring stack did not become ready: {url}')


def substitutions(expr, info):
    values=dict(experiment=info['experiment'],scenario=info.get('default_scenario','soak'),
                mode='.*',repeat='.*',component='app',operation='all')
    for key,value in values.items():
        expr=expr.replace('${'+key+':regex}',value).replace('$'+key,value)
    return expr


def trace_panel_query(target, identifier):
    """Resolve the selected trace using the Grafana 12.3.1 Tempo frontend model."""
    # The frontend dispatches traceql targets, recognizes hexadecimal trace IDs,
    # and changes their backend queryType to traceId. It ignores direct traceId targets.
    if target.get('queryType', 'traceql') != 'traceql':
        raise ValueError('Grafana Tempo frontend requires a traceql panel target')
    resolved = target['query'].replace('$trace_id', identifier)
    if not re.fullmatch(r'[0-9a-fA-F]{32}', resolved):
        raise ValueError('Trace panel must resolve to a 32-character hexadecimal trace ID')
    return dict(target, query=resolved, queryType='traceId', intervalMs=1000, maxDataPoints=2000)


def check_panels(url, headers, board, info, include_monitoring=True):
    results={}
    for panel in board['panels']:
        if not include_monitoring and 'monitoring-replay' in panel['targets'][0]['expr']:
            continue
        target=panel['targets'][0]
        query=dict(target,datasource=dict(uid='lab06-metrics',type='prometheus'),
                   expr=substitutions(target['expr'],info),intervalMs=1000,maxDataPoints=2000)
        body=dict(queries=[query],**{'from':str(round(info['anchor']*1000)),
                                   'to':str(round((info['anchor']+info['duration'])*1000))})
        result=request(url+'/api/ds/query',json.dumps(body).encode(),dict(headers,**{'Content-Type':'application/json'}))
        value=result.get('results',{}).get('A',{})
        if value.get('error'):
            raise RuntimeError(f'Grafana panel {panel["title"]}: {value["error"]}')
        frames=value.get('frames',[])
        count=0
        for frame in frames:
            for index,field in enumerate(frame['schema']['fields']):
                if field['type']=='number':
                    count+=sum(v is not None for v in frame['data']['values'][index])
        if not count:
            raise RuntimeError(f'Grafana panel has no data: {panel["title"]}')
        results[panel['title']]=count
    return results


def check_traces(url, headers, board, info):
    results = {}
    for name, entry in info['traces'].items():
        identifier = entry.get('example_trace_id') or entry['trace_ids'][0]
        query = trace_panel_query(board['panels'][0]['targets'][0], identifier)
        response = request(url+'/api/ds/query', json.dumps(dict(queries=[query], **{
            'from': str(round((info['wall_start']-300)*1000)),
            'to': str(round((time.time()+60)*1000))})).encode(),
            dict(headers, **{'Content-Type': 'application/json'}))
        value = response.get('results', {}).get('A', {})
        if value.get('error'):
            raise RuntimeError(f'Grafana trace {name}: {value["error"]}')
        frames = value.get('frames', [])
        spans = sum(len(frame.get('data', {}).get('values', [[]])[0]) for frame in frames)
        if not spans:
            raise RuntimeError(f'Grafana trace panel has no spans: {name}')
        results[name] = dict(trace_id=identifier, frames=len(frames), spans=spans)
    return results


def import_metrics(endpoint,path):
    request(endpoint+'/api/v1/import/prometheus',path.read_bytes(),
            {'Content-Encoding':'gzip','Content-Type':'text/plain'})
    # Bulk imports must be searchable before Grafana caches its first range query.
    request(endpoint+'/internal/force_flush',b'')
    request(endpoint+'/internal/resetRollupResultCache',b'')


def import_traces(endpoint,path):
    batches=0
    with gzip.open(path,'rt') as stream:
        for line in stream:
            if line.strip():
                request(endpoint+'/v1/traces',line.encode(),{'Content-Type':'application/json'})
                batches+=1
    return batches


def update_links(output,state):
    index=output/'index.html'
    if index.exists():
        text=index.read_text()
        start=text.find('<p id="grafana-links">')
        if start>=0:
            end=text.index('</p>',start)+4
            text=text[:start]+text[end:]
        links=f'<p id="grafana-links"><a href="{state["dashboard_url"]}">Графики в Grafana</a> · <a href="{state["traces_url"]}">Трассы в Grafana Tempo</a></p>'
        index.write_text(text.replace('<body>','<body>'+links,1))
    (output/'traces.html').write_text('<!doctype html><html lang="ru"><meta charset="utf-8"><title>Трассы ЛР6 в Grafana</title><h1>Трассы в Grafana Tempo</h1><p>Дерево вызовов и временная шкала строятся средствами Grafana.</p><a href="'+state['traces_url']+'">Открыть трассы в Grafana</a></html>')


def up(output,ephemeral=False,port=None):
    info=json.loads((output/'grafana-data.json').read_text())
    project='lab06-grafana-ci-'+uuid.uuid4().hex[:8] if ephemeral else 'lab06-grafana'
    compose,runtime,settings,headers=context(output,project,port)
    url=f'http://127.0.0.1:{settings["port"]}'
    ids=[entry['example_trace_id'] for entry in info['traces'].values() if entry.get('example_trace_id')]
    ids+=[identifier for entry in info['traces'].values() for identifier in entry['trace_ids']]
    if not ids:
        raise RuntimeError('No traces to show in Grafana Tempo')
    state=dict(project=project,runtime=str(runtime),grafana_url=url,
               dashboard_url=url+'/d/modweave-lab06',traces_url=url+'/d/modweave-lab06-traces',running=False)
    state_path=output/'grafana-runtime.json'
    state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
    board_path=output/'grafana/dashboard.json'
    board=json.loads(board_path.read_text())
    board['links']=[dict(title='Трассы в Grafana Tempo',type='link',url=state['traces_url'],targetBlank=True)]
    board_path.write_text(json.dumps(board,ensure_ascii=False,indent=2)+'\n')
    trace_board=trace_dashboard(info)
    trace_board['links']=[dict(title='Графики ресурсов',type='link',url=state['dashboard_url'])]
    (output/'grafana/traces.json').write_text(json.dumps(trace_board,ensure_ascii=False,indent=2)+'\n')
    monitor=None
    succeeded=False
    try:
        result=compose('up','-d')
        (runtime/'startup.log').write_text(result.stdout+result.stderr)
        def endpoint(service,container_port):
            return 'http://127.0.0.1:'+compose('port',service,str(container_port)).stdout.strip().rsplit(':',1)[1]
        vm,tempo=endpoint('victoriametrics',8428),endpoint('tempo',4318)
        wait(url+'/api/health',headers)
        for _ in range(60):
            try:
                request(url+'/api/dashboards/uid/modweave-lab06',headers=headers)
                break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError('Grafana dashboard provisioning failed')
        names={name:compose('ps','-q',name).stdout.strip() for name in ('grafana','victoriametrics','tempo')}
        (runtime/'monitor-config.json').write_text(json.dumps(names))
        (runtime/'resources.ready').unlink(missing_ok=True)
        with (runtime/'monitor.log').open('w') as log:
            monitor=subprocess.Popen([sys.executable,str(ROOT/'observability/monitor.py'),
                                      str(runtime/'monitor-config.json'),str(runtime/'resources.jsonl')],stdout=log,stderr=subprocess.STDOUT)
        for _ in range(200):
            if (runtime/'resources.ready').exists():
                break
            if monitor.poll() is not None:
                raise RuntimeError('Grafana resource monitor did not start')
            time.sleep(.1)
        else:
            raise RuntimeError('Grafana resource monitor readiness timeout')
        start=time.time()
        client_rows=[dict(time=start,component='replay-client',**own_resources())]
        import_metrics(vm,output/'metrics.prom.gz')
        batches=import_traces(tempo,output/'trace-samples.jsonl.gz')
        initial=check_panels(url,headers,board,info,False)
        client_rows.append(dict(time=time.time(),component='replay-client',**own_resources()))
        # Include ingestion and ordinary dashboard queries in the separate monitoring measurement.
        while time.time()-start<25:
            request(vm+'/api/v1/query?'+urllib.parse.urlencode(dict(query='count(lab06_cpu_percent)',time=info['anchor']+info['duration'])))
            client_rows.append(dict(time=time.time(),component='replay-client',**own_resources()))
            time.sleep(1)
        time.sleep(1)
        end=time.time()
        client_rows.append(dict(time=end,component='replay-client',**own_resources()))
        monitor.terminate()
        monitor.wait(timeout=20)
        if monitor.returncode:
            raise RuntimeError('Grafana resource measurements failed')
        monitor=None
        rows=[json.loads(line) for line in (runtime/'resources.jsonl').read_text().splitlines()]
        rows+=client_rows
        grouped={name:[r for r in rows if r['component']==name] for name in (*names,'monitor','replay-client')}
        stats={name:resource_summary(samples,start,end-1) for name,samples in grouped.items()}
        labels=dict(experiment=info['experiment'],scenario='monitoring-replay',mode='monitoring',repeat='1',run='grafana-artifact-replay')
        replay=output/'monitoring-metrics.prom.gz'
        with gzip.open(replay,'wt') as stream:
            stream.writelines(resource_metrics(rows,labels,start,info['anchor'],info['duration']))
        import_metrics(vm,replay)
        time.sleep(2)
        summary=json.loads((output/'summary.json').read_text())
        scenarios=sorted({run['scenario'] for run in summary['runs']})
        panels_by_scenario={scenario:check_panels(url,headers,board,dict(info,default_scenario=scenario))
                            for scenario in scenarios}
        panels=panels_by_scenario[info.get('default_scenario','soak')]
        trace=request(url+'/api/datasources/proxy/uid/lab06-tempo/api/traces/'+ids[0],headers=dict(headers,Accept='application/json'))
        if not trace:
            raise RuntimeError('Grafana Tempo returned an empty trace')
        trace_checks=check_traces(url,headers,trace_board,info)
        verification=dict(panel_samples=panels,trace_batches=batches,trace_id=ids[0],monitoring_resources=stats,
                          measurement_seconds=end-1-start,query_validation='passed',ephemeral=ephemeral,
                          trace_panel_frames=next(iter(trace_checks.values()))['frames'],
                          panel_samples_by_scenario=panels_by_scenario,trace_checks=trace_checks)
        (output/'grafana-verification.json').write_text(json.dumps(verification,ensure_ascii=False,indent=2)+'\n')
        state['running']=True
        succeeded=True
        update_links(output,state)
        print(state['dashboard_url'],flush=True)
        print(f'Grafana: {len(panels)} panels with data; Tempo trace verified.',flush=True)
    finally:
        if monitor:
            monitor.terminate()
            monitor.wait(timeout=20)
        state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
        if ephemeral or not succeeded:
            compose('down','--volumes','--remove-orphans',check=False)
            state['running']=False
            state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
    return state


def down(output):
    state=json.loads((output/'grafana-runtime.json').read_text())
    compose,_,_,_=context(output,state['project'])
    compose('down','--volumes','--remove-orphans')
    state['running']=False
    (output/'grafana-runtime.json').write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    create=commands.add_parser('export')
    create.add_argument('experiment',type=Path)
    create.add_argument('--output',type=Path,default=ROOT/'docs/lab06')
    launch=commands.add_parser('up')
    launch.add_argument('report',type=Path,nargs='?',default=ROOT/'docs/lab06')
    launch.add_argument('--ephemeral',action='store_true')
    launch.add_argument('--port',type=int)
    stop=commands.add_parser('down')
    stop.add_argument('report',type=Path,nargs='?',default=ROOT/'docs/lab06')
    args=parser.parse_args()
    if args.command=='export':
        export(args.experiment.resolve(),args.output.resolve())
    elif args.command=='up':
        up(args.report.resolve(),args.ephemeral,args.port)
    else:
        down(args.report.resolve())


if __name__=='__main__':
    main()
