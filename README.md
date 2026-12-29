# Pipeline Repair

**[Research and results](docs/RESEARCH.md)** · **[User guide](docs/USER_GUIDE.md)** · [Download](https://github.com/IlyaLyamin/pipeline-repair-agent/releases)

A local AI agent that fixes broken data pipelines. The app runs your Python scripts, notices crashes
and unexpected changes in the data, and asks a model to find the cause and propose a fix. Every fix is
first tested on a copy of your folder and database, and reaches your code after you approve it.

The model runs through [Ollama](https://ollama.com) on your computer, so your code and data are not
sent anywhere.

![A proposed fix in the app](docs/images/app-fix.png)

**How well it works.** We tested the agent on 22 breakages it was not tuned on. With Qwen4 35B it
correctly fixed 11 of the 18 that code can fix, and handed all 4 unfixable ones to a human. 3 of its 14
accepted fixes were wrong, so read each fix before you apply it. The 7B model fixed 1 of 18.
[Full results](docs/RESEARCH.md).

## Installation

You need:

- [Ollama](https://ollama.com/download);
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python apps. If you
  don't have Python 3.12 or newer, uv downloads it for you.

The commands below are for Windows PowerShell.

1. Install uv if you don't have it yet, then open a new terminal window:

   ```powershell
   winget install --id astral-sh.uv
   ```

2. Install Pipeline Repair:

   ```powershell
   uv tool install https://github.com/IlyaLyamin/pipeline-repair-agent/releases/download/v0.1.0/pipeline_repair_agent-0.1.0-py3-none-any.whl
   ```

   You can also download the `.whl` file from the
   [Releases](https://github.com/IlyaLyamin/pipeline-repair-agent/releases) page and pass its path to
   the same command. `pipx install` works in place of uv.

3. Download a model (4.7 GB):

   ```powershell
   ollama pull qwen2.5-coder:7b
   ```

4. Start the app:

   ```powershell
   pipeline-repair
   ```

The app opens in your browser at http://127.0.0.1:8765. Press Ctrl+C in the terminal to stop it.
If the terminal can't find the command, run `uv tool update-shell` and open a new window.

The interface is in Russian, so the steps below give each button name with a translation.

## Try the example

1. Click «Добавить примеры» (Add examples) and run the «Магазин» (Shop) pipeline. All scripts should
   pass.
2. Break the data. This renames the price column in the orders file:

   ```powershell
   pipeline-repair example rename
   ```

3. Run «Загрузить заказы» (Load orders) again. The script fails. Click «Починить» (Repair) and review
   the proposed fix.
4. If you applied the fix, click «Откатить правку» (Undo the fix) to restore the code. Then restore the
   data:

   ```powershell
   pipeline-repair example reset
   ```

## Connect your own project

1. Click «Выбрать папку» (Choose folder) and select the folder with your scripts. The app finds the
   scripts, database, tests and `.venv` environment on its own.
2. Check the settings:
   - **Scripts.** Whether they run separately or as ordered steps, and which ones the agent may edit.
   - **Python for the scripts.** The Python that has your project's libraries. If no `.venv` was found,
     enter the path yourself.
   - **DuckDB database.** The app uses it to compare row counts, sums and the share of empty values.
   - **pytest tests.** If you have them, pytest must be installed in your project's environment.
3. Run the pipeline while it still works. The app saves the database statistics as the baseline.
4. To run the pipeline automatically, set a time in «Настройки» (Settings) under «Запуск по расписанию»
   (Scheduled runs). The schedule works while the app is open.
5. When something breaks, click «Починить» (Repair), review the fix and apply it. You can undo it later.

What your scripts need:

- Scripts run from the pipeline folder, so use file and database paths relative to it.
- If the database is outside that folder, read its path from the `PIPELINE_DB` environment variable.

Every setting, scheduled runs, larger models and troubleshooting: [user guide](docs/USER_GUIDE.md).

## Limitations

- **Do not run the agent on scripts that write to Postgres, cloud storage or APIs.** Only the folder
  and the DuckDB file are copied, so testing a fix would change the real external data.
- Code changed by the model runs on a copy, but with your user permissions and without isolation from
  the system. Connect only your own projects.
- Only Python scripts are supported. dbt and Airflow are not.
- The agent is best at errors in SQL inside Python (`con.execute`). It is less reliable with pandas
  code.
- Small models often fail. The 7B model is fine for a first try, but use a larger one for real work.
  You can add it on the «Модели» (Models) page.
- The interface is in Russian only. Tested on Windows.

## Update or uninstall

Settings and history are stored in the `.pipeline-repair` folder in your home directory. They are kept
when you update or uninstall the app.

To update, run the install command with the address of the new version. To uninstall:

```powershell
uv tool uninstall pipeline-repair-agent
```

## Development

```powershell
git clone https://github.com/IlyaLyamin/pipeline-repair-agent.git
```
```powershell
cd pipeline-repair-agent
```
```powershell
uv venv
```
```powershell
uv pip install -r requirements.txt
```
```powershell
.\.venv\Scripts\python.exe -m pytest tests
```
```powershell
.\.venv\Scripts\python.exe -m pipeline_repair
```

When you run the app from the repository, its settings are stored in `app_data/`. To build the package,
run `uv build`; the files appear in `dist/`. The tool itself is in `pipeline_repair/`, and the other
folders are for the experiments.
