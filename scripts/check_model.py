import json
import sys
import time

import ollama

model = sys.argv[1]
code = "\n".join(f'df["col_{i}"] = df["col_{i}"].astype(float)' for i in range(150))

for run in range(1, 4):
    prompt = f"""Запуск {run}. Пайплайн упал: KeyError: 'col_77'.
Код файла stg_items.py:
{code}
Верни JSON с полями file, column, cause."""
    start = time.perf_counter()
    r = ollama.chat(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        format="json",
        options={"temperature": 0, "num_ctx": 8192, "num_predict": 500},
    )
    seconds = time.perf_counter() - start
    try:
        answer = json.loads(r["message"]["content"])
    except json.JSONDecodeError:
        answer = "НЕВАЛИДНЫЙ JSON"
    print(f"{run}: {seconds:.1f} c, токенов на входе {r['prompt_eval_count']}, на выходе {r['eval_count']}")
    print("  ", answer)
