# STATUS

**Last updated:** 2026-12-14
**Recommendation:** Maintain with fixes; ship no new features until one of the trigger conditions below fires.

## What this repo is today

- One stdlib-only Python script (`scripts/run_benchmark.py`, 447 lines)
  that hits any OpenAI-compatible `/v1/chat/completions` endpoint and
  emits a JSON summary with latency percentiles, throughput,
  cost-per-1K-tokens, and per-request raw data.
- One test file (`scripts/test_run_benchmark.py`, 27 cases,
  stdlib `unittest`) covering the two security-critical helpers
  introduced 2026-09-19: `safe_filename_segment` (with a containment
  property test across 7 evil inputs) and the `MAX_RESPONSE_BYTES`
  response-body cap in `make_request` (with a mocked-oversize failure
  case and a small-body positive companion).
- A second test file (`scripts/test_readme_claims.py`, 10 cases, added
  2026-12-14) that pins the README against the code: the unique and
  total prompt counts, the test-case count, the absence of device
  telemetry, and the disclosure that `results/` is gitignored. Added
  after an outside reader believed the README's description of a
  ShareGPT corpus and thermal-throttling guards, neither of which
  exists — see below.
- One README describing both what the script does and what the matrix
  is *designed* to do, with every claim marked `[implemented]` or
  `[designed, not implemented]`. Note for anyone reading a local
  checkout: the mock-result JSON under `results/` is **not** in the
  repository — `results/` is gitignored.
- No `requirements.txt` / `pyproject.toml` / `setup.py` — the
  stdlib-only property is enforced by convention, not by tooling.

## What this repo is NOT

- **Not run against real GPUs yet.** The results table in the README
  ("Qwen3 8B on L4 vs A10G vs H100 …") is aspirational. Actual sweeps
  require the `gpu-lab` component `model-bench` to be up.
- **Not a matrix driver.** `run_matrix.py` and `analyze.py` are
  referenced in prior drafts but do not exist. A future matrix driver
  should also be stdlib-only.
- **Not a service.** It's a one-shot script an operator invokes on a
  GPU instance; there's no long-running process, no scheduler, no
  persistence beyond the JSON files.

## Known-safe properties (as of 2026-09-22)

- `--model` / `--engine` / `--gpu-type` values are sanitised through
  `safe_filename_segment` before being joined to `--output`; a
  belt-and-suspenders parent check ensures the resolved path stays
  inside `--output` even if the sanitiser is ever weakened.
- Response bodies over 8 MiB are refused with `success=False` and an
  explicit error string, rather than silently truncated (which would
  parse as malformed JSON and look like a real 500 from the endpoint).
- `go`-style Python: no third-party dependencies, no
  `pip install` step, no `venv`-management before the benchmark runs.

## When to touch this repo

Do work here only when at least one of these fires:

1. **A real GPU sweep is being run.** Add whatever driver / harness is
   needed to make the sweep reproducible, but keep the constraint:
   stdlib-only, no new deps without a documented reason.
2. **A benchmark result changes an inferctl `simulate` prediction.**
   The `simulate` command in `inferctl` claims heuristics; when a real
   run contradicts one, update the constant in `pkg/models/simulate.go`
   (in the inferctl repo) and add the datapoint to `results/` here.
3. **A security finding lands on `run_benchmark.py`.** The Saturday
   audit (2026-09-19) closed two: filename sanitisation and response
   cap. Any future audit should add its findings to
   `test_run_benchmark.py` before shipping the fix, not after.
4. **A new inference engine ships that changes the OpenAI-compatible
   API contract.** The script assumes `usage.{prompt,completion,total}_tokens`
   in the response. If an engine emits a different schema, either
   patch here or wrap that engine to conform.
5. **The stdlib-only property is broken.** If a future contributor
   adds a third-party import, the fix is either revert or add the
   corresponding pin AND a justification comment in the module docstring.
6. **A README claim stops matching the code.** Added 2026-12-14 after
   the drift below. `test_readme_claims.py` now catches the
   mechanically-checkable half automatically; the rest (the designed
   matrix, the workload prose) is marked in the README rather than
   asserted, because a brittle guard on prose fails for the wrong
   reasons and gets deleted.

If none of the above fires, this repo is idle by design. It has been
cold for months at a time and that is fine — a benchmark script's
value is in the property that it hasn't changed, not in commit
cadence.

## Drift found 2026-12-14 — the README described a repo that does not exist

The README was written in the present tense for a project that was mostly
designed rather than built, and the overstatement was **believed by an
outside reader**: a research report describing this project credited it
with a ShareGPT prompt corpus, thermal-throttling guards and published
open data. All three came from the README. What the code has:

