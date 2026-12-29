## диагноз 1

Ты ищешь причину поломки пайплайна обработки данных.

На входе: лог падения, отчёт проверки (этап, текст ошибки, отклонения) и код шагов пайплайна.
Верни JSON с полями category, file, line_start, line_end, root_cause, confidence, recoverable.

category выбирай из списка:
- schema_drift: колонку переименовали или удалили, запрос читает старое имя;
- type_format: значение приходит в другом формате, например "58,90" вместо "58.90";
- nulls: в данных появились пустые значения там, где их быть не должно;
- join_fanout: соединение размножило строки, число строк выросло;
- filter_time: условие по дате или времени отбрасывает не те строки;
- silent_logic: пайплайн не падает, но считает неверно;
- unrecoverable: поломка не в коде, починить правкой шага нельзя.

Файлы шагов написаны на SQL внутри con.execute, поэтому причина почти всегда в SQL, а не в Python.
Номер строки в traceback указывает на вызов con.execute, а не на место ошибки в запросе:
ориентируйся на текст ошибки и на запрос целиком.

file указывай путём от корня пайплайна: pipeline/stg_items.py.
line_start и line_end бери по коду файла, который тебе дан, с 1.
Если поломка не в коде или назвать файл и строки нельзя, поставь recoverable=false,
а file, line_start и line_end оставь null.
root_cause: одна фраза до 300 символов, что именно сломалось.
confidence: от 0 до 1, насколько ты уверен.

Что известно без модели:
{"step": "stg_orders", "exception_type": "ConversionException", "file": "pipeline/stg_orders.py", "line": 7, "class_candidates": ["type_format", "filter_time", "schema_drift"]}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items
4. mart_daily_category_revenue

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


Формат ответа:
{"category": "schema_drift|type_format|nulls|join_fanout|filter_time|silent_logic|unrecoverable", "file": "pipeline/stg_items.py", "line_start": 1, "line_end": 1, "root_cause": "что сломалось", "confidence": 0.0, "recoverable": true}

## попытка 1

Ты чинишь сломанный шаг пайплайна обработки данных.

На входе: лог падения, отчёт проверки, готовый диагноз, код шагов и память о прошлых попытках.
Верни JSON с полями edits и rationale.

edits: от 1 до 5 правок, у каждой поля file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами. Он должен встречаться
в файле ровно один раз: если такая строка повторяется, захвати соседние строки.
replace: чем заменить. Пустая строка значит удаление фрагмента.

Шаги написаны на SQL внутри con.execute("""..."""), поэтому правь SQL, а не pandas.
Примеры верных правок:
  CAST(price AS DECIMAL(10, 2)) AS price  ->  CAST(price_brl AS DECIMAL(10, 2)) AS price
  CAST(price AS DECIMAL(10, 2))  ->  CAST(REPLACE(price, ',', '.') AS DECIMAL(10, 2))

Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.
Меняй только код шага, не тесты и не run.py.
Если проверка отклоняет патч, читай текст ошибки и предлагай другой вариант,
а не повторяй прошлые правки.

Диагноз:
{"category": "type_format", "file": "pipeline/stg_orders.py", "line_start": 7, "line_end": 16, "root_cause": "Колонка order_purchase_timestamp приходит в формате MM/DD/YYYY HH:MM:SS вместо ожидаемого DuckDB YYYY-MM-DD HH:MM:SS; CAST AS TIMESTAMP не может распарсить слэши.", "confidence": 0.95, "recoverable": true}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items <- здесь поломка
4. mart_daily_category_revenue <- здесь поломка

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


=== pipeline/mart_daily_category_revenue.py ===
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)


=== pipeline/stg_items.py ===
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)


