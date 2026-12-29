"""Примеры для приложения и поломки к ним. Командой: pipeline-repair example rename

    rename       магазин: в заказах колонка price стала unit_price
    duplicates   магазин: каждый пятый заказ выгрузили дважды, ошибки не будет
    lost         магазин: колонка с ценой пропала, починить нельзя
    olist        Olist: customer_id стала client_id, падает второй шаг
    reset        вернуть исправные данные

Магазин есть всегда, данные для него придумываем здесь. Olist есть только в репозитории: ему нужны
настоящие CSV в data/raw. Поломки меняют только CSV примера, код и база остаются. Эти поломки не
из набора для оценки агента.
"""

import csv
import random
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from pipeline_repair.app import storage
from pipeline_repair.sandbox.settings import PipelineSettings, StatsSettings, TableRule

DEMO = storage.ROOT / "demo"
# В установленном инструменте скрипты магазина лежат внутри пакета, а работаем с их копией.
SHOP = DEMO / "shop" if storage.IN_REPO else storage.DATA / "examples" / "shop"
SHOP_FILES = ("load_products.py", "load_orders.py", "daily_revenue.py", "update_stock.py")
OLIST = DEMO / "olist"
RAW = storage.ROOT / "data" / "raw"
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
    SHOP.mkdir(parents=True, exist_ok=True)
    for name in SHOP_FILES:
        if not (SHOP / name).exists():
            shutil.copyfile(storage.PACKAGE / "shop" / name, SHOP / name)
    write_csv(SHOP / "data" / "products.csv", shop_products())
    write_csv(SHOP / "data" / "orders.csv", shop_orders())


def restore_olist() -> bool:
    if not storage.IN_REPO or not all((RAW / name).exists() for name in OLIST_FILES):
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
    files = list(SHOP_FILES)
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

    if (storage.IN_REPO and (OLIST / "data" / OLIST_FILES[0]).exists()) or restore_olist():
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
            tests="tests",
            # Сырые таблицы не сверяем: патч чинит код, а источник остаётся сломанным.
            stats=StatsSettings(tables={name: TableRule(check=False) for name in raw}),
            agent={"model": "7b"},
        )
        if register("olist", olist):
            added.append("olist")
    return added


# Поломки

ORDERS = SHOP / "data" / "orders.csv"


def rename() -> None:
    rows = shop_orders()
    names = {"price": "unit_price"}
    write_csv(ORDERS, [{names.get(k, k): v for k, v in row.items()} for row in rows])


def duplicates() -> None:
    rows = shop_orders()
    write_csv(ORDERS, rows + rows[::5])


def lost() -> None:
    write_csv(ORDERS, [{k: v for k, v in row.items() if k != "price"} for row in shop_orders()])


def olist() -> None:
    if not restore_olist():
        raise SystemExit("Пример Olist работает только в репозитории, с CSV в папке data/raw")
    path = OLIST / "data" / "olist_orders_dataset.csv"
    head, rest = path.read_text(encoding="utf-8").split("\n", 1)
    path.write_text(
        head.replace("customer_id", "client_id") + "\n" + rest, encoding="utf-8", newline="\n"
    )


def reset() -> None:
    restore_shop()
    restore_olist()


ACTIONS = {f.__name__: f for f in (rename, duplicates, lost, olist, reset)}


def change(action: str) -> None:
    if action in ("rename", "duplicates", "lost") and not ORDERS.exists():
        raise SystemExit("Сначала добавьте примеры: кнопка «Добавить примеры» в приложении")
    ACTIONS[action]()
