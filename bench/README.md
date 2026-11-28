# AI/ML benchmark

`tasks.md` is Frontend's list of base specifications and future changes. `cases.py` fixes a small public interface for each task and independent base/change oracles. For task 4 the experiment uses the offered **1.4× weekend multiplier** change; the weekdays stay fixed.

From the greenline checkout, with the project dependencies installed and `PERUN_API_KEY` and `PERUN_BASE_URL` in greenline's `.env` or environment (model `deepseek-v4.1-flash`):

```text
python -m bench.generate --tasks bench/tasks.md --output bench/data --cache-dir <app-cache>
```

There are five styles per task. Generation sees the base spec and public interface only. Responses must be valid Python files with a `solution.py` and tests. A warm cache supports `--offline`. A rerun accepts identical files and refuses to overwrite different ones. Data generation never imports the generated files.

Backend's `api.bench` can call `bench.eval.evaluate_dataset(dataset_dir, tasks_path, seed, client, score_variant, run_tests)`. `score_variant(path, seed)` must return a real greenline score of the original variant against its base; `run_tests` is Backend's sandboxed runner. The variant's own suite must first collect tests and pass by itself. The base oracle runs separately in a clean copy. The model then sees the change request and **one production file at a time**, and the changed oracle runs in another fresh copy. A timeout, bad baseline, missing variant or harness failure isn't a measured break.

The summary reports the number measured and excluded, top/bottom-half break rates and Spearman correlation with tied ranks. Ties at a half boundary are apportioned proportionally. An undefined statistic is `None`. Calibrate at most once, after a measured dataset exists, and report sample size with the result.