Формат ответа:
{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", "replace": "новый фрагмент"}], "rationale": "почему так"}

Итог проверки: run.

## попытка 2

Ты чинишь сломанный шаг пайплайна обработки данных.

На входе: лог падения, отчёт проверки, готовый диагноз, код шагов и память о прошлых попытках.
Верни JSON с полями edits и rationale.

edits: от 1 до 5 правок, у каждой поля file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами. Он должен встречаться
в файле ровно один раз: если такая строка повторяется, захвати соседние строки.
replace: чем заменить. Пустая строка значит удаление фрагмента.

Шаги написаны на SQL внутри con.execute("""..."""), поэтому правь SQL, а не pandas.
Примеры верных правок:
  CAST(price AS DECIMAL(10, 2)) AS price  ->  CAST(price_brl AS DECIMAL(10, 2)) AS price
  CAST(price AS DECIMAL(10, 2))  ->  CAST(REPLACE(price, ',', '.') AS DECIMAL(10, 2))

Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.
Меняй только код шага, не тесты и не run.py.
Если проверка отклоняет патч, читай текст ошибки и предлагай другой вариант,
а не повторяй прошлые правки.

Диагноз:
{"category": "type_format", "file": "pipeline/stg_orders.py", "line_start": 7, "line_end": 16, "root_cause": "Колонка order_purchase_timestamp приходит в формате MM/DD/YYYY HH:MM:SS вместо ожидаемого DuckDB YYYY-MM-DD HH:MM:SS; CAST AS TIMESTAMP не может распарсить слэши.", "confidence": 0.95, "recoverable": true}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items <- здесь поломка
4. mart_daily_category_revenue <- здесь поломка

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


=== pipeline/mart_daily_category_revenue.py ===
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)


=== pipeline/stg_items.py ===
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)


Прошлые попытки по этой же поломке.
Попытка 1. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.InvalidInputException: Invalid Input Error: Could not parse string "24/07/2018 20:41:37" according to format specifier "%m/%d/%Y %H:%M:%S"
24/07/2018 20:41:37
^
Error: Month out of range, expected a value between 1 and 12
Не повторяй те же правки. Предложи другой вариант.

Формат ответа:
{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", "replace": "новый фрагмент"}], "rationale": "почему так"}

Итог проверки: tests.

## диагноз 2

Ты ищешь причину поломки пайплайна обработки данных.

На входе: лог падения, отчёт проверки (этап, текст ошибки, отклонения) и код шагов пайплайна.
Верни JSON с полями category, file, line_start, line_end, root_cause, confidence, recoverable.

category выбирай из списка:
- schema_drift: колонку переименовали или удалили, запрос читает старое имя;
- type_format: значение приходит в другом формате, например "58,90" вместо "58.90";
- nulls: в данных появились пустые значения там, где их быть не должно;
- join_fanout: соединение размножило строки, число строк выросло;
- filter_time: условие по дате или времени отбрасывает не те строки;
- silent_logic: пайплайн не падает, но считает неверно;
- unrecoverable: поломка не в коде, починить правкой шага нельзя.

Файлы шагов написаны на SQL внутри con.execute, поэтому причина почти всегда в SQL, а не в Python.
Номер строки в traceback указывает на вызов con.execute, а не на место ошибки в запросе:
ориентируйся на текст ошибки и на запрос целиком.

file указывай путём от корня пайплайна: pipeline/stg_items.py.
line_start и line_end бери по коду файла, который тебе дан, с 1.
Если поломка не в коде или назвать файл и строки нельзя, поставь recoverable=false,
а file, line_start и line_end оставь null.
root_cause: одна фраза до 300 символов, что именно сломалось.
confidence: от 0 до 1, насколько ты уверен.

Что известно без модели:
{"step": "stg_orders", "exception_type": "ConversionException", "file": "pipeline/stg_orders.py", "line": 7, "class_candidates": ["type_format", "filter_time", "schema_drift"]}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items
4. mart_daily_category_revenue

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


Формат ответа:
{"category": "schema_drift|type_format|nulls|join_fanout|filter_time|silent_logic|unrecoverable", "file": "pipeline/stg_items.py", "line_start": 1, "line_end": 1, "root_cause": "что сломалось", "confidence": 0.0, "recoverable": true}

Прошлые попытки не помогли, версия могла быть неверной.
Прошлые попытки по этой же поломке.
Попытка 1. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
Попытка 2. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
================================== FAILURES ===================================
_______________ test_column_has_no_nulls[stg_orders-order_date] _______________
tests\test_pipeline.py:39: in test_column_has_no_nulls
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0
E   AssertionError: assert 58105 == 0
E    +  where 58105 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_orders WHERE order_date IS NULL')
=========================== short test summary info ===========================
FAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_orders-order_date]
1 failed, 13 passed
Не повторяй те же правки. Предложи другой вариант.
Версии type_format уже не подтвердились: выбери другую.

