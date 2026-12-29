"""Сравнение схем: какие колонки пропали или появились в CSV. Сами данные не читаются."""


def compare_headers(expected: dict[str, list[str]], current: dict[str, list[str]]) -> list[dict]:
    """Сравнить заголовки CSV при удачном запуске и сейчас."""
    changes = []
    for file, columns in expected.items():
        now = current.get(file, [])
        missing = [column for column in columns if column not in now]
        added = [column for column in now if column not in columns]
        if missing or added:
            changes.append({"table": file, "missing": missing, "added": added})
    return changes
