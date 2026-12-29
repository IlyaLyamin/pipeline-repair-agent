# Can a local model repair a broken data pipeline?

We broke a small data pipeline in 32 different ways and asked an AI agent running on open models to
repair it. Every fix the agent accepted was compared with a hidden reference result, so we know which
repairs were right and which only looked right.

**Main result.** On 22 breakages that were not used for tuning, the full agent with Qwen4 35B correctly
fixed 11 of 18 fixable ones (61%). 3 of its 14 accepted fixes were wrong, although they passed every
check the agent could see. All 4 breakages that code cannot fix were handed to a human. The models that
fit on a laptop, 7B and 3B, fixed 1 and 0 of 18.

A simpler agent with the same 35B model fixed 13 of 18. The difference is too small to say which agent
is better, but it means the extra diagnosis step did not show a benefit.
[Why this may have happened](#simple-agent-or-full-agent).

![What happened to the 22 test breakages](images/outcomes.png)

## Contents

- [The task](#the-task)
- [The breakages](#the-breakages)
- [The agents](#the-agents)
- [How a fix is checked](#how-a-fix-is-checked)
- [Metrics](#metrics)
- [Results on the test set](#results-on-the-test-set)
- [What went wrong](#what-went-wrong)
- [Development experiments](#development-experiments)
- [Limitations](#limitations)
- [Reproduce the results](#reproduce-the-results)
- [Who did what](#who-did-what)

## The task

The pipeline reads the open
[Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) of Brazilian online orders
and calculates daily revenue for each product category. It has four steps written in Python with DuckDB
SQL: load the CSV files, clean the orders, clean the items, build the revenue table.

The agent receives the broken code, the run log, and a report from the checks. It has to change the
pipeline code so that the result is right again, or say that a human is needed. It cannot edit the
loading step, the tests or the data. Otherwise it could hide a problem instead of fixing it.

## The breakages

We wrote 32 breakages. Some change the source files, others change the code. 10 of them make a script
crash. The other 22 are silent: the pipeline finishes, but the numbers are wrong.

| Class | What breaks | Development | Test |
|---|---|---|---|
| `schema_drift` | A column was renamed | 2 | 4 |
| `type_format` | A value comes in another format or type | 2 | 3 |
| `nulls` | Empty values appear or are handled wrongly | 1 | 3 |
| `join_fanout` | Duplicates multiply rows in a join | 1 | 3 |
| `filter_time` | A filter or a date selects the wrong rows | 1 | 3 |
| `silent_logic` | The formula is wrong | 2 | 2 |
| `unrecoverable` | The data is gone and code cannot bring it back | 1 | 4 |
| **Total** | | **10** | **22** |

We tuned the agents only on the 10 development breakages. The 22 test breakages were kept aside and used
to measure quality. Both sets are published: [development](../chaos/catalog.yaml),
[test](../chaos/catalog_test.yaml).

## The agents

**The simple agent** asks the model once per attempt for both the cause and the fix. If a fix fails, the
next request contains all earlier fixes and their results.

**The full agent** splits the work into steps:

1. Ordinary code reads the log and finds the failed step, the error type and the likely class.
2. The model makes a diagnosis. Code checks that the file and lines it names exist and may be edited.
3. The model writes a fix as a replacement of a code fragment.
4. The fix is checked on a copy. If it fails, the error goes into the next request.
5. After two failed fixes the agent asks for a new diagnosis.

Both agents have up to 5 attempts. A fix that repeats an earlier one is not checked again, but it still
uses an attempt. The context is 8,192 tokens and the temperature is 0.

## How a fix is checked

Each fix runs on a copy of the project. The checks go in this order and stop at the first failure:

1. Only allowed files are changed.
2. The fragment to replace is found in the code exactly once.
3. The linter finds no errors.
4. The whole pipeline runs.
5. The tests pass.
6. Row counts and sums are within 10% of a healthy run, and the share of empty values has not shifted.

A fix that passes all six is **accepted**. This is all the agent knows. After the run, a separate script
compares hashes of the output tables with the healthy pipeline. The agent never sees that comparison. If
the tables match, the fix is **correct**. If they do not, it is a **false fix**.

## Metrics

| Metric | Meaning |
|---|---|
| Fix rate | Correct fixes as a share of the fixable breakages |
| False fixes | Wrong fixes as a share of all accepted fixes |
| Handed to a human | The agent refused to fix the breakage or ran out of attempts |
| Time per breakage | From the first request to the final decision |

A false fix is worse than a refusal: the pipeline looks healthy while the report shows wrong numbers.

The set is small, so we give 95% Wilson intervals. To compare two runs on the same breakages we use the
exact McNemar test.

## Results on the test set

![Correct and false fixes with intervals](images/quality.png)

| | Simple, Qwen4 35B | Simple, Flint 1.1 | Full, Qwen4 35B | Full, 7B | Full, 3B |
|---|---|---|---|---|---|
| Correct fixes | **13 of 18 (72%)** | 7 of 18 (39%) | **11 of 18 (61%)** | 1 of 18 (6%) | 0 of 18 |
| 95% interval | 49–88% | 20–61% | 39–80% | 1–26% | 0–18% |
| False among accepted | 2 of 15 (13%) | 3 of 10 (30%) | 3 of 14 (21%) | 2 of 3 (67%) | none accepted |
| 95% interval | 4–38% | 11–60% | 8–48% | 21–94% | – |
| Unrecoverable, handed over | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 |
| Class named correctly | 14 of 22 | 10 of 22 | 16 of 22 | 11 of 22 | 10 of 22 |
| Attempts, mean | 2.5 | 3.5 | 2.5 | 4.4 | 5.0 |
| Repeated fixes | 8 | 27 | 8 | 58 | 84 |

7B and 3B are Qwen2.5-Coder models. The simple agent was not run with them on the test set.

What we see:

- **Model size matters most.** With the same full agent, 35B fixed 11 breakages, 7B fixed one and 3B
  none. The small models mostly send the same wrong fix again.
- **The first attempt decides a lot.** Of the 11 correct fixes by the full agent with 35B, 9 came on the
  first attempt, one on the second and one on the fifth.
- **Unrecoverable breakages reach a human, but often not by choice.** The 35B model recognised 2 of 4. On
  the other two it ran out of attempts because the checks rejected every fix. The checks protect the data
  more reliably than the model's own judgement.

### Result for each breakage

![Result for each test breakage](images/incidents.png)

### Simple agent or full agent

With the same 35B model, the simple agent fixed three breakages that the full agent did not, and the full
agent fixed one that the simple agent did not. With such numbers, the difference can be chance (exact
McNemar test, p = 0.63).

The logs suggest a reason for two of the three losses. The simple agent was told which columns had
disappeared from the source files and which had appeared. The full agent did not get this list in the
experiments. When the purchase date column was renamed to `purchased_at` and `product_id` to `sku`,
DuckDB's error did not mention the new names, so the full agent could only guess. The simple agent fixed
both on the first attempt. We have not rerun the experiment with the list added, so this remains an
explanation and not a measured effect. In the app, the full agent does receive the list.

### Speed

![Time per breakage](images/time.png)

| Full agent | Qwen4 35B | 7B | 3B |
|---|---|---|---|
| Hardware | Server, NVIDIA L40S | Laptop, RTX 3050 4 GB | Laptop, RTX 3050 4 GB |
| Model memory | 22.2 GB | 5.4 GB, 42% on the GPU | 2.3 GB |
| Time per breakage, median | 8.1 s | 110.1 s | 14.3 s |
| Time per breakage, maximum | 30.7 s | 235.9 s | 18.9 s |
| Time to first token, p50 / p95 | 1.2 / 1.7 s | 1.2 / 3.0 s | 0.2 / 0.9 s |
| Time per output token, p50 / p95 | 7 / 8 ms | 121 / 149 ms | 14 / 14 ms |
| Model requests | 85 | 138 | 156 |
| Input tokens, mean per request | 1,665 | 1,705 | 1,603 |
| Output tokens, mean per request | 207 | 130 | 108 |
| Largest share of context used | 43% | 41% | 35% |
| Share of time: model / checks / network | 56 / 26 / 18% | 98 / 2 / 0% | 90 / 7 / 2% |

The 7B model did not fit into the laptop's video memory, so its times say little about the model itself.

An average request of the full agent with 35B looks like this. The split of the input is an estimate
based on text length.

| Part | Tokens | Share of context |
|---|---|---|
| Pipeline code | 499 | 6.1% |
| Instructions | 360 | 4.4% |
| Earlier attempts | 293 | 3.6% |
| Report from the checks | 241 | 2.9% |
| Error log | 217 | 2.6% |
| Model's answer | 207 | 2.5% |
| Answer format | 54 | 0.7% |
| Free | 6,320 | 77.1% |

## What went wrong

These are the 7 fixable breakages that the full agent with 35B did not fix correctly. We read the saved
conversations and ran the three false fixes again to compare the tables.

**False fixes**

- **Orders counted instead of items** (`inc_24`). The code counts distinct orders where it should count
  items. The agent did not find this. It added orders that had not been delivered, which raised the
  count. The number of items ended up 9.7% below the right value and revenue 2.8% above it. Both are
  inside the 10% tolerance, so the checks accepted the fix.
- **Empty category written as "N/A"** (`inc_13`). The agent added a filter that changes nothing. 480 rows
  of the revenue table stayed under "N/A" instead of "unknown". Total revenue was right. All models that
  proposed an accepted fix here got it wrong.
- **Statuses in upper case** (`inc_22`). The agent made the filter ignore case, and the revenue table
  came out exactly right. The intermediate orders table still holds "DELIVERED" instead of "delivered",
  so our strict comparison counts the fix as false.

**Fixable breakages handed to a human**

- **Purchase date and product ID renamed** (`inc_02`, `inc_04`). The model did not know the new column
  names, as described [above](#simple-agent-or-full-agent).
- **Price in centavos** (`inc_09`). The agent understood that it should divide by 100, but it also
  divided the delivery cost, which was already right. Then it sent the same fix three more times.
- **Purchase date replaced by the delivery estimate** (`inc_21`). The agent changed joins and status
  filters but never questioned which date the code reads. No model fixed this one.

Two lessons follow. A wide tolerance lets a wrong fix through, so important tables need their own narrower
limits or tests. And a list of what changed in the source files is worth more than a longer prompt.

## Development experiments

These runs used the 10 development breakages, 9 of them fixable. We chose prompts and settings on them,
and two examples in the fix prompt match development breakages. The numbers therefore show progress during
development. **They are not an estimate of quality.**

| Experiment | What changed | Correct fixes of 9 |
|---|---|---|
| [01](../experiments/01_simple_agent_3_attempts) | Simple agent, 3 attempts | 3B: 0, 7B: 4 |
| [02](../experiments/02_simple_agent_memory_5_attempts) | 5 attempts and memory of earlier fixes | 3B: 0, 7B: 4 |
| [03](../experiments/03_remote_gpu_qwen25_32b) | Rented GPU server, larger model | 7B: 4, 32B: 6 |
| [04](../experiments/04_flint_qwen4_full) | New models | Flint 1.1: 6, Qwen4 35B: 9 |
| [05](../experiments/05_full_agent_35b) | Full agent with 35B, three versions | 8, 9, 9 (simple agent: 9) |
| [06](../experiments/06_full_agent_7b) | Full agent with 7B, three versions | 3, 4, 4 (simple agent: 4) |
| [07](../experiments/07_full_agent_3b) | Full agent with 3B, two versions | 2, 2 (simple agent: 0) |
| [08](../experiments/08_final_agent) | Final version of the full agent | 3B: 3, 7B: 4, 35B: 9 |

Showing the model its earlier attempts did not add any fixes: in experiment 02, 12 of 16 retries by 7B
repeated a fix that had already failed.

On the development set 35B fixed 9 of 9, on the test set 11 of 18. This gap is why we kept a separate
test set.

## Limitations

- The test set has 22 breakages, and the intervals are wide. We cannot rank models or agents that are close.
- Each model was run once per breakage.
- All breakages were written by us for one pipeline. Real failures may look different.
- The agents were compared under slightly different conditions: the full agent did not see which columns
  had changed.
- 35B ran before the other models. After that we fixed one error in the agent: it now retries when Ollama
  cuts off an endless answer. 35B had no such answers, so its results are not affected.
- 35B and Flint ran on a server, 7B and 3B on a laptop, so their times cannot be compared directly.

## Reproduce the results

The published logs contain every request, answer and score. To rebuild the charts from them, follow the
[development setup](../README.md#development) and run:

```powershell
.\.venv\Scripts\python.exe experiments/plot_research.py
```

To repeat a run, download the
[Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) and put the CSV files in
`data/raw`. Then build the breakages:

```powershell
.\.venv\Scripts\python.exe chaos/generate.py
```

And start the agent on the test set:

```powershell
.\.venv\Scripts\python.exe experiments/run_eval.py --agent pipeline_repair.agent.orchestrator --model qwen4:35b-a3b --run-id my_test --incidents test
```

The report appears in `experiments/my_test/test/report`. Qwen4 35B needs a GPU with about 24 GB of memory.

Full reports for the test set, with charts and conversations (in Russian):
[experiment 04](../experiments/04_flint_qwen4_full/test/report/metrics.md),
[experiment 08](../experiments/08_final_agent/test/report/metrics.md).

## Who did what

- **Ilya Lyamin**: the pipeline and its tests, the 32 breakages, the checks and the hidden reference, the
  simple agent, the metrics, experiments 01–04 and 08, the app.
- **Artemiy Gaziev**: the full agent (log analysis, diagnosis, fixes, retry logic) and experiments 05–07.

The project was defended on 29 December 2026: [slides](presentation.pdf) (in Russian).
