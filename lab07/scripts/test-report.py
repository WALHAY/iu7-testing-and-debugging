#!/usr/bin/env python3
"""JUnit reports and a small persistent test history, using only the standard library."""

import fcntl
import html
import json
import math
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

STAGES = ("quality", "unit", "integration", "e2e")
STAGE_COLORS = {"quality": "#3e7181", "unit": "#19806b", "integration": "#5276cf", "e2e": "#ad6b25", "observability": "#8257cf"}
STAGE_NAMES = {"quality": "Quality", "unit": "Unit", "integration": "Integration", "e2e": "E2E", "observability": "Observability"}
QUALITY_DOWNLOADS = {
    "metrics.md": ("MD", "Метрики ЛР №7", "Цикломатическая сложность и Холстед"),
    "metrics.json": ("JSON", "Полные метрики", "Функции и счётчики операторов/операндов"),
    "metrics.csv": ("CSV", "Таблица метрик", "Для анализа в электронной таблице"),
    "detekt/index.html": ("HTML", "Отчёт Detekt", "Предел сложности 10 по Kotlin AST"),
    "quality-status.json": ("JSON", "Статус Quality", "Метрики, форматирование и проверка типов"),
    "stage.log": ("LOG", "Диагностика Quality", "Вывод анализаторов и компилятора"),
}
STATUS_NAMES = {"passed": "Успешно", "failed": "Ошибка", "skipped": "Пропущен",
                "running": "Не завершён", "partial": "Неполный запуск"}


def duration_label(seconds):
    seconds = float(seconds)
    if seconds < 60:
        return f"{seconds:.1f} с"
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} мин {seconds:02d} с"


def checks_label(count):
    count = int(count)
    word = "проверок" if 11 <= count % 100 <= 14 else {1: "проверка", 2: "проверки", 3: "проверки", 4: "проверки"}.get(count % 10, "проверок")
    return f"{count} {word}"


def timestamp_label(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).strftime(
            "%d.%m.%Y · %H:%M UTC")
    except (ValueError, AttributeError):
        return "Время не указано"


def run_status(entry):
    # History keeps the stages that actually belonged to each run, including Lab06.
    required = entry.get("stage_order") or tuple(entry.get("stages", {})) or STAGES
    states = [entry.get("stages", {}).get(stage, {}).get("status", "skipped") for stage in required]
    if entry.get("failures", 0) or entry.get("errors", 0) or "failed" in states:
        return "failed"
    if "running" in states:
        return "running"
    if all(state == "skipped" for state in states):
        return "skipped"
    return "passed" if all(state == "passed" for state in states) else "partial"


def status_badge(status):
    status = status if status in STATUS_NAMES else "running"
    return f'<span class="badge {status}"><i aria-hidden="true"></i>{STATUS_NAMES[status]}</span>'


def case_report(path, name, code, duration, message):
    suite = ET.Element("testsuite", name=name, tests="1", failures=str(int(code != 0)),
                       errors="0", skipped="0", time=str(duration))
    case = ET.SubElement(suite, "testcase", classname="lab02." + name, name=message,
                         time=str(duration))
    if code:
        ET.SubElement(case, "failure", message=f"Exit code {code}").text = message
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def read_suites(directory):
    suites = []
    for path in sorted(directory.glob("*.xml")):
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            root = ET.Element("testsuite", name="report-error")
            case = ET.SubElement(root, "testcase", classname="lab02.report", name=path.name)
            ET.SubElement(case, "error", message="Incomplete JUnit XML")
        suites.extend([root] if root.tag == "testsuite" else root.findall(".//testsuite"))
    return suites


def counts(suites):
    result = dict(tests=0, failures=0, errors=0, skipped=0)
    for suite in suites:
        for case in suite.findall("testcase"):
            result["tests"] += 1
            for key, tag in (("failures", "failure"), ("errors", "error"), ("skipped", "skipped")):
                result[key] += int(case.find(tag) is not None)
    return result


