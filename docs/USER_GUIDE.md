# Pipeline Repair user guide

This guide covers everything the app can do. To install it, see the [README](../README.md#installation).

The interface is in Russian. The guide gives each button and field with a translation, and
[the glossary](#interface-glossary) at the end lists them all.

## Contents

- [How it works](#how-it-works)
- [Start the app](#start-the-app)
- [Learn on the example](#learn-on-the-example)
- [Connect your project](#connect-your-project)
- [Run a pipeline](#run-a-pipeline)
- [Repair a pipeline](#repair-a-pipeline)
- [The baseline](#the-baseline)
- [Scheduled runs](#scheduled-runs)
- [Repair without a human](#repair-without-a-human)
- [Models](#models)
- [History and statistics](#history-and-statistics)
- [Where your data is stored](#where-your-data-is-stored)
- [Troubleshooting](#troubleshooting)
- [Commands](#commands)
- [Use your own agent](#use-your-own-agent)
- [Interface glossary](#interface-glossary)

## How it works

1. You connect a folder with Python scripts. The app runs them, by button or on a schedule.
2. After the first successful run the app saves the **baseline**: row counts, column sums and the share of
   empty values in your DuckDB database.
3. When a script crashes, or the data moves too far from the baseline, you start the agent.
4. The agent finds the cause and writes a fix. The app tests it on a copy of the folder and the database.
5. You see the changed lines and decide whether to apply them. You can undo the fix later.

> **Do not run the agent on scripts that write to Postgres, cloud storage or APIs.** Only the folder and
> the DuckDB file are copied. A test of a fix would change the real external data.

## Start the app

```powershell
pipeline-repair
```

The app opens at http://127.0.0.1:8765 and is available only on your computer. Keep the terminal window
open while you use it. To stop the app, press Ctrl+C there.

Ollama must be running, otherwise the agent cannot start. Running pipelines works without it.

If port 8765 is taken, choose another one:

```powershell
pipeline-repair --port 8800
```

## Learn on the example

The example is a small shop with four scripts. It takes a few minutes and does not touch your projects.

![First screen](images/app-welcome.png)

1. On the first screen click «Добавить примеры» (Add examples). The «Магазин» (Shop) pipeline appears.
2. Click «Запустить всё» (Run all). All four scripts pass, and the app saves the baseline.

   ![All scripts passed](images/app-healthy.png)

3. Open a second terminal and break the data. This renames the price column in the orders file:

   ```powershell
   pipeline-repair example rename
   ```

4. Run «Загрузить заказы» (Load orders) with the triangle button on its card. The script fails, and the
   app shows the error.

   ![The script failed](images/app-failed.png)

5. Click «Починить» (Repair). The first start takes longer because the model has to load. On a laptop with
   a 4 GB graphics card, the 7B model needed about 40 seconds for this example.
6. Check the proposed change and click «Применить и запустить» (Apply and run).

   ![The proposed fix](images/app-fix.png)

7. To return to the start, click «Что исправил агент» (What the agent fixed), then «Откатить правку» (Undo
   the fix), and restore the data:

   ```powershell
   pipeline-repair example reset
   ```

The example has other breakages too. Start each one from a healthy state.

| Command | What happens |
|---|---|
| `pipeline-repair example rename` | The script crashes because a column was renamed |
| `pipeline-repair example duplicates` | Nothing crashes, but the app notices extra rows |
| `pipeline-repair example lost` | The price column is gone. Code cannot bring it back, so the agent should call a human |
| `pipeline-repair example reset` | Restores the data |

## Connect your project

Click «Добавить папку» (Add folder) on the left, then «Выбрать» (Choose), and select the folder with your
scripts. The app finds the scripts, databases, tests and the `.venv` environment. Check the settings and
click «Добавить пайплайн» (Add pipeline). You can change them later on the «Настройки» (Settings) tab.

### Prepare your scripts

- Scripts run from the pipeline folder. Write paths to the database and files relative to it.
- Do not write the full path to the pipeline folder or the database in your files. Such a script would
  change real data even when it runs in a copy, so the agent refuses to start.
- If the database is outside the pipeline folder, read its path from the `PIPELINE_DB` environment
  variable:

  ```python
  import os
  import duckdb

  con = duckdb.connect(os.environ["PIPELINE_DB"])
  ```

- A script must end with an error if something went wrong. The app looks at the exit code.

### Settings

![Pipeline settings](images/app-settings.png)

**Папка и скрипты (Folder and scripts)**

| Setting | What it does |
|---|---|
| «Отдельные скрипты» (Separate scripts) | Each script is its own task and can run alone |
| «Шаги по порядку» (Steps in order) | If a step fails, the next ones do not start |
| «Аргументы» (Arguments) | Command line arguments for a script |
| «Агент может менять» (Agent may edit) | Files the agent is allowed to change |
| Arrows and the cross | Change the order or stop running a script |
| «Python для скриптов» (Python for the scripts) | Full path to the Python that has your project's libraries. If empty, the app's own Python is used |

Remove the check mark from scripts that only load source files. Otherwise the agent could change what is
loaded instead of fixing the calculation.

**База и проверка данных (Database and data checks)**

| Setting | What it does |
|---|---|
| «Путь к базе DuckDB» (Path to the DuckDB database) | Lets the app compare the data with the baseline and test fixes on a copy |
| «Сверять статистику таблиц с нормой» (Compare table statistics with the baseline) | Turns the comparison on |
| «Общие допуски» (General limits) | How much a value may change: 10% for row counts, 10% for sums, 1 percentage point for empty values |
| «Свои допуски» (Own limits) | A separate limit for a table or a column. An empty field means the general limit |
| «Возвращать базу, если запуск упал» (Restore the database if a run fails) | Puts the database back to its state before the failed run |

Choose limits for your data. A table that grows by 20% every day needs a wider limit. For an important
total, set a narrower one: in our [experiments](RESEARCH.md#what-went-wrong) the 10% limit let a wrong fix
through. Turn off the comparison for tables that hold source files without changes. After a repair the
source is still different from the baseline, and the fix would never pass.

**Дополнительно (More)**

| Setting | What it does |
|---|---|
| «Тесты pytest» (pytest tests) | A folder or file with tests inside the pipeline folder. pytest must be installed in your project's environment |
| «Предел времени на скрипт» (Time limit per script) | 120 seconds by default |

The agent cannot edit the tests. If you have no DuckDB database, add tests: without either of them the app
can only see that a script did not crash.

## Run a pipeline

«Запустить всё» (Run all) starts all scripts. The triangle on a card starts one script. The `<>` button
shows its code.

A run ends in one of these states:

| State | Meaning |
|---|---|
| «Прошёл» (Passed) | All scripts and tests passed, the data is within the limits |
| «Упал» (Failed) | A script or a test failed |
| «Отклонение» (Deviation) | Nothing crashed, but the data moved away from the baseline |
| «Прерван» (Interrupted) | The app could not finish the run |

A deviation is not always an error. If the new numbers are right, click «Данные верные, обновить норму»
(The data is right, update the baseline).

## Repair a pipeline

1. Choose a model at the top right.
2. Click «Починить» (Repair) under the failed run. You can watch each step and stop the agent.
3. Read the result.

The agent first makes a diagnosis, then writes a fix. It has up to 5 attempts and sees why the earlier ones
failed. Each fix goes through the same checks, on a copy:

1. only allowed files are changed;
2. the fix matches the current code;
3. the linter finds no errors;
4. the scripts run;
5. the tests pass, if you have them;
6. the data matches the baseline, if a database is set.

| Result | What to do |
|---|---|
| «Ждёт решения» (Waiting for your decision) | Read the changed lines, then apply or reject the fix |
| «Агент позвал человека» (The agent called a human) | The agent thinks code cannot fix this. Check the source data |
| «Кончились попытки» (Out of attempts) | No fix passed the checks and your code is unchanged. Try a larger model or fix it yourself |
| «Сбой агента» (Agent error) | The reason is shown next to it, for example that Ollama does not answer |

**Read every fix before you apply it.** A fix can pass all checks and still be wrong. In our tests this
happened with 3 of 14 fixes accepted from the 35B model and with 2 of 3 from the 7B model.

After «Применить и запустить» (Apply and run) the app saves the old code, writes the fix and runs the
scripts on the real data. To go back, open the repaired run and click «Откатить правку» (Undo the fix).
If you have edited the file since then, the app will not undo the fix automatically, so that your changes
are not lost.

«Как работал агент» (How the agent worked) shows the steps and time of each check. «Подробная статистика
модели» (Detailed model statistics) shows tokens and speed, and has a button that opens the full
conversation with the model.

## The baseline

![Baseline and current data](images/app-database.png)

The «База» (Database) tab shows the baseline next to what is in the database now.

- The first successful run saves the baseline. New tables are added after later successful runs.
- Saved numbers change only when you ask for it. The agent cannot change them.
- When the data has changed for a good reason, click «Сделать нормой то, что в базе сейчас» (Use the current
  data as the baseline).

Make sure the pipeline works correctly before the first run. If the numbers are already wrong, the app
will treat them as normal.

## Scheduled runs

![Schedule settings](images/app-schedule.png)

On the «Настройки» (Settings) tab, find «Запуск по расписанию» (Scheduled runs) and choose one of the
options:

- «Через равное время» (At equal intervals): every N minutes;
- «В заданное время» (At a set time): for example, at 06:00 on weekdays.

Click «Сохранить» (Save). The next run time appears under the pipeline name.

- The schedule works while the app is open and the computer is awake. Missed runs are not repeated.
- A run is skipped if the pipeline is busy or a fix is waiting for your decision. The pipeline page shows
  why.
- Old successful scheduled runs are deleted from the history once there are more than 1,000 newer runs.
  Runs you started yourself are kept.

## Repair without a human

![Agent settings](images/app-agent-settings.png)

Two settings in the «Агент» (Agent) section decide how independent the agent is:

| Setting | Options |
|---|---|
| «Если скрипт упал или данные отклонились» (If a script failed or the data moved) | «Ждать кнопки» (Wait for the button) or «Чинить сразу» (Repair at once) |
| «Когда правка прошла проверку» (When a fix passes the checks) | «Показать мне» (Show me) or «Применить сразу» (Apply at once) |

A safe combination for scheduled runs is «Чинить сразу» with «Показать мне»: in the morning a tested fix
is waiting for you, and your code is unchanged.

«Применить сразу» works only if the fix was checked by tests or against the baseline. If the run after the
fix fails, the app puts the old code and database back. This does not protect you from a fix that passes
the checks but calculates the wrong thing.

After a scheduled failure the agent does not start again on an error it has already tried and failed to
repair. You can still start it with the button.

## Models

![Models page](images/app-models.png)

The «Модели» (Models) page lists the models and shows whether they are ready.

| Status | Meaning |
|---|---|
| «готова» (ready) | The model can be used |
| «не скачана» (not downloaded) | Run `ollama pull` with the name from the second column |
| «нет связи» (no connection) | Ollama does not answer at this address |

| Model | Download | What to expect |
|---|---|---|
| `qwen2.5-coder:3b` | 1.9 GB | Rarely fixes anything. Good for checking that everything is connected |
| `qwen2.5-coder:7b` | 4.7 GB | Handles simple renames, often fails on the rest |
| `qwen4:35b-a3b` | Needs about 24 GB of video memory | Fixed 11 of 18 breakages in our [tests](RESEARCH.md) |

To add another model from Ollama, click «Добавить модель» (Add model), enter any title and the exact name
in Ollama, and click «Сохранить» (Save).

### Model on another computer

If your server has a larger GPU, run Ollama there and connect through an SSH tunnel. Open the tunnel in a
separate terminal and keep it open. Replace `<port>`, `<user>` and `<address>` with your own:

```powershell
ssh -N -L 11435:localhost:11434 -p <port> <user>@<address>
```

Then enter `http://localhost:11435` in the «Адрес» (Address) field of the model and save. Your code, logs
and error messages will be sent to that server.

## History and statistics

![Run history](images/app-history.png)

The «История» (History) tab keeps the runs and the agent's decisions. Click a row to open a run.

The «Статистика» (Statistics) page shows, for each model, how repairs ended, how long they took and how
the context was used. The app does not know which fixes were really correct, so this page shows your
decisions. The «Эксперименты» (Experiments) tab works only when the app runs from the repository.

## Where your data is stored

| Place | What is there |
|---|---|
| `.pipeline-repair` in your home folder | Models, settings, baselines, run history |
| `.pipeline-repair/pipelines/<name>` | Everything about one pipeline |
| `app_data` in the repository | The same, if you run the app from the repository |

To use another place, set the `PIPELINE_APP_DATA` environment variable before you start the app.

The app writes to your project folder only when you apply or undo a fix. Your scripts write there as usual,
and after a failed run the app restores the database.

«Убрать из приложения» (Remove from the app) at the bottom of the settings deletes the settings, baseline
and history of a pipeline. Your scripts and database stay.

## Troubleshooting

| Problem | What to do |
|---|---|
| The terminal does not find `pipeline-repair` | Run `uv tool update-shell` and open a new window |
| The port is taken | The app may already be open. Otherwise start it with `--port 8800` |
| The «Починить» button is grey | The reason is written under it: the model is not ready, the code has changed, or there were newer runs. Run the script again |
| `ModuleNotFoundError` in the log | The scripts use a Python without your libraries. Set «Python для скриптов» to the Python of your project |
| The app says pytest is missing | Install pytest in your project's environment or clear the tests field |
| The agent refuses because of a full path | Make the path relative or read it from `PIPELINE_DB` |
| The agent runs out of attempts | Try a larger model. The agent is best at SQL inside Python and weaker with pandas |
| The first repair is slow | The model is loading. If it does not fit in video memory, every request is slow |
| Good data is marked as a deviation | Update the baseline or widen the limit for that table |

## Commands

| Command | What it does |
|---|---|
| `pipeline-repair` | Starts the app and opens the browser |
| `pipeline-repair --port 8800` | Uses another port |
| `pipeline-repair --no-browser` | Does not open the browser |
| `pipeline-repair --agent <module>` | Uses another agent |
| `pipeline-repair --version` | Shows the version |
| `pipeline-repair example <action>` | Breaks or restores the example data |

The repository also has a simple agent that asks for the cause and the fix in one request:

```powershell
pipeline-repair --agent pipeline_repair.agent.simple
```

## Use your own agent

`--agent` takes the name of any Python module. The app also looks for it in the folder you started from.
The module needs a number `NUM_CTX`, the context size in tokens, and a function:

```python
def solve(incident, run_dir, model, on_event=None): ...
```

The `incident` folder contains `broken/` with a copy of the code, `run.log`, `report.json` with the failed
checks, and `project.json` with the settings and baseline. Check a fix with `verify` from
`pipeline_repair/sandbox/verifier.py`, and write logs to `run_dir` as described in
[METRICS_LOG.md](METRICS_LOG.md) (in Russian). The simplest example is
[`simple.py`](../pipeline_repair/agent/simple.py).

Call `on_event` to show progress in the app. Every event has an `iteration` field.

| Event | Other fields |
|---|---|
| `ask` | `stage`: `diagnose` or `fix`, optional |
| `diagnosis` | `reason`, `category`, `can_fix` |
| `answer` | `reason`, `category`, `can_fix`, `edits` |
| `verified` | `report`, `stage_ms` |
| `repeat` | `repeat_of`: the attempt with the same fix |
| `bad_answer` | `problem` |

## Interface glossary

| In the app | English |
|---|---|
| Пайплайны | Pipelines |
| Добавить папку | Add folder |
| Добавить примеры | Add examples |
| Выбрать папку | Choose folder |
| Продолжить | Continue |
| Добавить пайплайн | Add pipeline |
| Задачи, История, База, Настройки | Tasks, History, Database, Settings |
| Модель агента | Agent's model |
| Запустить всё | Run all |
| Починить | Repair |
| Попробовать ещё раз | Try again |
| Остановить | Stop |
| Применить и запустить | Apply and run |
| Отклонить | Reject |
| Откатить правку | Undo the fix |
| Что исправил агент | What the agent fixed |
| Как работал агент | How the agent worked |
| Сверка с нормой | Comparison with the baseline |
| Лог запуска | Run log |
| Норма | Baseline |
| Допуск | Limit |
| Сохранить, Отменить | Save, Cancel |
| Статистика, Модели | Statistics, Models |
| Сменить тему | Switch theme |
