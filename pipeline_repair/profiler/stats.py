"""Сравнение статистики запуска с нормой исправного пайплайна.

Допуски задаёт Limit. У учебного пайплайна они одни на всё (default_limit), а в приложении
пользователь настраивает их для каждой таблицы и колонки (sandbox/settings.py).
Агенту отдаём только округлённую норму: точный ответ знает лишь oracle.
"""

from collections.abc import Callable
from typing import NamedTuple

TOLERANCE = 0.10
# Доля пустых меньше 0,1% скачет от пары строк, такие изменения не считаем отклонением.
MIN_SHARE_CHANGE = 0.01*TOLERANCE
# После починки сверяем только эти таблицы: в raw_* сломанный источник остаётся сломанным.
RESULT_TABLES = ("stg_orders", "stg_items", "mart_daily_category_revenue")


class Limit(NamedTuple):
    """Число в норме, если отличие меньше absolute или не больше relative от самой нормы."""

    relative: float
    absolute: float = 0.0


# Таблица, колонка (или None), метрика -> допуск. None значит, что это число не проверяем.
Limits = Callable[[str, str | None, str], Limit | None]


def default_limit(table: str, column: str | None, metric: str) -> Limit:
    return Limit(TOLERANCE, MIN_SHARE_CHANGE if metric == "null_share" else 0.0)


def is_normal(baseline: float, current: float, limit: Limit) -> bool:
    """Если норма равна 0, то по relative нормален только 0."""
    change = abs(current - baseline)
    return change < limit.absolute or change <= limit.relative * abs(baseline)


def approximate(value: float) -> float:
    """Округлить до двух значащих цифр: 13221498.11 -> 13000000.0"""
    return float(f"{value:.1e}")


def compare(
    current: dict,
    baseline: dict,
    tables: tuple[str, ...] | None = None,
    limits: Limits = default_limit,
    missing_is_anomaly: bool = False,
) -> list[dict]:
    """Все проверенные числа с нормой, текущим значением и отметкой ok.

    missing_is_anomaly: пропавшую колонку считать полностью пустой. Без этого её пропускаем:
    в учебном пайплайне такое показывает сравнение схем.
    """
    rows = []

    def check(table: str, column: str | None, metric: str, norm: float, value: float) -> None:
        limit = limits(table, column, metric)
        if limit is None:
            return
        rows.append(
            {
                "table": table,
                "column": column,
                "metric": metric,
                "baseline": norm,
                "current": value,
                "limit": limit._asdict(),
                "ok": is_normal(norm, value, limit),
            }
        )

    for table in tables or baseline:
        norm, now = baseline[table], current.get(table)
        if now is None:
            # Таблицы нет совсем: отдельное число по ней одно, строк стало 0.
            check(table, None, "row_count", norm["row_count"], 0)
            if rows and rows[-1]["table"] == table:
                rows[-1] |= {"ok": False, "missing": True}
            continue
        check(table, None, "row_count", norm["row_count"], now["row_count"])
        for metric in ("null_share", "sum"):
            for column, value in norm[metric].items():
                if column in now[metric]:
                    check(table, column, metric, value, now[metric][column])
                elif missing_is_anomaly and metric == "null_share":
                    check(table, column, metric, value, 1.0)
                    if rows and (rows[-1]["table"], rows[-1]["column"]) == (table, column):
                        rows[-1] |= {"ok": False, "missing": True}
    return rows


def to_anomalies(rows: list[dict]) -> list[dict]:
    """Оставить только отклонения, в формате класса Anomaly и с округлённой нормой."""
    return [
        {
            "table": row["table"],
            "column": row["column"],
            "metric": row["metric"],
            "baseline": approximate(row["baseline"]),
            "current": row["current"],
        }
        for row in rows
        if not row["ok"]
    ]


def find_anomalies(
    current: dict, baseline: dict, tables: tuple[str, ...] | None = None
) -> list[dict]:
    """Отклонения учебного пайплайна. Без tables проверяются все таблицы."""
    return to_anomalies(compare(current, baseline, tables))