def line_chart(history, metric, title, aria_label, value_label, stages=STAGES):
    width, height = 560, 270
    left, right, top, bottom = 48, 22, 24, 40
    plot_width = width - left - right
    plot_height = height - top - bottom

    def value(entry, stage):
        state = entry.get("stages", {}).get(stage, {})
        amount = state.get(metric)
        if state.get("status", "skipped") in ("skipped", "running"):
            return None
        return amount if isinstance(amount, (int, float)) and math.isfinite(amount) and amount >= 0 else None

    samples = [value(entry, stage) for entry in history for stage in stages]
    maximum = max((amount for amount in samples if amount is not None), default=0) or 1
    magnitude = 10 ** math.floor(math.log10(maximum / 4))
    step = next(n for n in (1, 2, 2.5, 3, 5, 10) if n * magnitude >= maximum / 4) * magnitude
    if metric == "tests":
        step = max(1, math.ceil(step))
    maximum = math.ceil(maximum / step) * step

    def point(index, amount):
        x = left + plot_width / 2 if len(history) == 1 else left + index * plot_width / (len(history) - 1)
        y = top + plot_height - amount / maximum * plot_height
        return x, y

    grid = []
    for tick in range(round(maximum / step) + 1):
        amount = tick * step
        _, y = point(0, amount)
        label = f"{amount:g}"
        grid.append(
            f'<line class="grid-line" x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}"/>'
            f'<text class="axis-label" x="{left - 12}" y="{y + 4:.1f}" text-anchor="end">{label}</text>'
        )

    lines, dots = [], []
    legend = []
    for stage in stages:
        color, name = STAGE_COLORS[stage], STAGE_NAMES[stage]
        points = []

        def flush_segment():
            if points:
                lines.append(f'<polyline data-series="{stage}" points="{" ".join(points)}" '
                             f'fill="none" stroke="{color}" stroke-width="2.5" '
                             'stroke-linejoin="round" stroke-linecap="round"/>')
                points.clear()

        for index, entry in enumerate(history):
            amount = value(entry, stage)
            if amount is None:
                flush_segment()
                continue
            x, y = point(index, amount)
            points.append(f"{x:.1f},{y:.1f}")
            label = duration_label(amount) if metric == "duration" else checks_label(amount)
            tooltip = html.escape(f'{entry.get("run_id", index + 1)} · {name}: {label}')
            dots.append(
                f'<g class="chart-point" tabindex="0" role="img" data-series="{stage}" '
                f'data-value="{amount}" data-tooltip="{tooltip}" aria-label="{tooltip}">'
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="10" fill="transparent"/>'
                f'<circle class="point-dot" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{color}" '
                f'stroke="white" stroke-width="2"/><title>{tooltip}</title></g>'
            )
        flush_segment()
        legend.append(f'<span><i style="background:{color}" aria-hidden="true"></i>{name}</span>')

    labels = []
    for index, _ in enumerate(history):
        if index % max(1, math.ceil(len(history) / 8)) and index != len(history) - 1:
            continue
        x, _ = point(index, 0)
        labels.append(f'<text class="axis-label" x="{x:.1f}" y="{height - 13}" '
                      f'text-anchor="middle">{index + 1}</text>')
    subtitle = "Проверок в каждом этапе" if metric == "tests" else "Секунды, включая подготовку и очистку"
    return (
        f'<section class="panel chart-panel"><div class="panel-heading"><div><h3>{html.escape(title)}</h3>'
        f'<p>{subtitle}</p></div><span class="chart-unit">{"шт." if metric == "tests" else "сек."}</span></div>'
        f'<svg class="chart" role="group" aria-label="{html.escape(aria_label)}" data-metric="{metric}" '
        f'viewBox="0 0 {width} {height}">{"".join(grid)}'
        f'{"".join(lines)}{"".join(dots)}{"".join(labels)}</svg>'
        f'<div class="legend">{"".join(legend)}</div></section>'
    )