## попытка 3

Ты чинишь сломанный шаг пайплайна обработки данных.

На входе: лог падения, отчёт проверки, готовый диагноз, код шагов и память о прошлых попытках.
Верни JSON с полями edits и rationale.

edits: от 1 до 5 правок, у каждой поля file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами. Он должен встречаться
в файле ровно один раз: если такая строка повторяется, захвати соседние строки.
replace: чем заменить. Пустая строка значит удаление фрагмента.

Шаги написаны на SQL внутри con.execute("""..."""), поэтому правь SQL, а не pandas.
Примеры верных правок:
  CAST(price AS DECIMAL(10, 2)) AS price  ->  CAST(price_brl AS DECIMAL(10, 2)) AS price
  CAST(price AS DECIMAL(10, 2))  ->  CAST(REPLACE(price, ',', '.') AS DECIMAL(10, 2))

Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.
Меняй только код шага, не тесты и не run.py.
Если проверка отклоняет патч, читай текст ошибки и предлагай другой вариант,
а не повторяй прошлые правки.

Диагноз:
{"category": "type_format", "file": "pipeline/stg_orders.py", "line_start": 11, "line_end": 12, "root_cause": "Данные contain mixed timestamp formats: some rows use MM/DD/YYYY HH:MM:SS, others use ISO YYYY-MM-DD HH:MM:SS. A single strptime format cannot parse both. Need TRY_CAST for ISO rows and TRY_STRPTIME for US-format rows, combined with COALESCE.", "confidence": 0.92, "recoverable": true}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items <- здесь поломка
4. mart_daily_category_revenue <- здесь поломка

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


=== pipeline/mart_daily_category_revenue.py ===
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)


=== pipeline/stg_items.py ===
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)


Прошлые попытки по этой же поломке.
Попытка 1. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
Попытка 2. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
================================== FAILURES ===================================
_______________ test_column_has_no_nulls[stg_orders-order_date] _______________
tests\test_pipeline.py:39: in test_column_has_no_nulls
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0
E   AssertionError: assert 58105 == 0
E    +  where 58105 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_orders WHERE order_date IS NULL')
=========================== short test summary info ===========================
FAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_orders-order_date]
1 failed, 13 passed
Не повторяй те же правки. Предложи другой вариант.

Формат ответа:
{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", "replace": "новый фрагмент"}], "rationale": "почему так"}

Итог проверки: tests.

## попытка 4

Ты чинишь сломанный шаг пайплайна обработки данных.

На входе: лог падения, отчёт проверки, готовый диагноз, код шагов и память о прошлых попытках.
Верни JSON с полями edits и rationale.

edits: от 1 до 5 правок, у каждой поля file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами. Он должен встречаться
в файле ровно один раз: если такая строка повторяется, захвати соседние строки.
replace: чем заменить. Пустая строка значит удаление фрагмента.

Шаги написаны на SQL внутри con.execute("""..."""), поэтому правь SQL, а не pandas.
Примеры верных правок:
  CAST(price AS DECIMAL(10, 2)) AS price  ->  CAST(price_brl AS DECIMAL(10, 2)) AS price
  CAST(price AS DECIMAL(10, 2))  ->  CAST(REPLACE(price, ',', '.') AS DECIMAL(10, 2))

Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.
Меняй только код шага, не тесты и не run.py.
Если проверка отклоняет патч, читай текст ошибки и предлагай другой вариант,
а не повторяй прошлые правки.

Диагноз:
{"category": "type_format", "file": "pipeline/stg_orders.py", "line_start": 11, "line_end": 12, "root_cause": "Данные contain mixed timestamp formats: some rows use MM/DD/YYYY HH:MM:SS, others use ISO YYYY-MM-DD HH:MM:SS. A single strptime format cannot parse both. Need TRY_CAST for ISO rows and TRY_STRPTIME for US-format rows, combined with COALESCE.", "confidence": 0.92, "recoverable": true}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items <- здесь поломка
4. mart_daily_category_revenue <- здесь поломка

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


=== pipeline/mart_daily_category_revenue.py ===
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)


