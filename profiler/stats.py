"""Сравнение статистики запуска с нормой исправного пайплайна.

Число считается нормальным, если отличается от нормы не больше чем на TOLERANCE*100%.
Агенту отдаём только округлённую норму: точный ответ знает лишь oracle.
"""

TOLERANCE = 0.10
# Доля пустых меньше 0,1% скачет от пары строк, такие изменения не считаем отклонением.
MIN_SHARE_CHANGE = 0.01*TOLERANCE
# После починки сверяем только эти таблицы: в raw_* сломанный источник остаётся сломанным.
RESULT_TABLES = ("stg_orders", "stg_items", "mart_daily_category_revenue")


def is_normal(baseline: float, current: float) -> bool:
    """Если норма равна 0, то нормален только 0."""
    return abs(current - baseline) <= TOLERANCE * abs(baseline)


def approximate(value: float) -> float:
    """Округлить до двух значащих цифр: 13221498.11 -> 13000000.0"""
    return float(f"{value:.1e}")


def find_anomalies(
    current: dict, baseline: dict, tables: tuple[str, ...] | None = None
) -> list[dict]:
    """Вернуть отклонения в формате класса Anomaly. Без tables проверяются все таблицы."""
    found = []

    def check(table: str, column: str | None, metric: str, norm: float, value: float) -> None:
        if metric == "null_share" and abs(value - norm) < MIN_SHARE_CHANGE:
            return
        if not is_normal(norm, value):
            found.append(
                {
                    "table": table,
                    "column": column,
                    "metric": metric,
                    "baseline": approximate(norm),
                    "current": value,
                }
            )

    for table in tables or baseline:
        norm, now = baseline[table], current[table]
        check(table, None, "row_count", norm["row_count"], now["row_count"])
        for metric in ("null_share", "sum"):
            for column, value in norm[metric].items():
                # Пропавшую или переименованную колонку покажет сравнение схем, а не статистика.
                if column in now[metric]:
                    check(table, column, metric, value, now[metric][column])
    return found