REPORT_CSS = """
:root{color-scheme:light;--ink:#202c38;--muted:#64727f;--line:#e0e6eb;--paper:#fff;--green:#15765f;--red:#b53f42;--amber:#93601b}
*{box-sizing:border-box}html{scroll-behavior:smooth;-webkit-font-smoothing:antialiased}body{margin:0;background:#f4f6f8;color:var(--ink);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
a{color:inherit}button,input,select{font:inherit}button,a,input,select{-webkit-tap-highlight-color:transparent}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #5276cf;outline-offset:3px}
[hidden]{display:none!important}.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.topbar{background:var(--paper);border-bottom:1px solid var(--line)}.topbar-inner{max-width:1240px;margin:auto;min-height:76px;padding:0 32px;display:flex;align-items:center;justify-content:space-between;gap:24px}
.brand{display:flex;align-items:center;gap:12px;text-decoration:none;font-size:17px;font-weight:750;letter-spacing:-.5px}.brand-mark{width:34px;height:34px;display:grid;place-items:center;border-radius:10px;background:#183e37;color:#fff;font-size:17px;letter-spacing:-2px;padding-right:2px}
.brand small{font-size:12px;font-weight:500;color:var(--muted);letter-spacing:0;border-left:1px solid var(--line);padding-left:14px;margin-left:5px}.topbar nav{display:flex;gap:6px}.topbar nav a{display:flex;align-items:center;min-height:44px;padding:0 12px;text-decoration:none;color:var(--muted);border-radius:8px;transition:background-color .15s,color .15s}.topbar nav a:hover{background:#f1f5f4;color:var(--green)}
main{max-width:1240px;margin:auto;padding:42px 32px 30px}.hero{display:flex;align-items:center;justify-content:space-between;gap:24px;margin-bottom:28px}.eyebrow{margin:0 0 9px;color:var(--muted);font-size:11px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase}h1{font-size:clamp(27px,3vw,37px);line-height:1.15;letter-spacing:-1.25px;margin:0 0 14px;font-weight:700;text-wrap:balance}h2,h3,p{margin-top:0}h2{font-size:20px;line-height:1.3;letter-spacing:-.5px;margin-bottom:5px}h3{font-size:15px;font-weight:650;letter-spacing:-.2px;margin-bottom:4px}.meta{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;color:var(--muted);font-size:12px}.run-id{font:12px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace;overflow-wrap:anywhere}.hero-action{flex-shrink:0}.button{display:inline-flex;align-items:center;justify-content:center;gap:16px;min-height:44px;padding:10px 17px;border:1px solid var(--line);border-radius:10px;background:white;text-decoration:none;font-weight:600;box-shadow:0 1px 2px #182c3b05;transition:background-color .15s,border-color .15s}.button:hover{background:#f1f7f4;border-color:#a6c5b9}.button:active{background:#e4f0eb}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-bottom:28px}.panel,.stat,.stage-card{background:var(--paper);border:1px solid var(--line);border-radius:14px;box-shadow:0 2px 3px #182c3b02}.stat{padding:20px 22px}.stat-label{color:var(--muted);font-size:12px;margin:0 0 10px}.stat-number{font-size:32px;line-height:1.1;font-weight:680;letter-spacing:-1.1px;font-variant-numeric:tabular-nums}.stat-note{font-size:12px;color:var(--muted);margin:9px 0 0}.positive{color:var(--green)}.negative{color:var(--red)}.stat-time{font-size:25px;line-height:1.4}
.section-heading{display:flex;justify-content:space-between;align-items:end;gap:20px;margin:32px 0 16px}.section-heading p{margin:0;color:var(--muted);font-size:13px}.section-note{font-size:11px;color:var(--muted);letter-spacing:.8px;text-transform:uppercase;white-space:nowrap}.stages{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}.stage-card{padding:19px 20px}.stage-top{display:flex;align-items:center;justify-content:space-between;gap:10px}.stage-name{display:flex;gap:10px;align-items:center;font-weight:650;font-size:15px}.stage-order{font:11px ui-monospace,SFMono-Regular,monospace;color:var(--muted);background:#f3f5f7;border-radius:6px;padding:5px 7px}.stage-bottom{display:flex;gap:12px;justify-content:space-between;align-items:center;margin-top:20px;color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}.stage-bottom strong{color:var(--ink);font-weight:600}
.stages{grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}
.badge{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border-radius:6px;white-space:nowrap;font-size:11px;font-weight:650;color:var(--muted);background:#f0f3f5}.badge i{display:block;width:5px;height:5px;border-radius:50%;background:currentColor}.badge.passed{color:var(--green);background:#eaf5ef}.badge.failed{color:var(--red);background:#fceeee}.badge.partial,.badge.running{color:var(--amber);background:#fbf2df}.badge.skipped{color:#64727f;background:#edf0f3}
.charts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.chart-panel{padding:22px 20px 16px;min-width:0}.panel-heading{display:flex;align-items:start;justify-content:space-between;gap:10px}.panel-heading p{color:var(--muted);font-size:12px;margin:0}.chart-unit{font-size:11px;color:var(--muted);border:1px solid var(--line);padding:3px 7px;border-radius:5px}.chart{display:block;width:100%;height:auto;margin:14px 0 4px;overflow:visible}.grid-line{stroke:#e8edf1;stroke-dasharray:3 4}.axis-label{fill:#64727f;font-size:12px;font-variant-numeric:tabular-nums}.chart-point{outline:none;cursor:help}.chart-point:focus .point-dot,.chart-point:hover .point-dot{stroke:var(--ink);stroke-width:2.5}.legend{display:flex;justify-content:center;gap:23px;color:var(--muted);font-size:12px}.legend span{display:flex;align-items:center;gap:6px}.legend i{width:8px;height:8px;border-radius:50%}.chart-caption{color:var(--muted);font-size:12px;margin:12px 0 0}
.history-panel{overflow:hidden}.history-tools{display:flex;gap:12px;padding:17px 20px;border-bottom:1px solid var(--line)}.search{flex:1;max-width:320px}.search input,select{width:100%;min-height:44px;border:1px solid #dce3e8;border-radius:8px;background:#fff;padding:10px 12px;color:var(--ink)}.search input::placeholder{color:var(--muted)}select{width:190px}.table-scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;text-align:left;font-size:12px}th{font-size:10px;text-transform:uppercase;letter-spacing:.7px;color:var(--muted);font-weight:650;white-space:nowrap;background:#f9fafb;padding:13px 20px;border-bottom:1px solid var(--line)}td{padding:17px 20px;border-bottom:1px solid #edf0f3;vertical-align:middle;white-space:nowrap;font-variant-numeric:tabular-nums}th:first-child,td:first-child{min-width:260px}td:first-child{white-space:normal}.history-row{transition:background-color .15s}.history-row:hover{background:#f8faf9}.history-row.current{background:#f2f8f5;box-shadow:inset 3px 0 var(--green)}.history-row.current[data-result=failed]{background:#fdf4f3;box-shadow:inset 3px 0 var(--red)}.history-run{display:flex;gap:9px;align-items:center;flex-wrap:wrap}.run-index{color:var(--muted);font-size:10px}.current-label{font-size:9px;font-weight:700;letter-spacing:.5px;color:var(--green);text-transform:uppercase}.history-detail{display:block;color:var(--muted);font-size:11px;margin-top:5px}.numeric{text-align:right;font-variant-numeric:tabular-nums}.failure-number{color:var(--red);font-weight:700}.table-foot{padding:13px 20px;display:flex;justify-content:space-between;gap:15px;color:var(--muted);font-size:11px}.empty-row td{text-align:center;padding:35px;color:var(--muted)}
.failures{margin-top:22px;padding:18px 22px;border-color:#efd6d4}.failures summary{font-weight:650;cursor:pointer;min-height:32px;color:var(--red)}.failures ul{padding:0;list-style:none;margin:10px 0 0}.failures li{border-top:1px solid #f1e4e3;padding:13px 0}.failures code{display:block;font-size:12px;overflow-wrap:anywhere}.failures p{margin:6px 0 0;color:var(--muted);font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
.downloads{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:13px}.download{display:flex;align-items:center;gap:12px;min-height:82px;padding:15px;border:1px solid var(--line);border-radius:12px;background:#fff;text-decoration:none;transition:background-color .15s,border-color .15s}.download:hover{background:#f0f7f3;border-color:#a8c3b7}.file-icon{display:grid;place-items:center;width:35px;height:40px;border:1px solid #d9e3df;border-radius:7px;background:#f4f8f6;color:var(--green);font:9px ui-monospace,SFMono-Regular,monospace;flex-shrink:0}.download strong{display:block;font-size:12px;font-weight:600}.download small{display:block;color:var(--muted);font-size:10px;margin-top:2px}.download-arrow{margin-left:auto;color:var(--muted)}footer{display:flex;justify-content:space-between;gap:20px;color:var(--muted);font-size:11px;padding-top:27px;margin-top:27px;border-top:1px solid var(--line)}.tooltip{position:fixed;z-index:10;max-width:min(330px,calc(100vw - 24px));padding:10px 13px;border-radius:8px;background:#23372f;color:#fff;font-size:12px;box-shadow:0 5px 18px #16241c22;pointer-events:none;overflow-wrap:anywhere}
@media(max-width:900px){.stats{gap:12px}.stat{padding:18px}.stage-card{padding:16px}.stage-top{align-items:start;flex-direction:column;gap:14px}.downloads{grid-template-columns:repeat(2,minmax(0,1fr))}.chart-panel{padding:18px 12px}.legend{gap:13px}}
@media(max-width:640px){.topbar-inner{padding:0 20px;min-height:65px}.brand small{display:none}.topbar nav{gap:0}.topbar nav a{font-size:12px;padding:0 8px}main{padding:28px 18px}.hero{align-items:start;flex-direction:column;gap:18px}h1{letter-spacing:-.8px}.stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-bottom:24px}.stat{padding:16px}.stat-number{font-size:29px}.stat-time{font-size:21px}.stat-note{font-size:11px}.stages{grid-template-columns:1fr;gap:10px}.stage-card{padding:16px 18px}.stage-top{flex-direction:row;align-items:center}.stage-bottom{margin-top:12px}.section-heading{margin-top:28px}.section-note{display:none}.charts{grid-template-columns:1fr;gap:14px}.chart-panel{padding:20px 16px 16px}.axis-label{font-size:21px}.history-tools{padding:14px;flex-direction:column;gap:8px}.search,select{max-width:none;width:100%}.table-foot{flex-direction:column;gap:3px}.downloads{gap:10px}.download{padding:12px;gap:8px}.file-icon{width:29px;height:35px}.download-arrow{display:none}.download strong{font-size:11px}footer{flex-direction:column;gap:4px}.meta{gap:7px 12px}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*{transition:none!important}}
@media print{body{background:white}main{max-width:none;padding:20px}.topbar nav,.hero-action,.history-tools,.tooltip{display:none!important}.panel,.stat,.stage-card{box-shadow:none;break-inside:avoid}.table-scroll{overflow:visible}table{font-size:9px}td,th{padding:8px}.charts{grid-template-columns:1fr 1fr}.downloads{display:none}a{text-decoration:none}}
"""

