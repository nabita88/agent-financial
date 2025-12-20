#!/usr/bin/env python3
"""Aggregate and audit the Repository-vs-Text-to-SQL experiment.

The default ``reference`` mode replays 50 case-level verdicts transcribed from
an authoritative source workbook. It does not call an external LLM or a
production database. The normalized JSON and the sanitized CSV transcription
must agree cell-for-cell before the published aggregate table is accepted.

For a fresh evaluation, fill ``experiments/data/live_results_template.csv`` and
run ``--mode live``. Live results are aggregated as supplied and are never
forced to match the reference targets.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import sys
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

EXPERIMENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EXPERIMENT_DIR.parent
DEFAULT_DATASET = EXPERIMENT_DIR / "data" / "repository_vs_text2sql_50.json"
DEFAULT_SOURCE_CSV = EXPERIMENT_DIR / "data" / "repository_vs_text2sql_source.csv"
DEFAULT_OUTPUT_DIR = EXPERIMENT_DIR / "artifacts"

CATEGORY_LABELS: "OrderedDict[str, str]" = OrderedDict(
    [
        ("simple_lookup", "단순 조회"),
        ("business_ambiguity", "비즈니스 모호성"),
        ("repository_undefined", "Repository 미정의"),
    ]
)
SOURCE_CATEGORY_MAP = {
    "단순조회": "simple_lookup",
    "비즈니스 모호성": "business_ambiguity",
    "RP 미정의": "repository_undefined",
}
SOURCE_COLUMNS = [
    "No",
    "구분",
    "쿼리",
    "Answer",
    "RP출력",
    "LLM출력",
    "RP",
    "LLM",
    "RP사유",
    "LLM사유",
]


class BenchmarkError(ValueError):
    """Raised when benchmark input or verification is invalid."""


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: int
    source_category: str
    category: str
    query: str
    expected_answer: str
    repository_answer: str
    text2sql_answer: str
    repository_correct: bool
    text2sql_correct: bool
    repository_note: str = ""
    text2sql_note: str = ""


@dataclass(frozen=True)
class CategoryResult:
    key: str
    label: str
    query_count: int
    repository_correct: int
    text2sql_correct: int
    repository_accuracy: float
    text2sql_accuracy: float
    delta_pp: float


def _as_bool(value: Any, *, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "pass", "yes", "y"}:
            return True
        if normalized in {"0", "false", "fail", "no", "n"}:
            return False
    raise BenchmarkError(f"{field} must be a boolean/PASS/FAIL value: {value!r}")


def _display_accuracy(correct: int, total: int) -> float:
    return round((correct / total) * 100.0, 1) if total else 0.0


def _display_delta(repository_accuracy: float, text2sql_accuracy: float) -> float:
    # The portfolio table subtracts the displayed one-decimal percentages.
    return round(repository_accuracy - text2sql_accuracy, 1)


def _source_label_for(category: str) -> str:
    for label, key in SOURCE_CATEGORY_MAP.items():
        if key == category:
            return label
    raise BenchmarkError(f"No source label for category: {category}")


def load_dataset(path: Path = DEFAULT_DATASET) -> tuple[dict[str, Any], list[BenchmarkCase]]:
    if not path.exists():
        raise BenchmarkError(f"Dataset not found: {path}")

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise BenchmarkError("Dataset must be an object with a 'cases' array")

    metadata = raw.get("metadata") or {}
    cases: list[BenchmarkCase] = []
    seen_ids: set[int] = set()

    for index, item in enumerate(raw["cases"], start=1):
        if not isinstance(item, dict):
            raise BenchmarkError(f"Case #{index} must be an object")
        try:
            case_id = int(item["case_id"])
            category = str(item["category"]).strip()
            query = str(item["query"]).strip()
        except (KeyError, TypeError, ValueError) as exc:
            raise BenchmarkError(f"Invalid required field in case #{index}") from exc

        if case_id in seen_ids:
            raise BenchmarkError(f"Duplicate case_id: {case_id}")
        seen_ids.add(case_id)
        if category not in CATEGORY_LABELS:
            raise BenchmarkError(f"Unknown category for case {case_id}: {category}")
        if not query:
            raise BenchmarkError(f"Empty query for case {case_id}")

        source_category = str(item.get("source_category") or _source_label_for(category)).strip()
        if SOURCE_CATEGORY_MAP.get(source_category) != category:
            raise BenchmarkError(
                f"Case {case_id} source_category/category mismatch: "
                f"{source_category!r} -> {category!r}"
            )

        cases.append(
            BenchmarkCase(
                case_id=case_id,
                source_category=source_category,
                category=category,
                query=query,
                expected_answer=str(item.get("expected_answer", "")),
                repository_answer=str(item.get("repository_answer", "")),
                text2sql_answer=str(item.get("text2sql_answer", "")),
                repository_correct=_as_bool(
                    item.get("repository_correct"),
                    field=f"case {case_id}.repository_correct",
                ),
                text2sql_correct=_as_bool(
                    item.get("text2sql_correct"),
                    field=f"case {case_id}.text2sql_correct",
                ),
                repository_note=str(item.get("repository_note", "")),
                text2sql_note=str(item.get("text2sql_note", "")),
            )
        )

    cases.sort(key=lambda case: case.case_id)
    expected_ids = list(range(1, len(cases) + 1))
    actual_ids = [case.case_id for case in cases]
    if actual_ids != expected_ids:
        raise BenchmarkError(
            f"Case IDs must be contiguous 1..{len(cases)}; got {actual_ids}"
        )
    return metadata, cases


def load_source_csv(path: Path = DEFAULT_SOURCE_CSV) -> list[dict[str, str]]:
    if not path.exists():
        raise BenchmarkError(f"Source CSV not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if list(reader.fieldnames or []) != SOURCE_COLUMNS:
            raise BenchmarkError(
                "Source CSV columns do not match the workbook transcription: "
                f"expected {SOURCE_COLUMNS}, got {reader.fieldnames}"
            )
        return [{key: (value or "") for key, value in row.items()} for row in reader]


def verify_source_transcription(
    cases: Sequence[BenchmarkCase], source_rows: Sequence[Mapping[str, str]]
) -> None:
    if len(source_rows) != len(cases):
        raise BenchmarkError(
            f"Source transcription row count mismatch: {len(source_rows)} != {len(cases)}"
        )

    errors: list[str] = []
    for case, row in zip(cases, source_rows):
        try:
            source_id = int(str(row.get("No", "")).strip())
        except ValueError:
            errors.append(f"row for case {case.case_id}: invalid No={row.get('No')!r}")
            continue

        comparisons = {
            "case_id": (source_id, case.case_id),
            "source_category": (str(row.get("구분", "")).strip(), case.source_category),
            "category": (
                SOURCE_CATEGORY_MAP.get(str(row.get("구분", "")).strip()),
                case.category,
            ),
            "query": (str(row.get("쿼리", "")), case.query),
            "expected_answer": (str(row.get("Answer", "")), case.expected_answer),
            "repository_answer": (str(row.get("RP출력", "")), case.repository_answer),
            "text2sql_answer": (str(row.get("LLM출력", "")), case.text2sql_answer),
            "repository_correct": (
                _as_bool(row.get("RP", ""), field=f"source case {case.case_id}.RP"),
                case.repository_correct,
            ),
            "text2sql_correct": (
                _as_bool(row.get("LLM", ""), field=f"source case {case.case_id}.LLM"),
                case.text2sql_correct,
            ),
            "repository_note": (str(row.get("RP사유", "")), case.repository_note),
            "text2sql_note": (str(row.get("LLM사유", "")), case.text2sql_note),
        }
        for field, (source_value, normalized_value) in comparisons.items():
            if source_value != normalized_value:
                errors.append(
                    f"case {case.case_id}.{field}: source={source_value!r}, "
                    f"dataset={normalized_value!r}"
                )

    if errors:
        preview = errors[:20]
        suffix = "" if len(errors) <= 20 else f"\n... {len(errors) - 20} more"
        raise BenchmarkError(
            "Source CSV and normalized dataset differ:\n- "
            + "\n- ".join(preview)
            + suffix
        )


def load_live_verdicts(path: Path) -> dict[int, dict[str, Any]]:
    if not path.exists():
        raise BenchmarkError(f"Verdict file not found: {path}")

    overrides: dict[int, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"case_id", "repository_correct", "text2sql_correct"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise BenchmarkError(f"Verdict CSV is missing columns: {sorted(missing)}")

        for row_number, row in enumerate(reader, start=2):
            try:
                case_id = int((row.get("case_id") or "").strip())
            except ValueError as exc:
                raise BenchmarkError(f"Invalid case_id at verdict row {row_number}") from exc
            if case_id in overrides:
                raise BenchmarkError(f"Duplicate verdict for case_id {case_id}")

            overrides[case_id] = {
                "repository_correct": _as_bool(
                    row.get("repository_correct"),
                    field=f"verdict row {row_number}.repository_correct",
                ),
                "text2sql_correct": _as_bool(
                    row.get("text2sql_correct"),
                    field=f"verdict row {row_number}.text2sql_correct",
                ),
                "repository_answer": row.get("repository_answer", ""),
                "text2sql_answer": row.get("text2sql_answer", ""),
                "repository_note": row.get("repository_note", ""),
                "text2sql_note": row.get("text2sql_note", ""),
            }
    return overrides


def apply_live_verdicts(
    cases: Sequence[BenchmarkCase], overrides: Mapping[int, Mapping[str, Any]]
) -> list[BenchmarkCase]:
    expected_ids = {case.case_id for case in cases}
    override_ids = set(overrides)
    missing = expected_ids - override_ids
    extra = override_ids - expected_ids
    if missing or extra:
        details: list[str] = []
        if missing:
            details.append(f"missing case_ids={sorted(missing)}")
        if extra:
            details.append(f"unknown case_ids={sorted(extra)}")
        raise BenchmarkError("Verdict coverage mismatch: " + "; ".join(details))

    updated: list[BenchmarkCase] = []
    for case in cases:
        item = overrides[case.case_id]
        updated.append(
            replace(
                case,
                repository_correct=bool(item["repository_correct"]),
                text2sql_correct=bool(item["text2sql_correct"]),
                repository_answer=str(item.get("repository_answer") or case.repository_answer),
                text2sql_answer=str(item.get("text2sql_answer") or case.text2sql_answer),
                repository_note=str(item.get("repository_note") or case.repository_note),
                text2sql_note=str(item.get("text2sql_note") or case.text2sql_note),
            )
        )
    return updated


def aggregate(cases: Sequence[BenchmarkCase]) -> tuple[list[CategoryResult], CategoryResult]:
    category_results: list[CategoryResult] = []
    for key, label in CATEGORY_LABELS.items():
        selected = [case for case in cases if case.category == key]
        repository_correct = sum(case.repository_correct for case in selected)
        text2sql_correct = sum(case.text2sql_correct for case in selected)
        repository_accuracy = _display_accuracy(repository_correct, len(selected))
        text2sql_accuracy = _display_accuracy(text2sql_correct, len(selected))
        category_results.append(
            CategoryResult(
                key=key,
                label=label,
                query_count=len(selected),
                repository_correct=repository_correct,
                text2sql_correct=text2sql_correct,
                repository_accuracy=repository_accuracy,
                text2sql_accuracy=text2sql_accuracy,
                delta_pp=_display_delta(repository_accuracy, text2sql_accuracy),
            )
        )

    total = len(cases)
    repository_correct = sum(case.repository_correct for case in cases)
    text2sql_correct = sum(case.text2sql_correct for case in cases)
    repository_accuracy = _display_accuracy(repository_correct, total)
    text2sql_accuracy = _display_accuracy(text2sql_correct, total)
    overall = CategoryResult(
        key="overall",
        label="전체",
        query_count=total,
        repository_correct=repository_correct,
        text2sql_correct=text2sql_correct,
        repository_accuracy=repository_accuracy,
        text2sql_accuracy=text2sql_accuracy,
        delta_pp=_display_delta(repository_accuracy, text2sql_accuracy),
    )
    return category_results, overall


def verify_published_targets(
    category_results: Sequence[CategoryResult],
    overall: CategoryResult,
    published_targets: Mapping[str, Any],
) -> None:
    actual = {result.key: result for result in [*category_results, overall]}
    errors: list[str] = []
    for key, target in published_targets.items():
        if key not in actual:
            errors.append(f"target contains unknown category: {key}")
            continue
        result = actual[key]
        checks = {
            "query_count": result.query_count,
            "repository_correct": result.repository_correct,
            "text2sql_correct": result.text2sql_correct,
            "repository_accuracy": result.repository_accuracy,
            "text2sql_accuracy": result.text2sql_accuracy,
            "delta_pp": result.delta_pp,
        }
        for field, value in checks.items():
            if field in target and target[field] != value:
                errors.append(f"{key}.{field}: expected {target[field]!r}, got {value!r}")
    if errors:
        raise BenchmarkError("Published target verification failed:\n- " + "\n- ".join(errors))


def _result_to_dict(result: CategoryResult) -> dict[str, Any]:
    return {
        "key": result.key,
        "label": result.label,
        "query_count": result.query_count,
        "repository_correct": result.repository_correct,
        "repository_accuracy": result.repository_accuracy,
        "text2sql_correct": result.text2sql_correct,
        "text2sql_accuracy": result.text2sql_accuracy,
        "delta_pp": result.delta_pp,
    }


def display_path(path: Path | None) -> str | None:
    if path is None:
        return None
    resolved = path.resolve()
    try:
        return resolved.relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _failure_rows(cases: Sequence[BenchmarkCase]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        if not case.repository_correct:
            rows.append(
                {
                    "case_id": case.case_id,
                    "method": "Repository",
                    "category": case.category,
                    "query": case.query,
                    "reason": case.repository_note,
                }
            )
        if not case.text2sql_correct:
            rows.append(
                {
                    "case_id": case.case_id,
                    "method": "Text-to-SQL",
                    "category": case.category,
                    "query": case.query,
                    "reason": case.text2sql_note,
                }
            )
    return rows


def build_summary(
    *,
    metadata: Mapping[str, Any],
    category_results: Sequence[CategoryResult],
    overall: CategoryResult,
    cases: Sequence[BenchmarkCase],
    mode: str,
    source_dataset: Path,
    source_csv: Path | None,
    verdict_file: Path | None,
    target_match: bool | None,
    source_match: bool | None,
) -> dict[str, Any]:
    if mode == "reference":
        claim_scope = str(metadata.get("claim_scope") or "Source-workbook verdict replay.")
    else:
        claim_scope = (
            "Fresh verdict aggregation supplied by the user; published targets are not enforced."
        )
    return {
        "benchmark": metadata.get("title", "Repository vs Text-to-SQL"),
        "evaluation_mode": mode,
        "reference_evaluation_mode": metadata.get("evaluation_mode"),
        "claim_scope": claim_scope,
        "comparison_model": metadata.get("comparison_model", "Text-to-SQL"),
        "comparison_model_note": metadata.get("comparison_model_note", ""),
        "provenance": metadata.get("provenance", ""),
        "source": metadata.get("source", {}),
        "source_dataset": display_path(source_dataset),
        "source_csv": display_path(source_csv),
        "verdict_file": display_path(verdict_file),
        "source_transcription_match": source_match,
        "total_queries": overall.query_count,
        "categories": [_result_to_dict(result) for result in category_results],
        "overall": _result_to_dict(overall),
        "failure_count": {
            "repository": sum(not case.repository_correct for case in cases),
            "text2sql": sum(not case.text2sql_correct for case in cases),
        },
        "failures": _failure_rows(cases),
        "published_target_match": target_match,
        "hybrid_rationale": (
            "Repository-first for predefined business rules; Text-to-SQL fallback for "
            "Repository-undefined queries."
        ),
    }


def write_results_csv(path: Path, cases: Sequence[BenchmarkCase]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "case_id",
        "source_category",
        "category",
        "category_label",
        "query",
        "expected_answer",
        "repository_answer",
        "text2sql_answer",
        "repository_correct",
        "text2sql_correct",
        "repository_note",
        "text2sql_note",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for case in cases:
            writer.writerow(
                {
                    "case_id": case.case_id,
                    "source_category": case.source_category,
                    "category": case.category,
                    "category_label": CATEGORY_LABELS[case.category],
                    "query": case.query,
                    "expected_answer": case.expected_answer,
                    "repository_answer": case.repository_answer,
                    "text2sql_answer": case.text2sql_answer,
                    "repository_correct": "PASS" if case.repository_correct else "FAIL",
                    "text2sql_correct": "PASS" if case.text2sql_correct else "FAIL",
                    "repository_note": case.repository_note,
                    "text2sql_note": case.text2sql_note,
                }
            )


def _format_pp(value: float) -> str:
    return f"{value:+.1f}%p".replace("+0.0", "0.0")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_markdown_report(
    path: Path,
    summary: Mapping[str, Any],
    *,
    dataset_hash: str,
    source_csv_hash: str | None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in [*summary["categories"], summary["overall"]]:
        rows.append(
            "| {label} | {query_count} | {repository_correct} ({repository_accuracy:.1f}%) "
            "| {text2sql_correct} ({text2sql_accuracy:.1f}%) | {delta} |".format(
                **item, delta=_format_pp(float(item["delta_pp"]))
            )
        )

    source = summary.get("source") or {}
    source_lines = [
        f"- Source sheet/range: `{source.get('sheet', 'unknown')}!{source.get('range', 'unknown')}`",
        f"- Source workbook SHA-256: `{source.get('sha256', 'unknown')}`",
        f"- Sanitized source CSV SHA-256: `{source_csv_hash or 'not checked'}`",
        f"- Normalized dataset SHA-256: `{dataset_hash}`",
        f"- Source transcription check: **{'PASS' if summary.get('source_transcription_match') else 'not checked'}**",
    ]

    failures = summary.get("failures") or []
    failure_lines = []
    for failure in failures:
        query = str(failure.get("query") or "").replace("\n", " ").replace("|", "\\|")
        reason = (
            str(failure.get("reason") or "사유 미기재")
            .strip()
            .replace("\n", " ")
            .replace("|", "\\|")
        )
        failure_lines.append(
            f"| {failure['case_id']} | {failure['method']} | {query} | {reason} |"
        )

    target_note = "PASS" if summary.get("published_target_match") is True else "not checked"
    text = f"""# Repository vs Text-to-SQL Benchmark Report

