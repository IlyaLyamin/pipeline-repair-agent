"""Собрать данные примеров и добавить их в приложение: python demo/prepare.py

То же делает кнопка «Добавить примеры». Примеров два:
  demo/shop   отдельные маленькие скрипты, данные придумываем здесь
  demo/olist  пайплайн из четырёх шагов на настоящих данных Olist из data/raw
Данные и базы лежат рядом со скриптами, в git они не попадают.
"""

import csv
import random
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import storage
from sandbox.settings import PipelineSettings, StatsSettings, TableRule

SHOP, OLIST = ROOT / "demo" / "shop", ROOT / "demo" / "olist"
RAW = ROOT / "data" / "raw"
OLIST_FILES = (
    "olist_orders_dataset.csv",
    "olist_order_items_dataset.csv",
    "olist_products_dataset.csv",
    "product_category_name_translation.csv",
)
GOODS = {
    "Кофе": ["Арабика 250 г", "Арабика 1 кг", "Эспрессо-смесь", "Без кофеина", "Дрип-пакеты"],
    "Чай": ["Улун", "Пуэр", "Зелёный", "Чёрный с бергамотом", "Ройбуш"],
    "Посуда": ["Френч-пресс", "Воронка", "Чайник", "Кружка", "Термос"],
    "Сладкое": ["Шоколад", "Печенье", "Халва", "Мармелад", "Вафли"],
}


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def shop_products() -> list[dict]:
    chance = random.Random(7)
    rows = []
    for category, titles in GOODS.items():
        for title in titles:
            number = len(rows) + 1
            stock = chance.randrange(900, 1500)
            rows.append(
                {"product_id": number, "title": title, "category": category, "stock": stock}
            )
    return rows


def shop_orders() -> list[dict]:
    """Одинаковые при каждом запуске: у случайных чисел постоянное начало."""
    chance = random.Random(42)
    prices = {n: chance.randrange(150, 4000) + 0.9 for n in range(1, 21)}
    start = datetime(2026, 9, 1)
    rows = []
    for number in range(1, 6001):
        product = chance.randrange(1, 21)
        moment = start + timedelta(minutes=number * 21 + chance.randrange(20))
        rows.append(
            {
                "order_id": number,
                "product_id": product,
                "quantity": chance.choice([1, 1, 1, 2, 2, 3]),
                "price": f"{prices[product]:.2f}",
                "ordered_at": moment.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return rows


def restore_shop() -> None:
    write_csv(SHOP / "data" / "products.csv", shop_products())
    write_csv(SHOP / "data" / "orders.csv", shop_orders())


def restore_olist() -> bool:
    if not all((RAW / name).exists() for name in OLIST_FILES):
        return False
    (OLIST / "data").mkdir(exist_ok=True)
    for name in OLIST_FILES:
        shutil.copyfile(RAW / name, OLIST / "data" / name)
    return True


def register(pid: str, settings: PipelineSettings) -> bool:
    """Добавить пример, если его ещё нет: чужие настройки не перезаписываем."""
    if pid in storage.list_pipelines():
        return False
    storage.save_settings(pid, settings)
    return True


def prepare() -> list[str]:
    added = []
    if not (SHOP / "data" / "orders.csv").exists():
        restore_shop()
    files = ["load_products.py", "load_orders.py", "daily_revenue.py", "update_stock.py"]
    shop = PipelineSettings(
        name="Магазин",
        folder=str(SHOP),
        mode="separate",
        tasks=[
            {"file": files[0], "title": "Загрузить товары"},
            {"file": files[1], "title": "Загрузить заказы"},
            {"file": files[2], "title": "Пересчитать выручку"},
            {"file": files[3], "title": "Обновить остатки"},
        ],
        editable=files,
        db="shop.duckdb",
        agent={"model": "7b"},
    )
    if register("shop", shop):
        added.append("shop")

    if (OLIST / "data" / OLIST_FILES[0]).exists() or restore_olist():
        files = ["step_1_load.py", "step_2_orders.py", "step_3_items.py", "step_4_revenue.py"]
        raw = ("raw_orders", "raw_items", "raw_products", "raw_categories")
        olist = PipelineSettings(
            name="Выручка Olist",
            folder=str(OLIST),
            mode="chain",
            tasks=[
                {"file": files[0], "title": "Загрузить CSV"},
                {"file": files[1], "title": "Очистить заказы"},
                {"file": files[2], "title": "Очистить позиции"},
                {"file": files[3], "title": "Посчитать выручку"},
            ],
            # Первый шаг закрыт: через него агент мог бы подменить источник вместо починки.
            editable=files[1:],
            db="olist.duckdb",
            # Сырые таблицы не сверяем: патч чинит код, а источник остаётся сломанным.
            stats=StatsSettings(tables={name: TableRule(check=False) for name in raw}),
            agent={"model": "7b"},
        )
        if register("olist", olist):
            added.append("olist")
    return added


if __name__ == "__main__":
    print("Добавлено:", ", ".join(prepare()) or "ничего, примеры уже есть")