REPORT_JS = """
const tools = document.querySelector('.history-tools');
tools.hidden = false;
const search = document.querySelector('#history-search');
const status = document.querySelector('#history-status');
const rows = [...document.querySelectorAll('.history-row')];
function filterHistory() {
  const query = search.value.trim().toLocaleLowerCase();
  let visible = 0;
  rows.forEach(row => {
    row.hidden = !row.dataset.search.includes(query) || (status.value !== 'all' && row.dataset.result !== status.value);
    if (!row.hidden) visible++;
  });
  document.querySelector('#history-count').textContent = `Показано ${visible} из ${rows.length}`;
  document.querySelector('.empty-row').hidden = visible !== 0;
}
search.addEventListener('input', filterHistory);
status.addEventListener('change', filterHistory);
const tooltip = document.querySelector('#chart-tooltip');
document.querySelectorAll('.chart-point').forEach(point => {
  const show = () => {
    tooltip.textContent = point.dataset.tooltip;
    tooltip.hidden = false;
    const box = point.getBoundingClientRect();
    const tip = tooltip.getBoundingClientRect();
    tooltip.style.left = `${Math.max(12, Math.min(box.left + box.width / 2 - tip.width / 2, innerWidth - tip.width - 12))}px`;
    tooltip.style.top = `${Math.max(12, box.top - tip.height - 8)}px`;
  };
  const hide = () => tooltip.hidden = true;
  point.showTooltip = show;
  point.addEventListener('pointerenter', show);
  point.addEventListener('pointerleave', hide);
  point.addEventListener('focus', show);
  point.addEventListener('blur', hide);
  point.addEventListener('keydown', event => { if (event.key === 'Escape') hide(); });
});
addEventListener('scroll', () => {
  const focused = document.activeElement;
  if (!tooltip.hidden && focused?.matches('.chart-point')) focused.showTooltip();
  else tooltip.hidden = true;
}, {passive: true});
addEventListener('resize', () => tooltip.hidden = true);
"""


