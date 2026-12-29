"""Сломать данные примера для показа или вернуть их обратно.

    python demo/break.py rename       магазин: в заказах колонка price стала unit_price
    python demo/break.py duplicates   магазин: каждый пятый заказ выгрузили дважды, ошибки не будет
    python demo/break.py lost         магазин: колонка с ценой пропала, починить нельзя
    python demo/break.py olist        Olist: customer_id стала client_id, падает второй шаг
    python demo/break.py reset        вернуть исправные данные обоих примеров

Меняются только CSV в demo/, код и база остаются. Эти поломки не из набора для оценки агента.
"""

import sys

from prepare import OLIST, SHOP, restore_olist, restore_shop, shop_orders, write_csv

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
    restore_olist()
    path = OLIST / "data" / "olist_orders_dataset.csv"
    head, rest = path.read_text(encoding="utf-8").split("\n", 1)
    path.write_text(
        head.replace("customer_id", "client_id") + "\n" + rest, encoding="utf-8", newline="\n"
    )


def reset() -> None:
    restore_shop()
    restore_olist()


ACTIONS = {f.__name__: f for f in (rename, duplicates, lost, olist, reset)}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ACTIONS:
        sys.exit(__doc__)
    ACTIONS[sys.argv[1]]()
    print("Готово:", sys.argv[1])
