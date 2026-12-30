#!/usr/bin/env python3
"""Create a standalone HTML report and consolidated JSON. Does not run benchmarks."""
import argparse
import html
import json
from pathlib import Path
from string import Template
from urllib.parse import quote

from results import BACKENDS, PERCENTILES, SCENARIOS, atomic_json, read_results, summarize

ROOT = Path(__file__).resolve().parent.parent
DESCRIPTIONS = {
    "detail": "Чтение одного мода вместе с категориями, версиями и файлами.",
    "search": "Поиск модов по имени: страница с полными объектами и общим числом результатов.",
    "download": "Увеличение счётчика скачиваний файла на единицу с сохранением транзакции.",
    "mixed": "Увеличение счётчика и чтение обновлённого файла в одной транзакции.",
}


def escape(value):
    return html.escape(str(value), quote=True)


def number(value, digits=3):
    if digits == 0:
        return f"{value:,.0f}".replace(",", "\u202f")
    return f"{value:.{digits}f}".replace(".", ",")


def chart_data(rows, settings, first_ms):
    """Embed weighted samples once; JavaScript computes and draws the charts offline."""
    panels = {}
    for size in settings["sizes"]:
        for scenario in SCENARIOS:
            panels[f"{scenario}-{size}"] = {
                backend: [dict(trial=t["trial"],
                               minutes=(t["measurement_started_ms"] - first_ms) / 60_000,
                               histogram=sorted(t["histogram"].items()))
                          for t in rows[f"{scenario}_{backend}:sample:{size}"]]
                for backend in BACKENDS
            }
    return dict(percentiles=PERCENTILES, panels=panels)


def script_json(value):
    # A JSON script element is raw HTML text: prevent an embedded </script> from ending it.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


def percentile_table(stats, unit="мс", scale=1_000_000):
    header = ''.join(f'<th scope="col" data-percentile="{p}">p{p}<small>{p}% операций</small></th>' for p in PERCENTILES)
    body = []
    for backend, stat in stats.items():
        values = ''.join(f'<td data-percentile="{p}">{number(stat["percentiles_ns"][f"p{p}"] / scale)}</td>' for p in PERCENTILES)
        body.append(f'<tr><th scope="row">{escape(BACKENDS.get(backend, backend))}</th>{values}'
                    f'<td>{number(stat["samples"], 0)}</td></tr>')
    return f'<div class="table-scroll"><table class="percentiles"><caption>Все пять перцентилей · {unit}</caption>' \
           f'<thead><tr><th scope="col">Реализация</th>{header}<th scope="col">Выборок</th></tr></thead>' \
           f'<tbody>{"".join(body)}</tbody></table></div>'


def results_panel(size, scenario, summary, queries):
    identity = f"{scenario}-{size}"
    stats = {backend: summary[f"{scenario}_{backend}:sample:{size}"] for backend in BACKENDS}
    heading = f"{SCENARIOS[scenario]} · {number(size, 0)} модов"
    context = DESCRIPTIONS[scenario]
    if scenario in ("detail", "search") and size in queries:
        jpa, sql = queries[size][scenario]
    samples = min(s["samples"] for s in stats.values())
    note = (f"В меньшей выборке {samples} измерений. p99 близок к максимуму и может заметно меняться "
            "при добавлении новых данных." if samples < 100 else
            "Каждый перцентиль рассчитан по всем накопленным выборкам. Редкие долгие операции сохранены.")
    return f'''<section class="result-panel" data-chart="{identity}" data-scenario="{scenario}" data-size="{size}" aria-labelledby="heading-{identity}">
<h2 id="heading-{identity}">{heading}</h2><p>{escape(context)}</p>
{percentile_table(stats)}<p class="note">{escape(note)}</p>
<p class="selected-summary"></p>
<div class="legend"><span class="jpa-key">● JPA / Hibernate</span><span class="sql-key">■ JDBC / SQL · пунктир</span></div>
<div class="chart-grid"></div>
<p class="chart-help">Все задержки указаны в миллисекундах.
Наведите указатель на столбец или точку, чтобы увидеть значение;
их также можно выбрать клавишей Tab. Шкалы линейные; выбросы не обрезаются.</p></section>'''