def render_report(current, history, suites, has_capture=False, has_cucumber=False,
                  has_observability=False, has_tracing=False, quality_files=()):
    stage_order = current.get("stage_order") or tuple(current["stages"])
    status = run_status(current)
    headlines = {"passed": "Все проверки пройдены", "failed": "Есть ошибки в проверках",
                 "partial": "Запуск выполнен частично", "skipped": "Тесты не запускались",
                 "running": "Запуск не завершён"}
    elapsed = sum(state.get("duration", 0) for state in current["stages"].values())
    failures = current["failures"] + current["errors"]
    rate = f'{current["passed"] / current["tests"] * 100:.0f}%' if current["tests"] else "—"
    stage_cards = []
    for index, stage in enumerate(stage_order, 1):
        state = current["stages"][stage]
        passed = state["tests"] - state["failures"] - state["errors"] - state["skipped"]
        result = "Этап не запускался" if state["status"] == "skipped" else f'<strong>{passed} / {state["tests"]}</strong> пройдено'
        duration = "—" if state["status"] in ("skipped", "running") else duration_label(state["duration"])
        stage_cards.append(
            f'<article class="stage-card"><div class="stage-top"><div class="stage-name">'
            f'<span class="stage-order">0{index}</span>{STAGE_NAMES[stage]}</div>{status_badge(state["status"])}</div>'
            f'<div class="stage-bottom"><span>{result}</span><span>{duration}</span></div></article>')
    rows = []
    for index, entry in reversed(list(enumerate(history, 1))):
        result = run_status(entry)
        category = result if result in ("passed", "failed") else "partial"
        active = entry["run_id"] == current["run_id"]
        run_id = html.escape(entry["run_id"])
        label = '<span class="current-label">Текущий</span>' if active else ""
        cells = [f'<td><div class="history-run"><span class="run-index">{index:02d}</span>'
                 f'<span class="run-id">{run_id}</span>{label}</div>'
                 f'<span class="history-detail">{timestamp_label(entry.get("timestamp"))}</span></td>']
        for stage in stage_order:
            state = entry.get("stages", {}).get(stage, {})
            state_status = state.get("status", "skipped")
            detail = "Не запускался" if state_status == "skipped" else f'{checks_label(state.get("tests", 0))} · {duration_label(state.get("duration", 0))}'
            cells.append(f'<td>{status_badge(state_status)}<span class="history-detail">{detail}</span></td>')
        errors = entry.get("failures", 0) + entry.get("errors", 0)
        total_duration = sum(state.get("duration", 0) for state in entry.get("stages", {}).values())
        cells.extend([f'<td class="numeric">{entry.get("passed", 0)} / {entry.get("tests", 0)}</td>',
                      f'<td class="numeric {"failure-number" if errors else ""}">{errors}</td>',
                      f'<td class="numeric">{duration_label(total_duration)}</td>'])
        rows.append(f'<tr class="history-row{" current" if active else ""}" '
                    f'data-search="{html.escape(entry["run_id"].lower())}" data-result="{category}">{"".join(cells)}</tr>')
    issues = []
    for suite in suites:
        for case in suite.findall("testcase"):
            issue = case.find("failure")
            if issue is None:
                issue = case.find("error")
            if issue is not None:
                name = html.escape(case.get("name", "Проверка без имени"))
                detail = html.escape((issue.get("message") or issue.text or "См. результаты JUnit")[:800])
                issues.append(f'<li><code>{name}</code><p>{detail}</p></li>')
    failure_section = (f'<details class="panel failures" open><summary>Что не прошло · {len(issues)}</summary>'
                       f'<ul>{"".join(issues[:20])}</ul><a href="tests.xml">Все подробности в JUnit →</a></details>') if issues else ""
    downloads = [("tests.xml", "XML", "Все проверки", "Результаты JUnit"),
                 ("stages.xml", "XML", "Статусы этапов", "Passed, failed, skipped"),
                 ("history.json", "JSON", "История запусков", "Данные для графиков")]
    downloads.extend((f"quality/{name}", *QUALITY_DOWNLOADS[name]) for name in quality_files)
    if has_capture:
        downloads.append(("e2e.pcap", "PCAP", "Захват трафика", "Открыть в Wireshark"))
    if has_cucumber:
        downloads.extend([
            ("cucumber.html", "HTML", "BDD-сценарии", "Результаты Cucumber"),
            ("cucumber.json", "JSON", "Данные BDD", "Шаги и результаты сценариев"),
        ])
    if has_observability:
        downloads.extend([
            ("observability/index.html", "HTML", "Ресурсы ЛР №6", "Все сценарии и четыре режима"),
            ("observability/summary.json", "JSON", "Данные ресурсов", "CPU, RAM и результаты нагрузки"),
        ])
    if has_tracing:
        downloads.append(("traces.jsonl.gz", "OTLP", "Трассы BDD", "OpenTelemetry HTTP, JDBC и Redis"))
    links = "".join(f'<a class="download" href="{path}" download><span class="file-icon">{kind}</span>'
                    f'<span><strong>{name}</strong><small>{detail}</small></span><span class="download-arrow" aria-hidden="true">↓</span></a>'
                    for path, kind, name, detail in downloads)
    charts = line_chart(history, "tests", "Количество проверок", "Количество проверок по этапам и запускам", "проверок", stage_order)
    charts += line_chart(history, "duration", "Длительность этапов", "Длительность этапов по запускам в секундах", "с", stage_order)
    stage_sequence = " → ".join(STAGE_NAMES[stage] for stage in stage_order)
    stage_headers = "".join(f'<th scope="col">{STAGE_NAMES[stage]}</th>' for stage in stage_order)
    stage_footer = " · ".join(STAGE_NAMES[stage] for stage in stage_order)
    return f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Modweave · Отчёт о тестировании</title><style>{REPORT_CSS}</style></head><body>
