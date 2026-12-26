"""
Fail-closed валидатор структурированного JSON-вердикта ревьюера
(`spec_review` и `diff_review`) с привязкой `target_fingerprint`
к текущему состоянию спеки или рабочего дерева git.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from guard_git import get_repo_root_and_prefix
from spec_guard import (
    compute_diff_fingerprint,
    compute_spec_fingerprint,
    validate_change_slug,
)

VALID_MODES = frozenset({"spec_review", "diff_review"})
VALID_VERDICTS = frozenset({"APPROVE", "REJECT"})
VALID_AC_STATUSES = frozenset({"PASS", "FAIL", "INSUFFICIENT_EVIDENCE"})
VALID_SEVERITIES = frozenset({"BLOCKER", "MAJOR", "MINOR"})
BLOCKING_SEVERITIES = frozenset({"BLOCKER", "MAJOR"})
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
AC_OR_REQ_RE = re.compile(r"\b(?:AC-\d+|REQ-[A-Z]+-\d+)\b")


def _require_non_empty_str(mapping: dict[object, object], key: str) -> str | None:
    """Извлекает обязательную непустую строку из JSON-объекта."""
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _validate_acceptance(
    raw_items: object,
    allow_empty: bool,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Проверяет массив `acceptance` и возвращает `(errors, [(id, status)])`."""
    if not isinstance(raw_items, list):
        return ["Поле acceptance должно быть списком объектов"], []
    if not raw_items and not allow_empty:
        return [
            "Поле acceptance не может быть пустым для задач с AC/REQ-ID "
            "(fail-closed)"
        ], []

    errors: list[str] = []
    parsed: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_items):
        ctx = f"acceptance[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"Элемент {ctx} должен быть объектом")
            continue
        ac_id = _require_non_empty_str(item, "id")
        status = _require_non_empty_str(item, "status")
        evidence = _require_non_empty_str(item, "evidence")
        if ac_id is None:
            errors.append(f"В {ctx} отсутствует непустое строковое поле id")
        elif ac_id in seen_ids:
            errors.append(f"Дублирующийся идентификатор {ac_id!r} в acceptance")
        else:
            seen_ids.add(ac_id)
        if status is None or status not in VALID_AC_STATUSES:
            errors.append(
                f"В {ctx} поле status должно быть одним из "
                f"{sorted(VALID_AC_STATUSES)}"
            )
        if evidence is None:
            errors.append(f"В {ctx} отсутствует непустое строковое поле evidence")
        if ac_id is not None and status is not None:
            parsed.append((ac_id, status))
    return errors, parsed


def _validate_findings(raw_items: object) -> tuple[list[str], list[tuple[str, str]]]:
    """Проверяет массив `findings` и возвращает `(errors, [(severity, summary)])`."""
    if not isinstance(raw_items, list):
        return ["Поле findings должно быть списком объектов"], []

    errors: list[str] = []
    parsed: list[tuple[str, str]] = []
    for idx, item in enumerate(raw_items):
        ctx = f"findings[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"Элемент {ctx} должен быть объектом")
            continue
        severity = _require_non_empty_str(item, "severity")
        location = _require_non_empty_str(item, "location")
        summary = _require_non_empty_str(item, "summary")
        if severity is None or severity not in VALID_SEVERITIES:
            errors.append(
                f"В {ctx} поле severity должно быть одним из "
                f"{sorted(VALID_SEVERITIES)}"
            )
        if location is None:
            errors.append(f"В {ctx} отсутствует непустое строковое поле location")
        if summary is None:
            errors.append(f"В {ctx} отсутствует непустое строковое поле summary")
        if severity is not None and summary is not None:
            parsed.append((severity, summary))
    return errors, parsed


def _change_has_ac_or_req(change_dir: Path) -> bool:
    """Проверяет, содержит ли папка задачи критерии `AC-*` или `REQ-*`.

    При ошибке чтения файла действует fail-closed (возвращает `True`),
    чтобы нечитаемая спека не разрешала пустой `acceptance`.
    """
    for name in ("proposal.md", "spec.md"):
        path = change_dir / name
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return True
            if AC_OR_REQ_RE.search(text):
                return True
    return False


def _resolve_expected_fingerprint(
    mode: str,
    payload: dict[object, object],
    repo_root: Path,
    prefix: str,
    change_slug: str | None,
    base_ref: str | None,
) -> tuple[str | None, Path | None, str | None]:
    """Вычисляет ожидаемый `target_fingerprint` по режиму ревью.

    Returns:
        Кортеж `(expected_fingerprint, change_dir, error_message)`.
    """
    if mode == "diff_review":
        change_dir: Path | None = None
        if change_slug:
            try:
                clean = validate_change_slug(change_slug)
            except ValueError as exc:
                return None, None, str(exc)
            change_dir = repo_root / f"{prefix}changes/{clean}"
        try:
            return (
                compute_diff_fingerprint(repo_root, prefix, base_ref),
                change_dir,
                None,
            )
        except RuntimeError as exc:
            return None, change_dir, f"Не удалось вычислить diff fingerprint: {exc}"

    payload_change = payload.get("change")
    effective_slug = change_slug
    if isinstance(payload_change, str) and payload_change.strip():
        if effective_slug and effective_slug != payload_change.strip():
            return (
                None,
                None,
                f"Несовпадение change: в CLI {effective_slug!r}, "
                f"в JSON {payload_change.strip()!r}",
            )
        effective_slug = payload_change.strip()

    if not effective_slug:
        return (
            None,
            None,
            "Для режима spec_review укажите --change <slug> (или поле change в JSON)",
        )
    try:
        clean_slug = validate_change_slug(effective_slug)
        spec_dir = repo_root / f"{prefix}changes/{clean_slug}"
        return compute_spec_fingerprint(spec_dir), spec_dir, None
    except (OSError, ValueError) as exc:
        return None, None, f"Не удалось вычислить spec fingerprint: {exc}"