def phase_table(summary):
    rows = []
    for identity, stat in sorted(summary.items()):
        method, mode, size = identity.split(":")
        if method == "empty":
            label = "Пустой метод · " + mode
        else:
            scenario, backend = method.rsplit("_", 1)
            label = f"{SCENARIOS[scenario]} · {backend.upper()} · {number(int(size), 0)} модов"
        counts = stat["operations"]
        values = ''.join(f'<td>{number(counts[p], 0)}</td>' for p in ("warmup", "measurement", "teardown", "total"))
        rows.append(f'<tr><th scope="row">{escape(label)}</th>{values}<td>{number(stat["fork_seconds"], 2)}</td></tr>')
    return '<div class="table-scroll"><table><caption>Количество вызовов бенчмарка по фазам</caption>' \
           '<thead><tr><th>Операция</th><th>Прогрев</th><th>Измерение</th><th>Очистка</th><th>Всего</th><th>Время JVM, с</th></tr></thead>' \
           f'<tbody>{"".join(rows)}</tbody></table></div>'


def build_report(directory, output):
    """Read a consistent manifest snapshot; completed measurement files are immutable."""
    manifest, rows = read_results(directory)
    if not rows:
        raise ValueError("Нет завершённых прогонов для отчёта")
    data_output = output.with_suffix(".json")
    source_paths = [directory / "experiment.json", *(directory / entry["file"] for entry in manifest["trials"])]
    if data_output.resolve() in {path.resolve() for path in source_paths}:
        raise ValueError("Итоговый JSON не должен перезаписывать настройки или исходные замеры")
    summary = summarize(rows)
    settings, count = manifest["settings"], len(manifest["trials"])
    queries = {}
    measurements = []
    for entry in manifest["trials"]:
        path = directory / entry["file"]
        trial = json.loads(path.read_text())
        measurements.append(trial)
        for check in trial["checks"]:
            queries[check["size"]] = {scenario: (check[f"{scenario}.jpa.sql"], check[f"{scenario}.sql.sql"])
                                      for scenario in ("detail", "search")}
    first_ms = min(t["measurement_started_ms"] for trials in rows.values() for t in trials)
    panels = [results_panel(size, scenario, summary, queries)
              for size in settings["sizes"] for scenario in SCENARIOS]
    seconds = sum(t["elapsed_seconds"] for t in manifest["trials"])
    samples = sum(s["samples"] for k, s in summary.items() if not k.startswith("empty:"))
    overhead = summary["empty:avgt:"]["mean_ns"]
    outside = sum(s.get("outside_recommended_range", 0) for k, s in summary.items() if not k.startswith("empty:"))
    controls = ''.join(f'<option value="{key}" {"selected" if key == "search" else ""}>{escape(label)}</option>'
                       for key, label in SCENARIOS.items())
    sizes = ''.join(f'<option value="{size}">{number(size, 0)} модов</option>' for size in settings["sizes"])
    percentiles = ''.join(f'<option value="{p}" {"selected" if p == 95 else ""}>p{p} · {p}%</option>'
                          for p in PERCENTILES)
    results_link = quote(data_output.name, safe="")
    details = f'''<details><summary>Условия измерений и накладные расходы</summary>
<p>Страница: {settings['page_size']} модов. На мод — 3 версии, 6 файлов и 2 категории.
Прогрев: {settings['warmup_iterations']} × {settings['time_ms']} мс;
измерение: {settings['measurement_iterations']} × {settings['time_ms']} мс на комбинацию.</p>
<p>Используется код JpaModRepository и JpaFileRepository приложения, сравниваемый с JDBC/SQL.
До измерений проверяются совпадение объектов, страниц и результаты обновления счётчика.
Каждая попытка запускается в отдельных образах приложения и PostgreSQL; оба контейнера закреплены за CPU 0.
Перед каждой комбинацией база заполняется одинаковыми данными. JVM: 256 МБ heap;
память контейнеров: 1 ГБ для приложения и 512 МБ для PostgreSQL.</p>
<p>В задержку входят транзакция, SQL и преобразование данных. HTTP, Redis и S3 не измеряются.
PGDATA находится в tmpfs: задержки физического диска не оцениваются.
Читаются повторяющиеся записи с прогретыми буферами. Короткий прогрев требует осторожной интерпретации.</p>
<p>Пустой метод AverageTime: <strong>{number(overhead)} нс/операцию</strong>.
Ориентир задания — до 5 нс. SampleTime дополнительно включает работу таймера и выборки.</p>
{percentile_table({'Пустой метод · SampleTime': summary['empty:sample:']}, unit='нс', scale=1)}
<p>Выборок вне рекомендуемого диапазона 100 нс–50 мс: {outside}. Они включены в графики и таблицы.</p>
<p>Показанное время попыток включает подготовку контейнеров; первичная сборка образа в него не входит.
Счётчики учитывают вызовы @Benchmark. Подготовка и проверки выполняются отдельно; в очистке бизнес-операций нет.</p>
{phase_table(summary)}
<p>JVM: {escape(' / '.join(next(iter(rows.values()))[0]['jvm']))}.</p>
<pre>{escape(json.dumps(manifest['environment'],ensure_ascii=False,indent=2))}</pre></details>'''
    template = Template(Path(__file__).with_name("report_template.html").read_text())
    document = template.substitute(
        count=number(count, 0), samples=number(samples, 0), duration=f"{int(seconds // 60)} мин {int(seconds % 60)} с",
        controls=controls, sizes=sizes, percentiles=percentiles, panels='\n'.join(panels), details=details,
        results_link=escape(results_link),
        chart_data=script_json(chart_data(rows, settings, first_ms)),
        chart_script=Path(__file__).with_name("report_charts.js").read_text(encoding="utf-8"))
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(data_output, dict(schema_version=1, experiment=manifest, summary=summary, measurements=measurements))
    temporary = output.with_suffix(".html.tmp")
    temporary.write_text(document, encoding="utf-8")
    temporary.replace(output)
    return manifest, summary