<header class="topbar"><div class="topbar-inner"><a class="brand" href="#overview"><span class="brand-mark" aria-hidden="true">M</span>modweave<small>Test report</small></a>
<nav aria-label="Разделы отчёта"><a href="#trends">Динамика</a><a href="#history">История</a><a href="#files">Файлы</a></nav></div></header>
<main><section id="overview" aria-labelledby="report-title"><div class="hero"><div><p class="eyebrow">Лабораторная работа № 7</p>
<h1 id="report-title">{headlines[status]}</h1><div class="meta">{status_badge(status)}<span class="run-id">{html.escape(current["run_id"])}</span><span>{timestamp_label(current.get("timestamp"))}</span></div></div>
<a class="button hero-action" href="tests.xml" download>Скачать JUnit <span aria-hidden="true">↓</span></a></div>
<div class="stats"><article class="stat"><p class="stat-label">Всего проверок</p><div class="stat-number">{current["tests"]}</div><p class="stat-note">Результаты {len(stage_order)} этапов</p></article>
<article class="stat"><p class="stat-label">Успешно</p><div class="stat-number {"positive" if current["passed"] else ""}">{rate}</div><p class="stat-note">{current["passed"]} из {current["tests"]} проверок</p></article>
<article class="stat"><p class="stat-label">Ошибки</p><div class="stat-number {"negative" if failures else ""}">{failures}</div><p class="stat-note">Пропущено: {current["skipped"]}</p></article>
<article class="stat"><p class="stat-label">Время этапов</p><div class="stat-number stat-time">{duration_label(elapsed)}</div><p class="stat-note">С подготовкой и очисткой</p></article></div>
<div class="section-heading"><div><h2>Этапы проверки</h2><p>{stage_sequence}</p></div><span class="section-note">Текущий запуск</span></div><div class="stages">{"".join(stage_cards)}</div>{failure_section}</section>
<section id="trends" aria-labelledby="trends-title"><div class="section-heading"><div><h2 id="trends-title">Динамика запусков</h2><p>Количество проверок и время выполнения каждого этапа.</p></div><span class="section-note">В истории: {len(history)} / 30</span></div>
<div class="charts">{charts}</div><p class="chart-caption">Наведите на точку или выберите её клавишей Tab для подробностей. Номера соответствуют истории; пропущенные этапы оставляют разрыв на графике.</p></section>
<section id="history" aria-labelledby="history-title"><div class="section-heading"><div><h2 id="history-title">История проверок</h2><p>Последние запуски — сверху. Сравните результаты и длительность этапов.</p></div></div>
<div class="panel history-panel"><div class="history-tools" hidden><label class="search"><span class="sr-only">Поиск по имени запуска</span><input id="history-search" type="search" placeholder="Найти запуск…" autocomplete="off"></label>
<label><span class="sr-only">Фильтр по результату</span><select id="history-status"><option value="all">Все результаты</option><option value="passed">Успешные</option><option value="failed">С ошибками</option><option value="partial">Неполные</option></select></label></div>
<div class="table-scroll" tabindex="0" role="region" aria-label="История запусков, таблица с горизонтальной прокруткой"><table><thead><tr><th scope="col">Запуск</th>{stage_headers}<th scope="col" class="numeric">Пройдено</th><th scope="col" class="numeric">Ошибки</th><th scope="col" class="numeric">Время</th></tr></thead>
<tbody>{"".join(rows)}<tr class="empty-row" hidden><td colspan="{len(stage_order) + 4}">По вашему запросу ничего не найдено. Измените поиск или фильтр.</td></tr></tbody></table></div>
<div class="table-foot"><span id="history-count" role="status" aria-live="polite">Показано {len(history)} из {len(history)}</span><span>Незапущенный этап — одна запись skipped в JUnit.</span></div></div></section>
<section id="files" aria-labelledby="files-title"><div class="section-heading"><div><h2 id="files-title">Файлы отчёта</h2><p>Сохраните результаты для разбора и защиты лабораторной.</p></div></div><div class="downloads">{links}</div></section>
<footer><span>Modweave · {stage_footer}</span><span>Отчёт сформирован автоматически · Время указано в UTC</span></footer></main>
<div id="chart-tooltip" class="tooltip" role="tooltip" hidden></div><script>{REPORT_JS}</script></body></html>'''


def record(directory, stage, run_id, code, started):
    directory = Path(directory)
    duration = round(time.time() - float(started), 3)
    code = int(code)
    suites = read_suites(directory)
    totals = counts(suites)
    code = code or int(totals["failures"] + totals["errors"] > 0)
    if not totals["tests"] or (code and not (totals["failures"] + totals["errors"])):
        case_report(directory / "stage.xml", stage, code or 1, duration,
                    "Stage setup, execution or cleanup failed; see stage.log and cleanup.log")
        code = code or 1
    (directory / "status.json").write_text(json.dumps({
        "run_id": run_id, "stage": stage, "status": "failed" if code else "passed",
        "exit_code": code, "duration": duration,
        "started": started,
    }, indent=2) + "\n")
    return code


def report(root, run_id, history_directory):
    run = Path(root) / run_id
    output = run / "report"
    output.mkdir(parents=True, exist_ok=True)
    combined = ET.Element("testsuites")
    stage_order = list(STAGES)
    optional_status = run / "observability" / "status.json"
    if optional_status.is_file() and json.loads(optional_status.read_text()).get("run_id") == run_id:
        stage_order.append("observability")
    stages_xml = ET.Element("testsuite", name="lab07.pipeline", tests=str(len(stage_order)))
    stages = {}
    stage_states = {}
    for stage in stage_order:
        directory = run / stage
        status_file = directory / "status.json"
        state = json.loads(status_file.read_text()) if status_file.exists() else {}
        if state.get("run_id") != run_id:
            state = {}
        stage_states[stage] = state
        status = state.get("status", "skipped")
        duration = state.get("duration", 0)
        suites = read_suites(directory) if state else []
        case = ET.SubElement(stages_xml, "testcase", classname="lab07.pipeline", name=stage,
                             time=str(duration))
        if status == "skipped":
            ET.SubElement(case, "skipped", message="Stage did not run")
            suite = ET.Element("testsuite", name=stage, tests="1", skipped="1", failures="0", errors="0")
            suite.append(ET.fromstring(ET.tostring(case)))
            suites = [suite]
        elif status != "passed":
            ET.SubElement(case, "failure", message="Stage failed or was interrupted")
            if not suites or not (counts(suites)["failures"] + counts(suites)["errors"]):
                suite = ET.Element("testsuite", name=stage, tests="1", failures="1", errors="0", skipped="0")
                suite.append(ET.fromstring(ET.tostring(case)))
                suites = [*suites, suite]
        combined.extend(suites)
        stages[stage] = dict(status=status, duration=duration, **counts(suites))
    stage_counts = counts([stages_xml])
    for key in ("failures", "errors", "skipped"):
        stages_xml.set(key, str(stage_counts[key]))
    ET.ElementTree(stages_xml).write(output / "stages.xml", encoding="utf-8", xml_declaration=True)
    ET.ElementTree(combined).write(output / "tests.xml", encoding="utf-8", xml_declaration=True)
    finished = [float(state["started"]) + float(state.get("duration", 0))
                for state in stage_states.values() if state.get("started") and state.get("status") != "running"]
    timestamp = datetime.fromtimestamp(max(finished), timezone.utc) if finished else datetime.now(timezone.utc)
    current = dict(run_id=run_id, timestamp=timestamp.isoformat(), stages=stages, stage_order=stage_order,
                   **counts(list(combined)))
    current["passed"] = current["tests"] - current["failures"] - current["errors"] - current["skipped"]
    history_directory = Path(history_directory)
    history_directory.mkdir(parents=True, exist_ok=True)
    # Also protect local concurrent report writers; GitLab serializes its history job.
    with (history_directory / "history.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history_path = history_directory / "history.json"
        history = json.loads(history_path.read_text()) if history_path.exists() else []
        history = [entry for entry in history if entry["run_id"] != run_id]
        history = sorted(history + [current], key=lambda entry: entry.get("timestamp", ""))[-30:]
        temporary = history_directory / "history.tmp"
        temporary.write_text(json.dumps(history, indent=2) + "\n")
        os.replace(temporary, history_path)
    (output / "history.json").write_text(json.dumps(history, indent=2) + "\n")
    (output / "summary.json").write_text(json.dumps(current, indent=2) + "\n")
    capture = run / "e2e" / "e2e.pcap"
    e2e_state = stage_states["e2e"]
    has_capture = bool(e2e_state and capture.exists()
                       and capture.stat().st_mtime >= float(e2e_state.get("started", 0)))
    if has_capture:
        shutil.copy2(capture, output / "e2e.pcap")
    elif (output / "e2e.pcap").exists():
        (output / "e2e.pcap").unlink()
    for name in ("cucumber.html", "cucumber.json"):
        source = run / "e2e" / name
        target = output / name
        if (e2e_state and source.exists()
                and source.stat().st_mtime >= float(e2e_state.get("started", 0))):
            shutil.copy2(source, target)
        elif target.exists():
            target.unlink()
    has_cucumber = all((output / name).exists() for name in ("cucumber.html", "cucumber.json"))
    for name in ("traces.jsonl.gz", "summary.json"):
        source = run / "e2e" / "tracing" / name
        target = output / ("tracing-summary.json" if name == "summary.json" else name)
        if (e2e_state and source.exists()
                and source.stat().st_mtime >= float(e2e_state.get("started", 0))):
            shutil.copy2(source, target)
        elif target.exists():
            target.unlink()
    has_tracing = (output / "traces.jsonl.gz").exists()
    source = run / "observability" / "report"
    target = output / "observability"
    state = stage_states.get("observability")
    if target.exists():
        shutil.rmtree(target)
    has_observability = bool(state and (source / "summary.json").exists()
                             and (source / "summary.json").stat().st_mtime >= float(state.get("started", 0)))
    if has_observability:
        shutil.copytree(source, target)
    source = run / "quality"
    target = output / "quality"
    state = stage_states["quality"]
    if target.exists():
        shutil.rmtree(target)
    marker = source / "quality-status.json"
    if state and marker.exists() and marker.stat().st_mtime >= float(state.get("started", 0)):
        shutil.copytree(source, target)
    quality_files = [name for name in QUALITY_DOWNLOADS if (target / name).is_file()]
    (output / "index.html").write_text(
        render_report(current, history, list(combined), has_capture, has_cucumber,
                      has_observability, has_tracing, quality_files), encoding="utf-8")
    print(output / "index.html")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "record":
        sys.exit(record(*args))
    elif command == "start":
        directory, stage, run_id, started = args
        directory = Path(directory)
        for path in directory.glob("*.xml"):
            path.unlink()
        (directory / "status.json").write_text(json.dumps({
            "run_id": run_id, "stage": stage, "status": "running", "started": started,
        }) + "\n")
    elif command == "interrupted":
        directory, stage, run_id = args
        state = json.loads((Path(directory) / "status.json").read_text())
        if state["status"] == "running":
            sys.exit(record(directory, stage, run_id, 1, state["started"]))
    elif command == "case":
        path, name, code, duration, message = args
        case_report(path, name, int(code), float(duration), message)
    elif command == "report":
        report(*args)
    else:
        raise SystemExit("Expected record, case or report")