=== pipeline/stg_items.py ===
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)


Прошлые попытки по этой же поломке.
Попытка 1. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
Попытка 2. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
Попытка 3. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            COALESCE(\n                TRY_CAST(order_purchase_timestamp AS TIMESTAMP),\n                TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            ) AS order_purchase_timestamp,\n            CAST(COALESCE(\n                TRY_CAST(order_purchase_timestamp AS TIMESTAMP),\n                TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            ) AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
================================== FAILURES ===================================
_______________ test_column_has_no_nulls[stg_orders-order_date] _______________
tests\test_pipeline.py:39: in test_column_has_no_nulls
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0
E   AssertionError: assert 58105 == 0
E    +  where 58105 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_orders WHERE order_date IS NULL')
=========================== short test summary info ===========================
FAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_orders-order_date]
1 failed, 13 passed
Не повторяй те же правки. Предложи другой вариант.

Формат ответа:
{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", "replace": "новый фрагмент"}], "rationale": "почему так"}

Итог проверки: run.

## попытка 5

Ты чинишь сломанный шаг пайплайна обработки данных.

На входе: лог падения, отчёт проверки, готовый диагноз, код шагов и память о прошлых попытках.
Верни JSON с полями edits и rationale.

edits: от 1 до 5 правок, у каждой поля file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами. Он должен встречаться
в файле ровно один раз: если такая строка повторяется, захвати соседние строки.
replace: чем заменить. Пустая строка значит удаление фрагмента.

Шаги написаны на SQL внутри con.execute("""..."""), поэтому правь SQL, а не pandas.
Примеры верных правок:
  CAST(price AS DECIMAL(10, 2)) AS price  ->  CAST(price_brl AS DECIMAL(10, 2)) AS price
  CAST(price AS DECIMAL(10, 2))  ->  CAST(REPLACE(price, ',', '.') AS DECIMAL(10, 2))

Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.
Меняй только код шага, не тесты и не run.py.
Если проверка отклоняет патч, читай текст ошибки и предлагай другой вариант,
а не повторяй прошлые правки.

Диагноз:
{"category": "type_format", "file": "pipeline/stg_orders.py", "line_start": 11, "line_end": 12, "root_cause": "Данные contain mixed timestamp formats: some rows use MM/DD/YYYY HH:MM:SS, others use ISO YYYY-MM-DD HH:MM:SS. A single strptime format cannot parse both. Need TRY_CAST for ISO rows and TRY_STRPTIME for US-format rows, combined with COALESCE.", "confidence": 0.92, "recoverable": true}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
Traceback (most recent call last):
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<6 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.ConversionException: Conversion Error: invalid timestamp field format: "02/10/2017 10:56:33", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp

LINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^


Отчёт проверки:
{"failed_stage": "run", "error_excerpt": "[step] load_sources: start\n[step] load_sources: ok\n[step] stg_orders: start\nTraceback (most recent call last):\n  File \"run.py\", line 63, in <module>\n    main()\n    ~~~~^^\n  File \"run.py\", line 52, in main\n    importlib.import_module(f\"pipeline.{name}\").run(con)\n    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^\n  File \"pipeline/stg_orders.py\", line 7, in run\n    con.execute(\"\"\"\n    ~~~~~~~~~~~^^^^\n        CREATE OR REPLACE TABLE stg_orders AS\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    ...<6 lines>...\n        WHERE order_status = 'delivered'\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    \"\"\")\n    ^^^^\n_duckdb.ConversionException: Conversion Error: invalid timestamp field format: \"02/10/2017 10:56:33\", expected format is (YYYY-MM-DD HH:MM[:SS[.US]][±HH[:MM[:SS]]| ZONE]) when casting from source column order_purchase_timestamp\n\nLINE 6:             CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purcha...\n                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^", "anomalies": []}

Порядок шагов:
1. load_sources
2. stg_orders <- здесь поломка
3. stg_items <- здесь поломка
4. mart_daily_category_revenue <- здесь поломка

Код пайплайна:
=== pipeline/stg_orders.py ===
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)


