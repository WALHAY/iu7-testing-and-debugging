import json
import unittest
from unittest.mock import patch

from grafana import check_traces, trace_panel_query
from grafana_data import dashboard, metric, resource_metrics, trace_dashboard


class GrafanaArtifactsTest(unittest.TestCase):
    def test_metrics_preserve_quoted_labels_without_breaking_the_line_protocol(self):
        line=metric('lab06_example',dict(mode='value"\\\n'),1.5,100)
        self.assertEqual(line,'lab06_example{mode="value\\"\\\\\\n"} 1.5 100000\n')

    def test_modes_are_aligned_on_the_same_time_axis_and_cpu_starts_at_zero(self):
        rows=[dict(component='app',time=t,cpu_seconds=cpu,ram_bytes=100)
              for t,cpu in [(98,20),(100,21),(101,22),(102,23),(110,50)]]
        lines=list(resource_metrics(rows,dict(mode='tracing'),100,1000,2))
        cpu=[line for line in lines if line.startswith('lab06_cpu_seconds_total')]
        self.assertEqual([line.split('} ')[1].strip() for line in cpu],['0 1000000','1 1001000','2 1002000'])
        self.assertFalse(any('1010000' in line for line in lines))

    def test_dashboards_use_grafana_units_variables_and_the_prometheus_data_source(self):
        board=dashboard(dict(experiment='fixture',anchor=1000,duration=40))
        self.assertIn('from',board['time'])
        self.assertTrue(all(p['title'] and p['fieldConfig']['defaults']['unit'] for p in board['panels']))
        self.assertTrue(all(p['datasource']['uid']=='lab06-metrics' for p in board['panels']))
        names={v['name'] for v in board['templating']['list']}
        self.assertTrue({'scenario','mode','component','repeat'}.issubset(names))
        json.dumps(board,allow_nan=False)

    def test_trace_panel_resolves_the_frontend_model_to_a_backend_trace_id_query(self):
        identifier = '1a' * 16
        board = trace_dashboard(dict(wall_start=1000, traces={
            'fixture-tracing': dict(trace_ids=[identifier], example_trace_id=identifier)}))
        target = board['panels'][0]['targets'][0]
        query = trace_panel_query(target, identifier)
        self.assertEqual(target['queryType'], 'traceql')
        self.assertEqual(target['query'], '$trace_id')
        self.assertEqual(query['queryType'], 'traceId')
        self.assertEqual(query['query'], identifier)
        self.assertEqual(query['datasource'], target['datasource'])

    def test_backend_checks_reject_targets_that_the_tempo_frontend_cannot_query(self):
        target = dict(refId='A', queryType='traceId', query='$trace_id')
        with self.assertRaisesRegex(ValueError, 'frontend'):
            trace_panel_query(target, '1a' * 16)
        target['queryType'] = 'traceql'
        with self.assertRaisesRegex(ValueError, 'hexadecimal trace ID'):
            trace_panel_query(target, 'not-a-trace-id')

    def test_trace_checks_reject_a_missing_later_scenario(self):
        info = dict(wall_start=1000, traces={
            'ramp-tracing': dict(trace_ids=['1a' * 16]),
            'soak20-tracing': dict(trace_ids=['2b' * 16])})
        board = trace_dashboard(info)
        responses = [dict(results={'A': dict(frames=[dict(data=dict(values=[['span']]))])}),
                     dict(results={'A': dict(frames=[])})]
        with patch('grafana.request', side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, 'soak20-tracing'):
                check_traces('http://grafana', {}, board, info)


if __name__=='__main__':
    unittest.main()
