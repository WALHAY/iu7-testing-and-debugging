"""Validate every lab06 workload/mode and Grafana panel for the CI JUnit gate."""
import argparse
import json
import math
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from run import MODES, workloads


def checks(report):
    results = []

    def add(name, errors):
        results.append(dict(name=name, errors=errors))

    try:
        summary = json.loads((report / 'summary.json').read_text())
        verification = json.loads((report / 'grafana-verification.json').read_text())
        info = json.loads((report / 'grafana-data.json').read_text())
        board = json.loads((report / 'grafana/dashboard.json').read_text())
    except (OSError, ValueError) as failure:
        add('Artifacts', [str(failure)])
        return results

    repeats = summary['repeats']
    expected = {(scenario, mode, repeat) for scenario in workloads.SCENARIOS
                for mode in MODES for repeat in range(1, repeats + 1)}
    actual = Counter((run['scenario'], run['mode'], run['repeat']) for run in summary['runs'])
    errors = []
    if not expected or set(actual) != expected or any(count != 1 for count in actual.values()):
        errors.append('Need each of the five lab04 scenarios in all four modes, once per repeat')
    if summary['status'] != 'completed' or summary.get('errors'):
        errors.append('Experiment or resource report is incomplete')
    if info['experiment'] != summary['experiment']:
        errors.append('Grafana data belongs to a different experiment')
    add('Complete workload matrix', errors)

    for run in summary['runs']:
        errors = []
        traced = run['mode'] in ('tracing', 'tracing-logging')
        components = {'app', 'postgres', 'redis', 'seaweedfs', 'mailpit', 'k6', 'monitor'}
        if traced:
            components.add('collector')
        if run['status'] != 'completed' or not run.get('operations', 0):
            errors.append('No completed measured HTTP workload')
        resources = run.get('resources', {})
        if set(resources) != components:
            errors.append('Missing or unexpected monitored components')
        for component, values in resources.items():
            for field in ('cpu_seconds', 'mean_cpu_percent', 'peak_ram_mib'):
                value = values.get(field)
                if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    errors.append(f'{component}: invalid {field}')
            if values.get('samples', 0) < 2:
                errors.append(f'{component}: insufficient resource samples')
        if run.get('monitor_total', {}).get('errors'):
            errors.append('Resource monitor reported errors')
        if bool(run.get('tracing', {}).get('spans', 0)) != traced:
            errors.append('Trace artifacts do not match the selected mode')
        add(f'{run["scenario"]} / {run["mode"]} / {run["repeat"]}', errors)

    panels = {panel['title'] for panel in board['panels']}
    for scenario in workloads.SCENARIOS:
        samples = verification.get('panel_samples_by_scenario', {}).get(scenario, {})
        errors = []
        if not panels or set(samples) != panels or any(value <= 0 for value in samples.values()):
            errors.append('Every Grafana panel must return data for this workload')
        add(f'Grafana / {scenario}', errors)

    trace_checks = verification.get('trace_checks', {})
    expected_traces = {run['folder'] for run in summary['runs']
                       if run['mode'] in ('tracing', 'tracing-logging')}
    errors = []
    if set(trace_checks) != expected_traces or any(not check.get('spans', 0) for check in trace_checks.values()):
        errors.append('Tempo must return spans for every traced scenario/mode')
    add('Grafana Tempo traces', errors)
    errors = []
    monitoring = verification.get('monitoring_resources', {})
    if set(monitoring) != {'grafana', 'victoriametrics', 'tempo', 'monitor', 'replay-client'}:
        errors.append('Missing monitoring resource measurements')
    for component, values in monitoring.items():
        for field in ('cpu_seconds', 'mean_cpu_percent', 'peak_ram_mib'):
            value = values.get(field)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                errors.append(f'{component}: invalid monitoring {field}')
        if values.get('samples', 0) < 2:
            errors.append(f'{component}: insufficient monitoring samples')
    if verification.get('query_validation') != 'passed':
        errors.append('Grafana query validation did not pass')
    add('Monitoring resources', errors)
    return results


def write_junit(report, output):
    results = checks(report)
    failures = sum(bool(result['errors']) for result in results)
    suite = ET.Element('testsuite', name='lab06.observability', tests=str(len(results)),
                       failures=str(failures), errors='0', skipped='0')
    for result in results:
        case = ET.SubElement(suite, 'testcase', classname='lab06.observability', name=result['name'])
        if result['errors']:
            ET.SubElement(case, 'failure', message='; '.join(result['errors'])).text = '\n'.join(result['errors'])
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(output, encoding='utf-8', xml_declaration=True)
    return int(failures > 0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    raise SystemExit(write_junit(args.report, args.output))
