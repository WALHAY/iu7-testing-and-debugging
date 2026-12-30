#!/usr/bin/env python3
"""Publish the saved Lab 8 runs into a single Lab 6-style interactive Grafana dashboard."""

import argparse
import csv
import gzip
import json
import shutil
import time
import urllib.parse
from collections import defaultdict
from pathlib import Path

from measure import ROOT, lab08_load, save, summarize
from grafana import context, import_metrics, request, wait
from grafana_data import iso, metric, resource_metrics, workload_metrics
from report import summary as latency_summary

UID = "modweave-lab08"
PROFILES = {
    "soak": ("Фиксированная нагрузка", "Карточка Sodium", "steady"),
}
PHASES = {
    "steady": "Плато",
}
DATASOURCE = dict(type="prometheus", uid="lab06-metrics")


def operation_summaries(requests_path, workload):
    seconds = {
        phase["name"]: phase["seconds"]
        for phase in workload["phases"]
        if phase["name"] in PHASES
    }
    by_phase = {phase: defaultdict(list) for phase in seconds}
    with requests_path.open(encoding="utf-8") as stream:
        for line in stream:
            item = json.loads(line)
            if item.get("type") == "Point" and item.get("metric") == "operation_latency":
                point = item["data"]
                phase = point["tags"].get("phase")
                if phase in by_phase:
                    by_phase[phase]["all"].append(point)
                    by_phase[phase][point["tags"]["operation"]].append(point)
    results = {}
    for phase, operations in by_phase.items():
        results[phase] = {
            operation: dict(
                latency_ms=latency_summary([p["value"] for p in points]),
                requests=len(points),
                unexpected_failures=sum(p["tags"].get("outcome") == "failure" for p in points),
                requests_per_second=round(len(points) / seconds[phase], 3),
            )
            for operation, points in sorted(operations.items())
            if points
        }
    return results


def switcher_html(steady_vus):
    base = f"/d/{UID}"
    common_comp = "var-component=app&var-component=modrinth-mock&var-component=postgres"
    common_q = "var-quantile=0.50&var-quantile=0.95&var-quantile=0.99"
    common_op = "var-operation=all&var-operation=modrinth"
    routes_op = (
        "var-operation=modrinth&var-operation=detail&var-operation=mods"
        "&var-operation=games&var-operation=versions&var-operation=profile&var-operation=refresh"
    )
    return f"""<style>
.lab08-nav {{
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 10px 18px; padding: 6px 10px; border-radius: 10px;
  background: rgba(128, 138, 160, 0.08); border: 1px solid rgba(128, 138, 160, 0.22);
  font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}}
.lab08-group {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }}
.lab08-label {{
  font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
  opacity: 0.72; margin-right: 4px;
}}
.lab08-btn {{
  display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px;
  border-radius: 7px; font-size: 12.5px; font-weight: 600; text-decoration: none !important;
  color: inherit !important; background: rgba(128, 138, 160, 0.12);
  border: 1px solid rgba(128, 138, 160, 0.25); transition: all 0.14s ease;
}}
.lab08-btn:hover {{
  background: rgba(59, 130, 246, 0.18); border-color: rgba(59, 130, 246, 0.55);
}}
.lab08-badge {{
  display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px;
  border-radius: 7px; font-size: 12.5px; font-weight: 600;
  background: #2563eb; color: #ffffff !important; border: 1px solid #3b82f6;
  box-shadow: 0 2px 10px rgba(37, 99, 235, 0.35);
}}
.lab08-nav[data-op="modrinth"] .b-op-mod,
.lab08-nav[data-op="all,modrinth"] .b-op-pair,
.lab08-nav[data-op="modrinth,all"] .b-op-pair,
.lab08-nav[data-op*="games"] .b-op-routes {{
  background: rgba(16, 185, 129, 0.22); border-color: #10b981;
}}
.lab08-nav[data-comp="app,modrinth-mock,postgres"] .b-comp-core,
.lab08-nav[data-comp*="seaweedfs"] .b-comp-all {{
  background: rgba(6, 182, 212, 0.22); border-color: #06b6d4;
}}
</style>
<div class="lab08-nav" data-op="${{operation:csv}}" data-comp="${{component:csv}}">
  <div class="lab08-group">
    <span class="lab08-label">Профиль ЛР8</span>
    <span class="lab08-badge">Фиксированная нагрузка · Soak ({steady_vus} VU · WireMock)</span>
  </div>
  <div class="lab08-group">
    <span class="lab08-label">Срезы</span>
    <a class="lab08-btn b-op-pair" href="{base}?{common_op}&{common_comp}&{common_q}">Интеграция vs Все запросы</a>
    <a class="lab08-btn b-op-mod" href="{base}?var-operation=modrinth&var-component=app&var-component=modrinth-mock&{common_q}">Только интеграция Modrinth</a>
    <a class="lab08-btn b-op-routes" href="{base}?{routes_op}&{common_comp}&var-quantile=0.95">По HTTP-маршрутам</a>
    <a class="lab08-btn b-comp-core" href="{base}?${{operation:queryparam}}&{common_comp}&${{quantile:queryparam}}">Основные контейнеры</a>
    <a class="lab08-btn b-comp-all" href="{base}?${{operation:queryparam}}&var-component=$__all&${{quantile:queryparam}}">Все 7 контейнеров</a>
  </div>
</div>"""


