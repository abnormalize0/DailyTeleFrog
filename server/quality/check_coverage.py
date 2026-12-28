"""
Проверка многоуровневых порогов покрытия кода (`coverage.py` JSON) для `server/`.

Политика порогов (line + branch coverage):
- Tier 1 (критическое ядро): >= 95.0% по группе и >= 90.0% на каждый файл.
- Tier 2 (HTTP-граница и валидация): >= 85.0% по группе.
- Tier 3 (инфраструктура и точки входа): >= 70.0% по группе.
- Общий порог по `app/` (без тестов): >= 90.0%.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
import json
from pathlib import Path
import sys


@dataclass(frozen=True)
class TierSpec:
    """Описание уровня критичности и его порогов покрытия."""

    name: str
    min_group_pct: float
    min_file_pct: float | None
    patterns: tuple[str, ...]


OVERALL_APP_MIN_PCT = 90.0

TIERS: tuple[TierSpec, ...] = (
    TierSpec(
        name="Tier 1 (critical core)",
        min_group_pct=95.0,
        min_file_pct=90.0,
        patterns=(
            "app/backend.py",
            "app/request_status.py",
            "app/db/auth.py",
            "app/db/user.py",
            "app/db/article.py",
            "app/db/article_feed.py",
            "app/db/comment.py",
            "app/db/rows.py",
            "app/db/scheme/*.py",
            "app/api/schemas/*.py",
        ),
    ),
    TierSpec(
        name="Tier 2 (HTTP boundary)",
        min_group_pct=85.0,
        min_file_pct=None,
        patterns=(
            "app/api/api.py",
            "app/api/decorators.py",
            "app/api/errors.py",
            "app/api/registry.py",
            "app/api/shared.py",
            "app/api/text_rules.py",
            "app/api/validation.py",
            "app/api/routes/*.py",
        ),
    ),
    TierSpec(
        name="Tier 3 (infra & entrypoints)",
        min_group_pct=70.0,
        min_file_pct=None,
        patterns=(
            "app/api/openapi.py",
            "app/api/wsgi.py",
            "app/db/health.py",
            "app/db/init_db.py",
            "app/config.py",
            "app/log.py",
            "start.py",
        ),
    ),
)


@dataclass(frozen=True)
class FileCoverage:
    """Сводка покрытия одного файла из `coverage json`."""

    path: str
    covered: int
    total: int

    @property
    def pct(self) -> float:
        """Процент покрытия строк и веток файла."""
        if self.total == 0:
            return 100.0
        return (self.covered / self.total) * 100.0


def _normalize_cov_path(raw_path: str) -> str:
    """Нормализует путь файла из `coverage.json` к виду `app/...` или `start.py`."""
    posix = raw_path.replace("\\", "/")
    if posix.endswith("/start.py") or posix == "start.py":
        return "start.py"
    if "/app/" in posix:
        return "app/" + posix.rsplit("/app/", 1)[1]
    return posix.removeprefix("./")


def _classify_tier(rel_path: str) -> TierSpec | None:
    """Возвращает уровень критичности для файла или `None`, если не классифицирован."""
    for tier in TIERS:
        if any(fnmatch(rel_path, pattern) for pattern in tier.patterns):
            return tier
    return None


def _parse_coverage_files(raw_json: object) -> list[FileCoverage]:
    """Извлекает список метрик по файлам из разобранного `coverage.json`."""
    if not isinstance(raw_json, dict):
        raise ValueError("coverage.json должен содержать JSON-объект")
    files_obj = raw_json.get("files")
    if not isinstance(files_obj, dict) or not files_obj:
        raise ValueError("coverage.json не содержит непустого раздела 'files'")

    result: list[FileCoverage] = []
    for raw_path, entry in sorted(files_obj.items()):
        if not isinstance(raw_path, str) or not isinstance(entry, dict):
            continue
        summary = entry.get("summary")
        if not isinstance(summary, dict):
            continue
        covered_lines = int(summary.get("covered_lines", 0))
        num_statements = int(summary.get("num_statements", 0))
        covered_branches = int(summary.get("covered_branches", 0))
        num_branches = int(summary.get("num_branches", 0))
        result.append(
            FileCoverage(
                path=_normalize_cov_path(raw_path),
                covered=covered_lines + covered_branches,
                total=num_statements + num_branches,
            )
        )
    return result


def evaluate_coverage(raw_json: object) -> tuple[list[str], list[str]]:
    """Оценивает отчёт `coverage.json` по уровням и возвращает `(report, failures)`."""
    files = _parse_coverage_files(raw_json)
    by_tier: dict[str, list[FileCoverage]] = {tier.name: [] for tier in TIERS}
    unclassified: list[str] = []

    for item in files:
        tier = _classify_tier(item.path)
        if tier is None:
            unclassified.append(item.path)
        else:
            by_tier[tier.name].append(item)

    report: list[str] = []
    failures: list[str] = []

    if unclassified:
        failures.append(
            "Неклассифицированные файлы в coverage.json (добавьте в TIERS "
            f"quality/check_coverage.py): {', '.join(unclassified)}"
        )

    for tier in TIERS:
        items = by_tier[tier.name]
        cov = sum(i.covered for i in items)
        tot = sum(i.total for i in items)
        pct = 100.0 if tot == 0 else (cov / tot) * 100.0
        status = "OK" if pct >= tier.min_group_pct else "FAIL"
        report.append(
            f"[{status}] {tier.name}: {pct:.2f}% "
            f"(min {tier.min_group_pct:.0f}%, {cov}/{tot}, files={len(items)})"
        )
        if pct < tier.min_group_pct:
            failures.append(
                f"{tier.name}: {pct:.2f}% < {tier.min_group_pct:.0f}% ({cov}/{tot})"
            )
        if tier.min_file_pct is not None:
            for item in items:
                if item.total > 0 and item.pct < tier.min_file_pct:
                    failures.append(
                        f"{tier.name} file floor: {item.path} "
                        f"{item.pct:.2f}% < {tier.min_file_pct:.0f}% "
                        f"({item.covered}/{item.total})"
                    )

    app_items = [i for i in files if i.path.startswith("app/")]
    app_cov = sum(i.covered for i in app_items)
    app_tot = sum(i.total for i in app_items)
    app_pct = 100.0 if app_tot == 0 else (app_cov / app_tot) * 100.0
    overall_status = "OK" if app_pct >= OVERALL_APP_MIN_PCT else "FAIL"
    report.append(
        f"[{overall_status}] Overall app/: {app_pct:.2f}% "
        f"(min {OVERALL_APP_MIN_PCT:.0f}%, {app_cov}/{app_tot}, files={len(app_items)})"
    )
    if app_pct < OVERALL_APP_MIN_PCT:
        failures.append(
            f"Overall app/: {app_pct:.2f}% < {OVERALL_APP_MIN_PCT:.0f}% "
            f"({app_cov}/{app_tot})"
        )

    return report, failures


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI: проверяет пороги покрытия по JSON-файлу `coverage.py`."""
    args = sys.argv[1:] if argv is None else argv
    cov_path = Path(args[0]) if args else Path("coverage.json")
    if not cov_path.is_file():
        print(f"COVERAGE ERROR: файл не найден: {cov_path}", file=sys.stderr)
        return 1
    try:
        raw_json: object = json.loads(cov_path.read_text(encoding="utf-8"))
        report, failures = evaluate_coverage(raw_json)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"COVERAGE ERROR: {exc}", file=sys.stderr)
        return 1

    for line in report:
        print(line)
    if failures:
        print("\nCOVERAGE GATE FAILED:", file=sys.stderr)
        for err in failures:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("\nCOVERAGE GATE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