| README said | Code has |
|---|---|
| "100 prompts from ShareGPT (real user conversations)" | 15 entries in three hardcoded pools, **11 unique** — the long pool is one prompt five times, all hand-written |
| "Monitor for thermal throttling (GPU temp >80C invalidates run)" | no temperature read anywhere. The only `temperature` in the script is the sampling parameter in the request body |
| "Report mean, p50, p95, p99, and standard deviation" | no `statistics.stdev` call exists |
| "Each configuration runs 3 times (cold start runs 5 times)" | one run per invocation; no repetition logic and no cold-start workload |
| "Discard first 10 requests as warmup" | 5 requests, latency workload only; throughput and sustained have none |
| "GPU memory usage / GPU utilization" as measured metrics | no telemetry source of any kind |
| 5 workload profiles | 3 (`latency`, `throughput`, `sustained`); cold-start and multi-model do not exist |
| throughput "50 concurrent users, 500 total requests" | those are the *function* defaults and unreachable from the CLI, which defaults to 10 and 100 |
| sustained "10 concurrent users for 10 minutes" | `min(--concurrency, 10)` for `--duration-minutes`, default **2** minutes |
| "Results are published in `results/` as CSV and JSON. Analysis with charts is in `analysis/`." | `results/` is gitignored, there is no CSV writer, and `analysis/` holds no tracked file |

Two lessons worth keeping:

1. **The only caveat was an HTML comment.** `<!-- Results will be added
   after benchmark runs -->` does not render on GitHub, so the rendered
   page asserted open data with nothing qualifying it. A caveat a reader
   cannot see is not a caveat.
2. **`STATUS.md` was honest and nobody read it.** This file already said
   the results table was "aspirational" and that `run_matrix.py` did not
   exist. That did not help, because the README is the public face and a
   reader has no reason to look for a second file that contradicts it.
   Fix the document people actually read.

## Defect found 2026-12-17 — every concurrent throughput figure was wrong

`aggregate_results` derived its throughput denominator from
`sum(r.total_ms for r in successful) / 1000` — the sum of per-request
**latencies**, not elapsed time. For the sequential `latency` workload
those are approximately equal. For `throughput` and `sustained`, both
concurrent, the sum is the elapsed time multiplied by however many
requests were in flight. Measured on a synthetic 500-request run at
concurrency 50, each request 1000 ms with 100 completion tokens, against
a true wall clock of 10.0 s:

| metric | reported | true | error |
|--------|----------|------|-------|
| `tokens_per_second` | 100.0 | 5000.0 | 50x low |
| `requests_per_second` | 1.0 | 50.0 | 50x low |
| `cost_per_1k_tokens` | 0.002222 | 0.000044 | **50x high** |
| `tokens_per_dollar` | 450000 | 22500000 | 50x low |

Both concurrent drivers already measured the elapsed time. Each computed
`duration = time.perf_counter() - start` and assigned it to
`bench.duration_seconds` one line *after* `aggregate_results` had
divided by the wrong thing. The right number was in hand, measured, and
stored on the same object — it arrived one line too late to be used, and
was then printed beside the figure it contradicted.

**Any throughput or cost figure this tool produced for a concurrent
workload before 2026-12-17 is wrong by its concurrency factor and is not
comparable with figures produced after.** Latency percentiles (`ttft_*`,
`e2e_*`, `tpot_p50_ms`) are computed per request and are unaffected.

Two lessons, both about where the guard went rather than what it checks:

1. **The defect was in the callers, not in the arithmetic.**
   `aggregate_results` computed the right answer for the input it was
   handed. Two of its three callers had the elapsed time and did not
   pass it. So two of the new cases are structural — every
   `aggregate_results` call site must pass `wall_clock_sec`, and no
   caller may assign `duration_seconds` afterwards — because a fourth
   workload driver would otherwise reintroduce the bug with every
   behavioural case still green.
2. **The count guard checked one of the two documents it was written
   for.** `ReadmeTestCountClaim`'s own docstring opened with "both the
   README and STATUS.md said 11 for a 19-case suite", and it only ever
   read the README. Growing the suite from 19 to 27 turned the README
   claim red and left line 12 of this file saying 19. It now checks both
   documents, both test files, and — the part that matters more than any
   row — refuses to let a count worded past its regex sit in a document
   looking verified. The first version of that widened pattern anchored
   on a parenthesis after the filename, matched the README and skipped
   every claim here, where the parenthesis is on the other side; the
   completeness row is what reported it.

## Related repos

- `inferctl` — the `simulate` command's heuristics are what this
  benchmark validates.
- `gpu-lab` — the Terraform that spins up the target GPU instance
  (`model-bench` component) this script runs against.