def thresholds_for(unit, stat_errors=False):
    if stat_errors:
        return dict(
            mode="absolute",
            steps=[
                dict(color="green", value=None),
                dict(color="orange", value=0.000001),
                dict(color="red", value=0.01),
            ],
        )
    steps = [dict(color="green", value=None)]
    if unit == "percent":
        steps += [dict(color="orange", value=80), dict(color="red", value=100)]
    elif unit == "percentunit":
        steps += [dict(color="orange", value=0.005), dict(color="red", value=0.01)]
    elif unit == "ms":
        steps += [dict(color="orange", value=500), dict(color="red", value=1000)]
    return dict(mode="absolute", steps=steps)


def sla_override(series_name):
    return dict(
        matcher=dict(id="byName", options=series_name),
        properties=[
            dict(id="color", value=dict(mode="fixed", fixedColor="#ef4444")),
            dict(id="custom.lineStyle", value=dict(fill="dash", dash=[8, 6])),
            dict(id="custom.lineWidth", value=2),
            dict(id="custom.fillOpacity", value=0),
            dict(id="custom.gradientMode", value="none"),
        ],
    )


def timeseries_panel(
    panel_id,
    pos,
    title,
    unit,
    queries,
    description,
    step=False,
    threshold_mode="off",
    overrides=None,
    max_val=None,
):
    defaults = dict(
        unit=unit,
        min=0,
        thresholds=thresholds_for(unit),
        custom=dict(
            lineWidth=2,
            fillOpacity=14,
            gradientMode="opacity",
            showPoints="never",
            spanNulls=False,
            lineInterpolation="stepAfter" if step else "smooth",
            thresholdsStyle=dict(mode=threshold_mode),
        ),
    )
    if max_val is not None:
        defaults["max"] = max_val
    options = dict(
        legend=dict(
            displayMode="table",
            placement="bottom",
            showLegend=True,
            calcs=["mean", "lastNotNull", "max"],
        ),
        tooltip=dict(mode="multi", sort="desc"),
    )
    return dict(
        id=panel_id,
        title=title,
        type="timeseries",
        datasource=DATASOURCE,
        description=description,
        gridPos=pos,
        fieldConfig=dict(defaults=defaults, overrides=overrides or []),
        options=options,
        targets=[
            dict(refId=chr(ord("A") + n), expr=expr, legendFormat=legend, range=True, instant=False)
            for n, (expr, legend) in enumerate(queries)
        ],
    )


def bargauge_panel(panel_id, pos, title, unit, expr, legend, description):
    defaults = dict(unit=unit, min=0, thresholds=thresholds_for(unit))
    options = dict(
        orientation="horizontal",
        displayMode="gradient",
        valueMode="color",
        showUnfilled=True,
        minVizWidth=8,
        minVizHeight=16,
        reduceOptions=dict(calcs=["lastNotNull"], fields="", values=False),
    )
    return dict(
        id=panel_id,
        title=title,
        type="bargauge",
        datasource=DATASOURCE,
        description=description,
        gridPos=pos,
        fieldConfig=dict(defaults=defaults, overrides=[]),
        options=options,
        targets=[
            dict(refId="A", expr=expr, legendFormat=legend, range=False, instant=True),
        ],
    )