## Claim scope

- Mode: `{summary['evaluation_mode']}`
- Comparison target: `{summary['comparison_model']}`
- Query count: **{summary['total_queries']}**
- Published aggregate target verification: **{target_note}**
{chr(10).join(source_lines)}

> {summary['claim_scope']}

**Source provenance:** {summary.get('provenance') or 'Not specified.'}

**Model-label note:** {summary.get('comparison_model_note') or 'Not specified.'}

## Result

| 분류 | 쿼리 수 | Repository | Text-to-SQL | Repository − LLM |
|---|---:|---:|---:|---:|
{chr(10).join(rows)}

## Failed cases recorded in the source workbook

- Repository failures: **{summary['failure_count']['repository']}**
- Text-to-SQL failures: **{summary['failure_count']['text2sql']}**

| Case | Method | Query | Recorded reason |
|---:|---|---|---|
{chr(10).join(failure_lines)}

## Interpretation

Repository가 사전 정의한 업무 규칙을 포함하는 범위에서는 높은 정확도를 보였고,
Repository에 정의되지 않은 영역에서는 Text-to-SQL이 상대적으로 우세했습니다.
따라서 이 결과는 **Repository 우선 + Text-to-SQL 폴백** 구조의 근거로 사용합니다.

## Reproduction

```bash
python -m experiments.repository_vs_text2sql_benchmark
```

