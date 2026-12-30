#!/usr/bin/env python3
"""Pinned Lizard analysis of Kotlin production, test and BDD sources."""

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

MAX_CC = 10
SOURCE_ROOTS = ("src", "layers/business-logic/src", "layers/data-access/src", "layers/ui/src")
HALSTEAD_MEASURES = {
    "n1": "distinct_operators", "n2": "distinct_operands",
    "N1": "total_operators", "N2": "total_operands",
    "vocabulary": "vocabulary", "length": "length", "calculated_length": "calculated_length",
    "volume": "volume", "difficulty": "difficulty", "effort": "effort",
    "time": "time", "bugs": "bugs",
}


def source_files(root):
    return sorted({
        path for name in SOURCE_ROOTS for path in (root / name).rglob("*")
        if path.is_file() and path.suffix in (".kt", ".kts")
    })


def analyze_sources(root):
    import lizard
    from lizard_ext.halstead_classifier import HalsteadClassifier
    from lizard_languages.kotlin import KotlinReader

    class KotlinHalsteadClassifier(HalsteadClassifier):
        # Use Kotlin keywords instead of the extension's generic C-family list.
        keyword_operators = frozenset({
            "as", "as?", "break", "class", "continue", "do", "else", "for", "fun", "if",
            "in", "!in", "interface", "is", "!is", "object", "package", "return", "super",
            "this", "throw", "try", "typealias", "typeof", "val", "var", "when", "while",
            "catch", "finally", "import",
        })
        literal_keywords = frozenset({"true", "false", "null"})

        def classify(self, token):
            if token.startswith("`") and token.endswith("`"):
                return self.OPERAND
            return super().classify(token)

    root = Path(root).resolve()
    paths = source_files(root)
    if not paths:
        raise ValueError("No Kotlin sources found; refusing an empty analysis")
    extensions = lizard.get_extensions(["halstead"])
    # Preserve Kotlin multiword identifiers and multiline literals as single
    # tokens, extending Lizard without replacing its parser or metrics engine.
    original_tokens = KotlinReader.generate_tokens
    original_classifier = getattr(KotlinReader, "halstead_classifier", None)
    KotlinReader.halstead_classifier = KotlinHalsteadClassifier()
    KotlinReader.generate_tokens = staticmethod(
        lambda source_code, addition="", token_class=None: original_tokens(
            source_code, addition=r'|`[^`\r\n]+`|"""[\s\S]*?"""' + addition, token_class=token_class))
    try:
        results = list(lizard.analyze([str(path) for path in paths], exts=extensions, use_gitignore=False))
    finally:
        KotlinReader.generate_tokens = staticmethod(original_tokens)
        if original_classifier is None:
            del KotlinReader.halstead_classifier
        else:
            KotlinReader.halstead_classifier = original_classifier
    files, functions = [], []
    digest = hashlib.sha256()
    for result in results:
        path = Path(result.filename)
        name = path.relative_to(root).as_posix()
        content = path.read_bytes()
        digest.update(name.encode("utf-8") + b"\0" + content + b"\0")
        files.append({"path": name, "sha256": hashlib.sha256(content).hexdigest(),
                      "functions": len(result.function_list), "nloc": result.nloc})
        for function in result.function_list:
            halstead = {}
            for key, attribute in HALSTEAD_MEASURES.items():
                value = getattr(function.halstead, attribute)
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"Invalid Halstead {key}: {name}:{function.start_line}")
                halstead[key] = round(value, 6) if isinstance(value, float) else value
            functions.append({
                "path": name, "name": function.name, "start_line": function.start_line,
                "end_line": function.end_line, "nloc": function.nloc,
                "cyclomatic_complexity": function.cyclomatic_complexity, "halstead": halstead,
            })
    if len(files) != len(paths) or not functions:
        raise ValueError("Incomplete analysis or no Kotlin functions found")
    violations = [function for function in functions if function["cyclomatic_complexity"] > MAX_CC]
    return {
        "schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
        "analyzer": {"name": "Lizard", "version": importlib.metadata.version("lizard"),
                     "extensions": ["halstead"], "language": "Kotlin",
                     "adapter": "Kotlin keywords/literals, multiword backtick identifiers and raw strings",
                     "adapter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
        "status": "failed" if violations else "passed", "max_allowed_cc": MAX_CC,
        "source_sha256": digest.hexdigest(), "files": files, "functions": functions,
        "summary": {
            "files": len(files), "functions": len(functions),
            "max_cc": max(function["cyclomatic_complexity"] for function in functions),
            "cc_violations": len(violations),
            "mean_halstead_volume": round(sum(f["halstead"]["volume"] for f in functions) / len(functions), 6),
            "max_halstead_volume": max(f["halstead"]["volume"] for f in functions),
        },
        "violations": violations,
    }


def location(function):
    return f'{function["path"]}:{function["start_line"]} {function["name"]}'


def complexity_violation(function):
    return f'{location(function)}: CC={function["cyclomatic_complexity"]} > {MAX_CC}'


def markdown_table(functions):
    lines = ["| Функция | CC | V | D | E |", "| --- | ---: | ---: | ---: | ---: |"]
    for function in functions:
        label = location(function).replace("|", "\\|").replace("\n", " ")
        h = function["halstead"]
        lines.append(f'| {label} | {function["cyclomatic_complexity"]} | {h["volume"]:.2f} '
                     f'| {h["difficulty"]:.2f} | {h["effort"]:.2f} |')
    return "\n".join(lines)


def write_reports(report, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    columns = ["path", "name", "start_line", "end_line", "nloc", "cyclomatic_complexity", *HALSTEAD_MEASURES]
    with (output / "metrics.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for function in report["functions"]:
            writer.writerow({**{key: value for key, value in function.items() if key != "halstead"},
                             **function["halstead"]})
    violations = report["violations"]
    suite = ET.Element("testsuite", name="lab07.metrics", tests="2",
                       failures=str(int(bool(violations))), errors="0", skipped="0")
    cc_case = ET.SubElement(suite, "testcase", classname="lab07.metrics", name="Cyclomatic complexity <= 10")
    if violations:
        details = [complexity_violation(function) for function in violations]
        message = details[0]
        if len(violations) == 1:
            cc_case.set("file", violations[0]["path"])
        else:
            message += f" (+{len(violations) - 1} more)"
        ET.SubElement(cc_case, "failure", message=message).text = "\n".join(details)
    ET.SubElement(suite, "testcase", classname="lab07.metrics", name="Halstead metrics calculated for every function")
    ET.ElementTree(suite).write(output / "metrics.xml", encoding="utf-8", xml_declaration=True)
    summary = report["summary"]
    by_cc = sorted(report["functions"], key=lambda f: (-f["cyclomatic_complexity"], f["path"], f["start_line"]))[:20]
    by_volume = sorted(report["functions"], key=lambda f: (-f["halstead"]["volume"], f["path"], f["start_line"]))[:20]
    text = (
        f'# Метрики Kotlin — ЛР №7\n\n'
        f'Lizard {report["analyzer"]["version"]}, расширение halstead. Дата: {report["generated_at"]}.\n\n'
        f'Проверены {summary["files"]} файлов и {summary["functions"]} функций, включая тесты и BDD. '
        f'Максимальная CC: **{summary["max_cc"]}**, предел: **{MAX_CC}**, нарушений: **{summary["cc_violations"]}**.\n\n'
        f'SHA-256 исходников: {report["source_sha256"]}.\n\n'
        'Полные результаты и исходные счётчики n1, n2, N1, N2: [JSON](metrics.json), [CSV](metrics.csv). '
        'Холстед рассчитывается без порога: задание не задаёт предельных значений. '
        'Дополнительная проверка CC по Kotlin AST выполняется Detekt с тем же пределом 10.\n\n'
        '## Функции с наибольшей цикломатической сложностью\n\n' + markdown_table(by_cc) + '\n\n'
        '## Функции с наибольшим объёмом Холстеда\n\n' + markdown_table(by_volume) + '\n'
    )
    (output / "metrics.md").write_text(text, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = analyze_sources(args.root)
    write_reports(report, args.output)
    for function in report["violations"]:
        print(complexity_violation(function), file=sys.stderr)
    print(f'Kotlin: {report["summary"]["files"]} files, {report["summary"]["functions"]} functions; '
          f'max CC={report["summary"]["max_cc"]}, violations={report["summary"]["cc_violations"]}')
    return int(bool(report["violations"]))


if __name__ == "__main__":
    sys.exit(main())