def stat_panel(panel_id, pos, title, unit, expr, legend, description, calc="max", errors=False):
    defaults = dict(unit=unit, min=0, thresholds=thresholds_for(unit, stat_errors=errors))
    options = dict(
        reduceOptions=dict(calcs=[calc], fields="", values=False),
        orientation="auto",
        textMode="value_and_name",
        colorMode="value",
        graphMode="none" if errors else "area",
        justifyMode="auto",
    )
    return dict(
        id=panel_id,
        title=title,
        type="stat",
        datasource=DATASOURCE,
        description=description,
        gridPos=pos,
        fieldConfig=dict(defaults=defaults, overrides=[]),
        options=options,
        targets=[
            dict(refId="A", expr=expr, legendFormat=legend, range=True, instant=False),
        ],
    )


def build_dashboard(runs, summaries, experiment, anchor, max_duration):
    steady_vus = max(phase["vus"] for phase in runs[0]["plan"]["phases"])
    run_sel = f'run="{experiment}",profile="soak"'
    res_sel = f'{run_sel},component=~"$component",component!="monitor"'
    op_sel = f'{run_sel},operation=~"$operation"'
    mod_sel = f'{run_sel},operation="modrinth"'
    all_sel = f'{run_sel},operation="all"'

    panels = [
        dict(
            id=1,
            title="",
            type="text",
            transparent=True,
            gridPos=dict(x=0, y=0, w=24, h=3),
            options=dict(mode="html", content=switcher_html(steady_vus)),
        ),
        stat_panel(
            2,
            dict(x=0, y=3, w=4, h=4),
            "Фиксированная нагрузка",
            "short",
            f"lab08_vus{{{run_sel}}}",
            "активных VU",
            f"Число одновременно работающих виртуальных пользователей k6 на плато ({steady_vus} VU).",
            calc="max",
        ),
        stat_panel(
            3,
            dict(x=4, y=3, w=5, h=4),
            "RPS интеграции (плато)",
            "reqps",
            f'lab08_summary_rps{{{mod_sel},primary="true"}}',
            "{{phase_title}}",
            f"Средняя частота запросов ModWeave → WireMock на плато {steady_vus} VU.",
            calc="lastNotNull",
        ),
        stat_panel(
            4,
            dict(x=9, y=3, w=5, h=4),
            "p95 интеграции (SLA ≤ 1 с)",
            "ms",
            f'lab08_summary_p95_ms{{{mod_sel},primary="true"}}',
            "{{phase_title}}",
            "95-й перцентиль задержки интеграции Modrinth на плато (зелёный: ≤ 500 мс, красный: нарушение SLA > 1000 мс).",
            calc="lastNotNull",
        ),
        stat_panel(
            19,
            dict(x=14, y=3, w=5, h=4),
            "p95 всех запросов (SLA ≤ 1 с)",
            "ms",
            f'lab08_summary_p95_ms{{{all_sel},primary="true"}}',
            "{{phase_title}}",
            f"95-й перцентиль задержки всего приложения на плато {steady_vus} VU относительно границы SLA ≤ 1000 мс.",
            calc="lastNotNull",
        ),
        stat_panel(
            5,
            dict(x=19, y=3, w=5, h=4),
            "Ошибки HTTP (SLA ≤ 1%)",
            "percentunit",
            f"lab08_unexpected_failure_ratio{{{all_sel}}}",
            "доля ошибок",
            "Максимальная доля неожиданных ошибок HTTP по всему приложению (SLA ≤ 1%).",
            calc="max",
            errors=True,
        ),
        timeseries_panel(
            6,
            dict(x=0, y=7, w=12, h=9),
            "Фактическая нагрузка: активные пользователи k6",
            "short",
            [(f"lab08_vus{{{run_sel}}}", "Активные пользователи (VU)")],
            f"Профиль фиксированной нагрузки (п. 7 ЛР8): прогрев 30 с (5 VU) → выход 10 с → плато 80 с ({steady_vus} VU).",
            step=True,
        ),
        timeseries_panel(
            7,
            dict(x=12, y=7, w=12, h=9),
            "Скорость HTTP-операций (RPS)",
            "reqps",
            [(f"lab08_operations_per_second{{{op_sel}}}", "{{operation}}")],
            "Достигнутая пропускная способность в двухсекундных окнах по выбранным HTTP-операциям.",
        ),
        timeseries_panel(
            8,
            dict(x=0, y=16, w=12, h=9),
            "Задержка интеграции ModWeave → WireMock",
            "ms",
            [(f'lab08_latency_ms{{{mod_sel},quantile=~"$quantile"}}', "modrinth · p{{quantile}}")],
            "Перцентили времени ответа интеграционного маршрута Modrinth (детальный масштаб без потолка 1000 мс; линия SLA 1000 мс показана на соседнем графике).",
            threshold_mode="dashed+area",
        ),
        timeseries_panel(
            9,
            dict(x=12, y=16, w=12, h=9),
            "HTTP-задержка операций и граница SLA (≤ 1000 мс)",
            "ms",
            [
                (f'lab08_latency_ms{{{op_sel},quantile=~"$quantile"}}', "{{operation}} · q={{quantile}}"),
                ("vector(1000)", "SLA ≤ 1000 мс"),
            ],
            f"Сравнение перцентилей задержки на фиксированной нагрузке {steady_vus} VU с красной пунктирной границей SLA 1000 мс.",
            threshold_mode="area",
            overrides=[sla_override("SLA ≤ 1000 мс")],
        ),
        timeseries_panel(
            10,
            dict(x=0, y=25, w=12, h=9),
            "CPU контейнеров: доля одного ядра",
            "percent",
            [(f"lab08_cpu_percent{{{res_sel}}}", "{{component}}")],
            "100% соответствует полной загрузке одного ядра CPU (стиль ЛР6 с табличной легендой mean / last / max).",
        ),
        timeseries_panel(
            11,
            dict(x=12, y=25, w=12, h=9),
            "Память контейнеров (десятичные МБ / ГБ)",
            "decbytes",
            [(f"lab08_memory_bytes{{{res_sel}}}", "{{component}}")],
            "Рабочий набор cgroup без неактивного файлового кеша. 1 МБ = 1 000 000 байт, 1 ГБ = 1 000 000 000 байт.",
        ),
        timeseries_panel(
            12,
            dict(x=0, y=34, w=12, h=8),
            "CPU: накопленное процессорное время",
            "s",
            [(f"lab08_cpu_seconds_total{{{res_sel}}}", "{{component}}")],
            "Накопленные CPU-секунды контейнеров с момента старта прогона.",
        ),
        timeseries_panel(
            13,
            dict(x=12, y=34, w=12, h=8),
            "Неожиданные ошибки HTTP и граница SLA (≤ 1%)",
            "percentunit",
            [
                (f"lab08_unexpected_failure_ratio{{{op_sel}}}", "{{operation}}"),
                ("vector(0.01)", "SLA ошибок ≤ 1%"),
            ],
            "Доля сетевых сбоев, таймаутов и нарушений схемы ответа в двухсекундных окнах относительно красной пунктирной границы SLA 1%.",
            threshold_mode="area",
            overrides=[sla_override("SLA ошибок ≤ 1%")],
            max_val=0.015,
        ),
        bargauge_panel(
            14,
            dict(x=0, y=42, w=12, h=8),
            "CPU на 1000 HTTP-операций (плато)",
            "s",
            f'lab08_summary_cpu_per_1000{{{res_sel},primary="true"}}',
            "{{component}}",
            "Нормированные затраты CPU на 1000 выполненных HTTP-операций (метрика эффективности из ЛР6).",
        ),
        bargauge_panel(
            15,
            dict(x=12, y=42, w=12, h=8),
            "Задержка p95 по всем HTTP-маршрутам на плато (SLA ≤ 1000 мс)",
            "ms",
            f'lab08_summary_p95_ms{{{run_sel},primary="true"}}',
            "{{operation}}",
            "Сравнение 95-го перцентиля задержки по каждому маршруту приложения на плато фиксированной нагрузки относительно SLA ≤ 1000 мс.",
        ),
        bargauge_panel(
            16,
            dict(x=0, y=50, w=12, h=8),
            "Средняя память после прогрева (МБ / ГБ)",
            "decbytes",
            f'lab08_summary_mean_memory_bytes{{{res_sel},primary="true"}}',
            "{{component}}",
            "Средний рабочий набор памяти контейнеров на плато фиксированной нагрузки.",
        ),
        bargauge_panel(
            17,
            dict(x=12, y=50, w=12, h=8),
            "Пиковая память после прогрева (МБ / ГБ)",
            "decbytes",
            f'lab08_summary_peak_memory_bytes{{{res_sel},primary="true"}}',
            "{{component}}",
            "Максимальный зафиксированный рабочий набор памяти контейнеров на плато фиксированной нагрузки.",
        ),
    ]

    rows = [
        "| Сценарий | Интеграционный маршрут | Фаза | VU | Длит., с | RPS инт. / общ. | p95 инт., мс | p95 всех запр., мс | Ошибки | Статус SLA (`p95 ≤ 1000 мс`, `ошибки ≤ 1%`) | Пик RAM app | Пик RAM WireMock |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for run in runs:
        profile = run["scenario"]
        scenario_title, route_title, _ = PROFILES[profile]
        sla_ms = run["plan"].get("sla_ms", 1000)
        max_fail = run["plan"].get("max_failure_rate", 0.01)
        summary = summaries[profile]
        for phase in run["plan"]["phases"]:
            if phase["name"] not in summary:
                continue
            totals = summary[phase["name"]]
            sample = totals["modrinth"]
            overall = totals["all"]
            lat = sample["latency_ms"]
            all_lat = overall["latency_ms"]
            app_ram = totals["resources"]["app"]
            mock_ram = totals["resources"]["modrinth-mock"]
            fmt = lambda d, key: f'{d[key]:.2f}' if d.get(key) is not None else "—"
            all_p95 = all_lat.get("p95") or 0.0
            fail_ratio = (
                overall["unexpected_failures"] / overall["requests"]
                if overall["requests"]
                else 0.0
            )
            sla_ok = all_p95 <= sla_ms and fail_ratio <= max_fail
            sla_badge = (
                f"✅ В рамках SLA (≤ {sla_ms:.0f} мс)"
                if sla_ok
                else f"❌ Превышен SLA ({all_p95:.2f} мс > {sla_ms:.0f} мс)"
            )
            rows.append(
                f'| **{scenario_title}** (`{profile}`) | {route_title} | {PHASES[phase["name"]]} '
                f'| {phase["vus"]} | {phase["seconds"]} '
                f'| {sample["requests_per_second"]:.2f} / {overall["requests_per_second"]:.2f} '
                f'| **{fmt(lat, "p95")}** | **{fmt(all_lat, "p95")}** '
                f'| {overall["unexpected_failures"]} | {sla_badge} '
                f'| {app_ram["peak_ram_mb"]:.1f} МБ ({app_ram["peak_ram_gb"]:.3f} ГБ) '
                f'| {mock_ram["peak_ram_mb"]:.1f} МБ ({mock_ram["peak_ram_gb"]:.3f} ГБ) |'
            )

    panels.append(
        dict(
            id=18,
            title="Сводка фиксированной нагрузки на WireMock",
            type="text",
            gridPos=dict(x=0, y=58, w=24, h=6),
            options=dict(mode="markdown", content="\n".join(rows)),
        )
    )

    variables = [
        dict(
            name="component",
            label="Компонент",
            type="query",
            datasource=DATASOURCE,
            query=f'label_values(lab08_cpu_percent{{run="{experiment}",profile="soak",component!="monitor"}}, component)',
            refresh=1,
            multi=True,
            includeAll=True,
            allValue=".*",
            current=dict(
                text=["app + modrinth-mock + postgres"],
                value=["app", "modrinth-mock", "postgres"],
                selected=True,
            ),
        ),
        dict(
            name="operation",
            label="HTTP-операция",
            type="query",
            datasource=DATASOURCE,
            query=f'label_values(lab08_operations_per_second{{run="{experiment}",profile="soak"}}, operation)',
            refresh=1,
            multi=True,
            includeAll=True,
            allValue=".*",
            current=dict(
                text=["all + modrinth"],
                value=["all", "modrinth"],
                selected=True,
            ),
        ),
        dict(
            name="quantile",
            label="Перцентиль",
            type="query",
            datasource=DATASOURCE,
            query=f'label_values(lab08_latency_ms{{run="{experiment}",profile="soak"}}, quantile)',
            refresh=1,
            multi=True,
            includeAll=True,
            allValue=".*",
            current=dict(
                text=["0.50 + 0.95 + 0.99"],
                value=["0.50", "0.95", "0.99"],
                selected=True,
            ),
        ),
    ]

    links = [
        dict(
            type="link",
            title=f"Интеграция vs Все запросы ({steady_vus} VU)",
            icon="bolt",
            keepTime=True,
            url=f"/d/{UID}?var-operation=all&var-operation=modrinth&var-component=app&var-component=modrinth-mock&var-component=postgres",
        ),
        dict(
            type="link",
            title="По HTTP-маршрутам",
            icon="sliders-v-alt",
            keepTime=True,
            url=f"/d/{UID}?var-operation=modrinth&var-operation=detail&var-operation=mods&var-operation=games&var-operation=versions&var-operation=profile&var-operation=refresh&var-quantile=0.95",
        ),
    ]

    return dict(
        uid=UID,
        title=f"ЛР8 · ModWeave · фиксированная нагрузка интеграции с Modrinth ({steady_vus} VU)",
        description=(
            f"Нагрузочное тестирование фиксированной нагрузки ({steady_vus} VU, k6 + WireMock) "
            "по п. 7 ЛР8 в интерактивном стиле ЛР6."
        ),
        schemaVersion=41,
        version=4,
        editable=False,
        timezone="utc",
        refresh="",
        time={"from": iso(anchor), "to": iso(anchor + max_duration)},
        tags=["lab08", "k6", "wiremock", "modrinth"],
        templating=dict(list=variables),
        panels=panels,
        links=links,
        annotations=dict(
            list=[
                dict(
                    builtIn=1,
                    type="dashboard",
                    name="Фазы нагрузки",
                    enable=True,
                    hide=False,
                    datasource=dict(type="grafana", uid="-- Grafana --"),
                    iconColor="rgba(59, 130, 246, 0.9)",
                )
            ]
        ),
    )


def export(experiment):
    boards = experiment / "grafana"
    boards.mkdir(exist_ok=True)
    runs, summaries, requests, resources = [], {}, [], []
    for profile in PROFILES:
        run = json.loads((experiment / profile / "run.json").read_text(encoding="utf-8"))
        if run["status"] != "completed":
            raise ValueError(f"{profile} measurement is incomplete")
        runs.append(run)

    anchor = min(run["start"] for run in runs)
    max_duration = max(run["seconds"] for run in runs)

    with gzip.open(experiment / "metrics.prom.gz", "wt", encoding="utf-8") as metrics:
        for run in runs:
            profile = run["scenario"]
            folder = experiment / profile
            scenario_title, _, primary_phase = PROFILES[profile]
            summary = summarize(folder, run["plan"], run["start"])
            summaries[profile] = summary
            save(folder / "summary.json", dict(plan=run["plan"], **summary))

            labels = dict(profile=profile, run=experiment.name)
            rows = [
                json.loads(line)
                for line in (folder / "resources.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            for line in workload_metrics(folder, labels, run["start"], anchor, run["seconds"]):
                metrics.write(line.replace("lab06_", "lab08_", 1))
            for line in resource_metrics(rows, labels, run["start"], anchor, run["seconds"]):
                metrics.write(line.replace("lab06_", "lab08_", 1))

            op_summary = operation_summaries(folder / "requests.json", run["plan"])
            for phase in run["plan"]["phases"]:
                phase_name = phase["name"]
                if phase_name not in summary:
                    continue
                phase_labels = dict(
                    labels,
                    phase=phase_name,
                    phase_title=f"{scenario_title} · {PHASES[phase_name]} ({phase['vus']} VU)",
                    primary="true" if phase_name == primary_phase else "false",
                )
                for moment in (anchor, anchor + max_duration):
                    for op_name, op_values in op_summary.get(phase_name, {}).items():
                        op_tags = dict(phase_labels, operation=op_name)
                        metrics.write(
                            metric("lab08_summary_rps", op_tags, op_values["requests_per_second"], moment)
                        )
                        metrics.write(
                            metric("lab08_summary_requests", op_tags, op_values["requests"], moment)
                        )
                        metrics.write(
                            metric(
                                "lab08_summary_failures",
                                op_tags,
                                op_values["unexpected_failures"],
                                moment,
                            )
                        )
                        for q in (50, 95, 99):
                            val = op_values["latency_ms"].get(f"p{q}")
                            if val is not None:
                                metrics.write(
                                    metric(f"lab08_summary_p{q}_ms", op_tags, val, moment)
                                )
                    for comp_name, comp_values in summary[phase_name]["resources"].items():
                        comp_tags = dict(phase_labels, component=comp_name)
                        cpu_per_1k = comp_values.get("cpu_seconds_per_1000_operations")
                        if cpu_per_1k is not None:
                            metrics.write(
                                metric("lab08_summary_cpu_per_1000", comp_tags, cpu_per_1k, moment)
                            )
                        mean_mb = comp_values.get("mean_ram_mb")
                        if mean_mb is not None:
                            metrics.write(
                                metric(
                                    "lab08_summary_mean_memory_bytes",
                                    comp_tags,
                                    mean_mb * 10**6,
                                    moment,
                                )
                            )
                        peak_mb = comp_values.get("peak_ram_mb")
                        if peak_mb is not None:
                            metrics.write(
                                metric(
                                    "lab08_summary_peak_memory_bytes",
                                    comp_tags,
                                    peak_mb * 10**6,
                                    moment,
                                )
                            )

                keys = dict(scenario=profile, phase=phase_name, vus=phase["vus"], seconds=phase["seconds"])
                for scope in ("all", "modrinth"):
                    sample = summary[phase_name][scope]
                    latencies = {f"p{q}_ms": sample["latency_ms"].get(f"p{q}") for q in (50, 95, 99)}
                    requests.append(
                        dict(
                            **keys,
                            scope=scope,
                            requests=sample["requests"],
                            rps=sample["requests_per_second"],
                            failures=sample["unexpected_failures"],
                            **latencies,
                        )
                    )
                for service, values in summary[phase_name]["resources"].items():
                    resources.append(dict(**keys, service=service, **values))

    board = build_dashboard(runs, summaries, experiment.name, anchor, max_duration)
    for stale in ("soak.json", "stress.json"):
        (boards / stale).unlink(missing_ok=True)
    save(boards / "dashboard.json", board)

    for filename, rows in (("requests-summary.csv", requests), ("resources-summary.csv", resources)):
        with (experiment / filename).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return runs, board, anchor, max_duration


def annotate(url, headers, board, runs, anchor, max_duration):
    query = urllib.parse.urlencode(
        dict(
            dashboardUID=board["uid"],
            **{"from": round(anchor * 1000), "to": round((anchor + max_duration) * 1000)},
        )
    )
    existing = request(url + "/api/annotations?" + query, headers=headers)
    current = {(item["time"], item.get("timeEnd"), item["text"]) for item in existing}
    for run in runs:
        profile = run["scenario"]
        label = "Soak" if profile == "soak" else "Stress"
        elapsed = 0
        for phase in run["plan"]["phases"]:
            name = phase["name"]
            if name in PHASES:
                start = round((anchor + elapsed) * 1000)
                end = round((anchor + elapsed + phase["seconds"]) * 1000)
                text = f"{label} · {PHASES[name]} · {phase['vus']} VU ({phase['seconds']} с)"
                if (start, end, text) not in current:
                    item = dict(
                        dashboardUID=board["uid"],
                        time=start,
                        timeEnd=end,
                        isRegion=True,
                        text=text,
                        tags=["lab08", profile, name],
                    )
                    request(
                        url + "/api/annotations",
                        json.dumps(item).encode(),
                        dict(headers, **{"Content-Type": "application/json"}),
                    )
            elapsed += phase["seconds"]


def resolve_expr(expr, profile):
    replacements = {
        "$profile": profile,
        "$component": "app|modrinth-mock|postgres",
        "$operation": "all|modrinth",
        "$quantile": "0.50|0.95|0.99",
    }
    for token, value in replacements.items():
        expr = expr.replace(token, value)
    return expr


def verify_panel_queries(url, headers, board, anchor, max_duration, profile):
    samples = {}
    for item in board["panels"]:
        for target in item.get("targets", []):
            query = dict(
                target,
                refId="A",
                datasource=DATASOURCE,
                expr=resolve_expr(target["expr"], profile),
                intervalMs=1000,
                maxDataPoints=2000,
            )
            body = dict(
                queries=[query],
                **{
                    "from": str(round(anchor * 1000)),
                    "to": str(round((anchor + max_duration) * 1000)),
                },
            )
            response = request(
                url + "/api/ds/query",
                json.dumps(body).encode(),
                dict(headers, **{"Content-Type": "application/json"}),
            )
            result = response.get("results", {}).get("A", {})
            if result.get("error"):
                raise RuntimeError(f'Grafana panel {item["title"]} ({profile}): {result["error"]}')
            count = 0
            for frame in result.get("frames", []):
                for idx, field in enumerate(frame["schema"]["fields"]):
                    if field["type"] == "number":
                        count += sum(v is not None for v in frame["data"]["values"][idx])
            if not count:
                raise RuntimeError(f'Grafana panel has no data ({profile}): {item["title"]}')
            samples[item["title"]] = count
    return samples


def publish(experiment, runs, board, anchor, max_duration, replay=False):
    current = ROOT / "build/lab08/grafana"
    dashboards_dir = current / "grafana"
    dashboards_dir.mkdir(parents=True, exist_ok=True)
    for stale in dashboards_dir.glob("*.json"):
        if stale.name != "dashboard.json":
            stale.unlink()
    destination = dashboards_dir / "dashboard.json"
    temporary = destination.with_suffix(".tmp")
    shutil.copyfile(experiment / "grafana/dashboard.json", temporary)
    temporary.replace(destination)

    compose, _, settings, headers = context(current, "modweave-lab08-grafana")
    compose("down", "--volumes", "--remove-orphans", check=False)
    compose("up", "-d", "victoriametrics", "grafana")

    url = f'http://127.0.0.1:{settings["port"]}'
    vm = "http://" + compose("port", "victoriametrics", "8428").stdout.strip()
    wait(url + "/api/health")
    wait(vm + "/health")
    import_metrics(vm, experiment / "metrics.prom.gz")

    api = url + "/api/dashboards/uid/" + board["uid"]
    for _ in range(45):
        try:
            saved = request(api, headers=headers)["dashboard"]
            if (
                saved.get("time") == board["time"]
                and len(saved["panels"]) == len(board["panels"])
                and len(saved["templating"]["list"]) == len(board["templating"]["list"])
            ):
                break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Grafana did not load the Lab 8 dashboard")

    verification = dict(
        url=f"{url}/d/{board['uid']}",
        home_url=f"{url}/",
        panels=len(board["panels"]),
        variables=[v["name"] for v in board["templating"]["list"]],
        memory_unit="decbytes",
        profiles={},
    )
    samples = verify_panel_queries(url, headers, board, anchor, max_duration, "soak")
    verification["profiles"]["soak"] = dict(
        url=f"{url}/d/{board['uid']}",
        samples=samples,
        k6_exit_code=runs[0]["k6_exit_code"],
    )

    annotate(url, headers, board, runs, anchor, max_duration)
    save((current if replay else experiment) / "grafana-verification.json", verification)
    print(f'Unified dashboard ({len(board["panels"])} panels): {verification["url"]}', flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("experiment", type=Path)
    cli.add_argument("--replay", action="store_true", help="Load the archived dashboard and metrics")
    cli_args = cli.parse_args()
    folder = cli_args.experiment.resolve()
    if cli_args.replay:
        runs = [json.loads(path.read_text()) for path in sorted(folder.glob("*/run.json"))]
        runs.sort(key=lambda run: run["start"])
        board = json.loads((folder / "grafana/dashboard.json").read_text())
        publish(folder, runs, board, runs[0]["start"], max(run["seconds"] for run in runs), replay=True)
    else:
        publish(folder, *export(folder))