Reference mode는 외부 API나 운영 DB를 호출하지 않습니다. 새로운 모델 또는 데이터베이스
결과를 평가할 때는 `experiments/data/live_results_template.csv`를 채운 뒤 다음을 사용합니다.

```bash
python -m experiments.repository_vs_text2sql_benchmark \\
  --mode live \\
  --verdicts experiments/data/live_results_template.csv \\
  --output-dir experiments/artifacts/live
```
"""
    path.write_text(text, encoding="utf-8")


def write_svg_chart(
    path: Path,
    category_results: Sequence[CategoryResult],
    overall: CategoryResult,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    results = [*category_results, overall]
    width, height = 1120, 640
    left, top, chart_height = 90, 100, 360
    baseline = top + chart_height
    max_value = max(result.query_count for result in results)
    group_width = 235
    bar_width = 54
    gap = 16

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#0f1726"/>',
        '<text x="60" y="52" fill="#f5f7fb" font-size="30" font-family="sans-serif" font-weight="700">Repository vs Text-to-SQL</text>',
        '<text x="60" y="82" fill="#aab4c5" font-size="16" font-family="sans-serif">50-query source-workbook verdict replay</text>',
        f'<line x1="{left}" y1="{baseline}" x2="{width-45}" y2="{baseline}" stroke="#64748b" stroke-width="1"/>',
    ]

    for tick in range(0, max_value + 1, 5):
        y = baseline - (tick / max_value) * chart_height
        svg.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width-45}" y2="{y:.1f}" stroke="#24324a" stroke-width="1"/>'
        )
        svg.append(
            f'<text x="{left-18}" y="{y+5:.1f}" text-anchor="end" fill="#8f9bb0" font-size="13" font-family="sans-serif">{tick}</text>'
        )

    for index, result in enumerate(results):
        center = left + 85 + index * group_width
        repo_height = (result.repository_correct / max_value) * chart_height
        llm_height = (result.text2sql_correct / max_value) * chart_height
        repo_x = center - bar_width - gap / 2
        llm_x = center + gap / 2
        repo_y = baseline - repo_height
        llm_y = baseline - llm_height
        svg.extend(
            [
                f'<rect x="{repo_x:.1f}" y="{repo_y:.1f}" width="{bar_width}" height="{repo_height:.1f}" rx="3" fill="#dda93f"/>',
                f'<rect x="{llm_x:.1f}" y="{llm_y:.1f}" width="{bar_width}" height="{llm_height:.1f}" rx="3" fill="#5c6d8a"/>',
                f'<text x="{repo_x + bar_width/2:.1f}" y="{repo_y-9:.1f}" text-anchor="middle" fill="#f5f7fb" font-size="15" font-family="sans-serif">{result.repository_correct}</text>',
                f'<text x="{llm_x + bar_width/2:.1f}" y="{llm_y-9:.1f}" text-anchor="middle" fill="#f5f7fb" font-size="15" font-family="sans-serif">{result.text2sql_correct}</text>',
                f'<text x="{center:.1f}" y="{baseline+34}" text-anchor="middle" fill="#d7dce5" font-size="16" font-family="sans-serif">{html.escape(result.label)}</text>',
                f'<text x="{center:.1f}" y="{baseline+56}" text-anchor="middle" fill="#8490a5" font-size="13" font-family="sans-serif">({result.query_count}건)</text>',
            ]
        )

    svg.extend(
        [
            '<rect x="720" y="34" width="16" height="16" rx="2" fill="#dda93f"/>',
            '<text x="744" y="48" fill="#d7dce5" font-size="14" font-family="sans-serif">사전 정의 Repository</text>',
            '<rect x="900" y="34" width="16" height="16" rx="2" fill="#5c6d8a"/>',
            '<text x="924" y="48" fill="#d7dce5" font-size="14" font-family="sans-serif">LLM / Text-to-SQL</text>',
            '<rect x="60" y="545" width="1000" height="62" rx="10" fill="#1b2a44" stroke="#dda93f" stroke-width="1.5"/>',
            f'<text x="560" y="582" text-anchor="middle" fill="#f5f7fb" font-size="20" font-family="sans-serif">전체 정확도 {overall.repository_accuracy:.1f}% vs {overall.text2sql_accuracy:.1f}% (Repository {overall.delta_pp:+.1f}%p)</text>',
            '</svg>',
        ]
    )
    path.write_text("\n".join(svg), encoding="utf-8")


def print_console(category_results: Sequence[CategoryResult], overall: CategoryResult) -> None:
    print("Repository vs Text-to-SQL benchmark")
    print("=" * 86)
    print(f"{'Category':<24} {'N':>4} {'Repository':>18} {'Text-to-SQL':>18} {'Delta':>12}")
    print("-" * 86)
    for result in [*category_results, overall]:
        repo = f"{result.repository_correct}/{result.query_count} ({result.repository_accuracy:.1f}%)"
        llm = f"{result.text2sql_correct}/{result.query_count} ({result.text2sql_accuracy:.1f}%)"
        print(
            f"{result.label:<24} {result.query_count:>4} {repo:>18} "
            f"{llm:>18} {_format_pp(result.delta_pp):>12}"
        )


def write_outputs(
    output_dir: Path,
    *,
    cases: Sequence[BenchmarkCase],
    summary: Mapping[str, Any],
    category_results: Sequence[CategoryResult],
    overall: CategoryResult,
    dataset_hash: str,
    source_csv_hash: str | None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    write_results_csv(output_dir / "repository_vs_text2sql_results.csv", cases)
    (output_dir / "repository_vs_text2sql_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_markdown_report(
        output_dir / "repository_vs_text2sql_report.md",
        summary,
        dataset_hash=dataset_hash,
        source_csv_hash=source_csv_hash,
    )
    write_svg_chart(
        output_dir / "repository_vs_text2sql_chart.svg",
        category_results,
        overall,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Aggregate the 50-query Repository-vs-Text-to-SQL benchmark."
    )
    parser.add_argument(
        "--mode",
        choices=("reference", "live"),
        default="reference",
        help="reference=replay source-workbook verdicts; live=aggregate supplied verdict CSV",
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--source-csv",
        type=Path,
        default=DEFAULT_SOURCE_CSV,
        help="Sanitized cell-value transcription of the source workbook",
    )
    parser.add_argument("--verdicts", type=Path, help="Required for --mode live")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Validate and print results without rewriting artifacts",
    )
    return parser.parse_args(argv)


def run(argv: Sequence[str] | None = None) -> dict[str, Any]:
    args = parse_args(argv)
    metadata, cases = load_dataset(args.dataset)
    verdict_file: Path | None = None
    source_match: bool | None = None

    if args.mode == "reference":
        verify_source_transcription(cases, load_source_csv(args.source_csv))
        source_match = True
    else:
        if args.verdicts is None:
            raise BenchmarkError("--verdicts is required when --mode live")
        verdict_file = args.verdicts
        cases = apply_live_verdicts(cases, load_live_verdicts(args.verdicts))

    category_results, overall = aggregate(cases)
    published_targets = metadata.get("published_targets") or {}
    target_match: bool | None = None

    if args.mode == "reference":
        verify_published_targets(category_results, overall, published_targets)
        target_match = True

    summary = build_summary(
        metadata=metadata,
        category_results=category_results,
        overall=overall,
        cases=cases,
        mode=args.mode,
        source_dataset=args.dataset,
        source_csv=args.source_csv if args.mode == "reference" else None,
        verdict_file=verdict_file,
        target_match=target_match,
        source_match=source_match,
    )

    print_console(category_results, overall)
    if args.mode == "reference":
        print("\nSource transcription verification: PASS")
        print("Published aggregate verification: PASS")
    else:
        print("\nPublished targets were not enforced for live verdicts.")

    if not args.verify_only:
        write_outputs(
            args.output_dir,
            cases=cases,
            summary=summary,
            category_results=category_results,
            overall=overall,
            dataset_hash=sha256_file(args.dataset),
            source_csv_hash=(sha256_file(args.source_csv) if args.mode == "reference" else None),
        )
        print(f"Artifacts written to: {args.output_dir}")
    return summary


def main() -> int:
    try:
        run()
    except BenchmarkError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