def positive_count(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, default=ROOT / "build/lab03/results",
                        help="папка с experiment.json и measurements")
    parser.add_argument("--output", type=Path,
                        help="HTML-файл или папка (по умолчанию: <input>/report.html); итоговый JSON сохраняется рядом")
    minimum = parser.add_mutually_exclusive_group()
    minimum.add_argument("--minimum-trials", type=positive_count, default=1,
                         help="необязательный нижний порог; верхнего ограничения нет")
    minimum.add_argument("--require-complete", action="store_const", const=100, dest="minimum_trials",
                         help="совместимость: сокращение для --minimum-trials 100")
    args = parser.parse_args()
    directory = args.input.resolve()
    if directory.name == "experiment.json":
        directory = directory.parent
    output = args.output or directory / "report.html"
    if output.suffix.lower() != ".html":
        output = output / "report.html"
    try:
        manifest = json.loads((directory / "experiment.json").read_text())
        if len(manifest["trials"]) < args.minimum_trials:
            parser.error(f"Requested at least {args.minimum_trials} independent trials; collected {len(manifest['trials'])}")
        manifest, _ = build_report(directory, output.resolve())
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"Не удалось создать отчёт: {error}\n")
    print(f"Отчёт по {len(manifest['trials'])} прогонам: {output.resolve()}")
    print("Откройте этот HTML-файл в браузере. Доступ к интернету не требуется.")


if __name__ == "__main__":
    main()