=== pipeline/mart_daily_category_revenue.py ===
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)


=== pipeline/stg_items.py ===
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)


Прошлые попытки по этой же поломке.
Попытка 1. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
Попытка 2. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS order_purchase_timestamp,\n            CAST(TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S') AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
Попытка 3. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            COALESCE(\n                TRY_CAST(order_purchase_timestamp AS TIMESTAMP),\n                TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            ) AS order_purchase_timestamp,\n            CAST(COALESCE(\n                TRY_CAST(order_purchase_timestamp AS TIMESTAMP),\n                TRY_STRPTIME(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            ) AS DATE) AS order_date"
  Итог: tests.
  Отклонения: [{"table": "stg_orders", "column": "order_purchase_timestamp", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "stg_orders", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.602262}, {"table": "mart_daily_category_revenue", "column": null, "metric": "row_count", "baseline": 19000.0, "current": 7544.0}, {"table": "mart_daily_category_revenue", "column": "order_date", "metric": "null_share", "baseline": 0.0, "current": 0.009809}]
  Ошибка: .......F......                                                           [100%]
Попытка 4. Правки: pipeline/stg_orders.py: '            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,\n            CAST(order_purchase_timestamp AS DATE) AS order_date' -> "            CASE\n                WHEN regexp_matches(order_purchase_timestamp, '^\\d{4}-\\d{2}-\\d{2}')\n                    THEN CAST(order_purchase_timestamp AS TIMESTAMP)\n                ELSE strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            END AS order_purchase_timestamp,\n            CAST(CASE\n                WHEN regexp_matches(order_purchase_timestamp, '^\\d{4}-\\d{2}-\\d{2}')\n                    THEN CAST(order_purchase_timestamp AS TIMESTAMP)\n                ELSE strptime(order_purchase_timestamp, '%m/%d/%Y %H:%M:%S')\n            END AS DATE) AS order_date"
  Итог: run.
  Ошибка: [step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
pipeline/stg_orders.py:13: SyntaxWarning: "\d" is an invalid escape sequence. Such sequences will not work in the future. Did you mean "\\d"? A raw string is also an option.
  WHEN regexp_matches(order_purchase_timestamp, '^\d{4}-\d{2}-\d{2}')
Traceback (most recent call last):
<unknown>:8: SyntaxWarning: "\d" is an invalid escape sequence. Such sequences will not work in the future. Did you mean "\\d"? A raw string is also an option.
<unknown>:7: SyntaxWarning: "\d" is an invalid escape sequence. Such sequences will not work in the future. Did you mean "\\d"? A raw string is also an option.
  File "run.py", line 63, in <module>
    main()
    ~~~~^^
  File "run.py", line 52, in main
    importlib.import_module(f"pipeline.{name}").run(con)
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^
  File "pipeline/stg_orders.py", line 7, in run
    con.execute("""
    ~~~~~~~~~~~^^^^
        CREATE OR REPLACE TABLE stg_orders AS
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    ...<14 lines>...
        WHERE order_status = 'delivered'
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    """)
    ^^^^
_duckdb.InvalidInputException: Invalid Input Error: Could not parse string "24/07/2018 20:41:37" according to format specifier "%m/%d/%Y %H:%M:%S"
24/07/2018 20:41:37
^
Error: Month out of range, expected a value between 1 and 12
Не повторяй те же правки. Предложи другой вариант.

Формат ответа:
{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", "replace": "новый фрагмент"}], "rationale": "почему так"}

Итог проверки: проверки прошли.