def evaluate_review_verdict(
    raw_json: str,
    repo_root: Path,
    prefix: str,
    change_slug: str | None = None,
    base_ref: str | None = None,
    allow_empty_acceptance: bool = False,
) -> tuple[bool, list[str]]:
    """Валидирует JSON-вердикт ревьюера и применяет fail-closed правила гейта.

    Args:
        raw_json: сырой текст JSON-файла с ответом ревьюера.
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        change_slug: имя папки задачи (нужно для `spec_review`, если нет в JSON).
        base_ref: базовая git-ссылка для `diff_review` (или `None`).
        allow_empty_acceptance: разрешить пустой `acceptance` при отсутствии AC/REQ.

    Returns:
        Кортеж `(passed, errors)`: `passed == True` только при полностью валидном
        вердикте `APPROVE` с актуальным `target_fingerprint`.
    """
    try:
        loaded: object = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return False, [f"Невалидный JSON вердикта: {exc}"]

    if not isinstance(loaded, dict):
        return False, ["Корневой элемент вердикта должен быть JSON-объектом"]

    errors: list[str] = []
    mode = _require_non_empty_str(loaded, "mode")
    if mode is None or mode not in VALID_MODES:
        errors.append(f"Поле mode должно быть одним из {sorted(VALID_MODES)}")

    verdict = _require_non_empty_str(loaded, "verdict")
    if verdict is None or verdict not in VALID_VERDICTS:
        errors.append(f"Поле verdict должно быть одним из {sorted(VALID_VERDICTS)}")

    fingerprint = _require_non_empty_str(loaded, "target_fingerprint")
    if fingerprint is None or not SHA256_HEX_RE.match(fingerprint):
        errors.append(
            "Поле target_fingerprint должно быть SHA-256 строкой из 64 hex-символов"
        )

    expected_fp: str | None = None
    change_dir: Path | None = None
    if mode in VALID_MODES:
        expected_fp, change_dir, fp_err = _resolve_expected_fingerprint(
            mode, loaded, repo_root, prefix, change_slug, base_ref
        )
        if fp_err:
            errors.append(fp_err)
        elif fingerprint is not None and expected_fp != fingerprint:
            errors.append(
                f"Несовпадение target_fingerprint: в вердикте {fingerprint}, "
                f"актуальный {expected_fp}"
            )

    effective_allow_empty = allow_empty_acceptance and not (
        change_dir is not None and _change_has_ac_or_req(change_dir)
    )
    ac_errors, ac_items = _validate_acceptance(
        loaded.get("acceptance"), allow_empty=effective_allow_empty
    )
    errors.extend(ac_errors)

    finding_errors, finding_items = _validate_findings(loaded.get("findings"))
    errors.extend(finding_errors)

    if verdict == "APPROVE":
        for severity, summary in finding_items:
            if severity in BLOCKING_SEVERITIES:
                errors.append(
                    f"Несовместимый вердикт APPROVE при наличии {severity}: {summary}"
                )
        for ac_id, status in ac_items:
            if status != "PASS":
                errors.append(
                    f"Несовместимый вердикт APPROVE: "
                    f"критерий {ac_id} в статусе {status}"
                )
    elif verdict == "REJECT" and not errors:
        errors.append("Ревьюер вынес вердикт REJECT: гейт не пройден")

    return len(errors) == 0, errors


def main(argv: list[str] | None = None) -> int:
    """CLI-точка входа валидатора вердикта ревьюера.

    Args:
        argv: аргументы командной строки (или `None` для `sys.argv[1:]`).

    Returns:
        Код завершения процесса: 0 при валидном `APPROVE`, иначе 1.
    """
    parser = argparse.ArgumentParser(
        description="Fail-closed валидатор JSON-вердикта ревьюера"
    )
    parser.add_argument(
        "--file",
        required=True,
        help="Путь к JSON-файлу с вердиктом ревьюера",
    )
    parser.add_argument(
        "--change",
        default=None,
        help="Имя папки задачи в changes/ (для spec_review или проверки AC/REQ)",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Базовый git ref для diff_review (default: merge-base/HEAD)",
    )
    parser.add_argument(
        "--allow-empty-acceptance",
        action="store_true",
        help="Разрешить пустой acceptance для задач без AC/REQ-ID",
    )
    args = parser.parse_args(argv)

    verdict_path = Path(args.file)
    try:
        raw_json = verdict_path.read_text(encoding="utf-8")
        repo_root, prefix = get_repo_root_and_prefix()
    except (OSError, UnicodeDecodeError, RuntimeError) as exc:
        print(f"REVIEW GATE ERROR: {exc}", file=sys.stderr)
        return 1

    passed, errors = evaluate_review_verdict(
        raw_json,
        repo_root=repo_root,
        prefix=prefix,
        change_slug=args.change,
        base_ref=args.base,
        allow_empty_acceptance=args.allow_empty_acceptance,
    )
    if passed:
        print(f"REVIEW GATE PASSED: {verdict_path}")
        return 0

    print("REVIEW GATE BLOCKED:", file=sys.stderr)
    for err in errors:
        print(f"  * {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
