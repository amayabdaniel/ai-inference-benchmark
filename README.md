# AI Inference Benchmark

Rigorous, reproducible benchmark for AI inference in production.

**The question nobody has answered with real data:**
What does it actually cost to serve an LLM per token, across GPU types, inference engines, quantization methods, and multi-model scenarios?

## Why this exists

Every team choosing an inference stack googles for benchmark data and finds:
- Vendor marketing with cherry-picked numbers
- Blog posts testing one model on one GPU
- No cost data, just speed
- No multi-tenant or multi-model scenarios
- Not reproducible

**Status, so the rest of this document reads honestly:** the measurement script is
real and tested; the matrix is designed and not yet run. No benchmark result has
been published from this repository. Everything below is marked **[implemented]**
or **[designed, not implemented]**, and `STATUS.md` carries the same split in more
detail.

What exists today:
- **Cost-aware [implemented]** — cost per 1K tokens and tokens per dollar are
  computed from a supplied GPU hourly rate, not just tokens per second.
- **Dependency-free [implemented]** — stdlib-only, so there is no environment to
  bootstrap before a measurement.
- **Concurrency-aware [implemented]** — sequential, concurrent and sustained
  workloads, with per-request raw data kept in the output.

What is designed and not built:
- **Reproducible provisioning [designed]** — the Terraform lives in
  [gpu-lab](https://github.com/amayabdaniel/gpu-lab) and is invoked by hand; there
  is no automated spin-up → run → tear-down path in this repo.
- **Comprehensive matrix [designed]** — one configuration per invocation; no
  matrix driver (see Test matrix below).
- **Open data [designed]** — `results/` is gitignored (it holds local run
  artifacts); there are no published CSVs and no analysis notebooks in the repo.

## What we measure

### Per-configuration metrics

A metric is **emitted** only if it appears in the output JSON. The script talks to
an OpenAI-compatible HTTP endpoint and nothing else — it reads no GPU telemetry, so
every device-side metric below is unimplemented rather than merely unmeasured.

| Metric | Unit | Why it matters | Status |
|---|---|---|---|
| Tokens per second (generation) | tok/s | Raw speed | emitted |
| Time to first token (TTFT) | ms | User-perceived latency | emitted (p50/p95/p99) |
| Time per output token (TPOT) | ms | Streaming smoothness | emitted (p50) |
| End-to-end latency (p50/p95/p99) | ms | SLO planning | emitted |
| Cost per 1K tokens | $ | The number that matters for business | emitted, from `--gpu-rate` |
| Tokens per dollar | tok/$ | Efficiency for comparison | emitted |
| Error rate | % | Whether the run is worth reading at all | emitted |
| GPU memory usage | GB | Determines which GPU fits | **not implemented** — no telemetry source |
| GPU utilization | % | Are you wasting capacity? | **not implemented** — no telemetry source |
| GPU power / energy per token | W, J/tok | Efficiency on a power-limited box | **not implemented** |
| Cold start time | s | Model loading latency | **not implemented** — no cold-start workload |
| Max concurrent users before degradation | count | Scaling limits | **not implemented** — the sweep that would find it is manual |

### Test matrix — designed, not implemented

None of the following has been run. There is no matrix driver: `run_benchmark.py`
measures one configuration per invocation, and the sweep below would be a manual
loop over it. GPU hourly rates are the list prices used for the cost arithmetic and
go stale; pass the real one with `--gpu-rate`.

**Models:**
- Qwen3 8B (small, fast)
- Llama 3.3 8B (popular)
- Mistral 7B (efficient)
- Qwen3 32B (medium)
- Llama 3.3 70B (large)

**GPU types:**
- T4 (16GB, $0.35/hr) — budget
- L4 (24GB, $0.80/hr) — mid-range
- A10G (24GB, $1.01/hr) — AWS default
- A100-40GB ($3.40/hr) — high-end
- A100-80GB ($4.10/hr) — premium
- H100 ($8.00/hr) — top tier

**Inference engines:**
- vLLM (PagedAttention, dominant OSS)
- Ollama (local-first, developer favorite)
- SGLang (fast, structured generation)

**Quantization:**
- FP16 (baseline)
- Q8 (8-bit)
- Q4_K_M (4-bit, GGUF)
- AWQ (4-bit, vLLM native)

## Methodology

### Workload profiles

`--workload` accepts `latency`, `throughput`, `sustained` or `all`. The figures
given are the CLI defaults, not the function defaults — some of the latter are
unreachable from the command line.

**1. Single-user latency test [implemented]**
- `--num-requests` sequential requests, default 100
- 5 warmup requests first, discarded; they are not counted in the output
- Prompts drawn from the short and medium pools, cycled
- Measures: TTFT, TPOT and e2e latency percentiles

**2. Throughput test [implemented]**
- `--concurrency` workers over `--num-requests` total, defaults 10 and 100
- Prompts cycled across all three pools
- No warmup
- Measures: tokens/sec, aggregate throughput, error rate

**3. Sustained load test [implemented]**
- `min(--concurrency, 10)` workers for `--duration-minutes`, default 2 minutes
- No warmup
- Measures: latency stability and error rate over time. It does **not** measure
  memory growth — that needs device telemetry this script does not collect.

**4. Cold start test [designed, not implemented]**
- Time from `docker run` to first successful inference, 5 repetitions
- There is no such workload in the script and no container lifecycle control.

**5. Multi-model test [designed, not implemented]**
- 2 models sharing one GPU, alternating requests
- The script takes a single `--model` and has no cross-model interference logic.

### Prompt dataset

**What the script actually uses:** 15 entries across three hardcoded pools
(`PROMPTS_SHORT`, `PROMPTS_MEDIUM`, `PROMPTS_LONG`) in `run_benchmark.py`, of which
**11 are unique** — the long pool is one prompt repeated five times. They are
hand-written English prompts about programming and systems topics, not sampled
conversations, and the bucket names describe intent rather than a measured token
count. `test_readme_claims.py` pins that count against this paragraph, because the
previous wording claimed a corpus that does not exist and an outside reader
reasonably believed it.

**Designed, not implemented:** a fixed corpus of ~100 real conversations
(ShareGPT-style) bucketed by measured token length, pinned by content hash so a run
manifest can name the exact corpus it used. This is the single change that would
make cross-configuration comparisons defensible, and it is the first thing to build
before any sweep.

### Statistical rigor — mostly designed, not implemented

Stated plainly because a benchmark that overstates its own rigour is worse than one
that states none:

| Practice | Status |
|---|---|
| p50 / p95 / p99 of TTFT and e2e latency | **implemented** |
| Per-request raw data retained in the output JSON | **implemented** |
| Warmup discarded | **partially** — 5 requests, latency workload only; the throughput and sustained workloads have none |
| Repetitions per configuration | **not implemented** — one run per invocation; repeating is manual and nothing aggregates across runs |
| Standard deviation | **not implemented** — no `statistics.stdev` call anywhere |
| Confidence intervals on p95/p99 | **not implemented** |
| Thermal-throttling guard (invalidate a run above a temperature) | **not implemented** — no temperature is read. The only `temperature` in the script is the sampling parameter in the request body |
| Randomised run order | **not implemented** |

Until the repetition and interval work lands, a single number out of this script is
one sample, and differences between configurations should not be reported as
findings.

## Running the benchmark

### Prerequisites

- GCP account with GPU quota (or use gpu-lab Terraform)
- Docker + NVIDIA Container Toolkit on the target machine
- Python 3.10+ (for `list[T]` PEP 585 generics used in `run_benchmark.py`)

### Dependencies

`scripts/run_benchmark.py` is **stdlib-only by design** — it uses only
`argparse`, `json`, `re`, `statistics`, `time`, `concurrent.futures`,
`dataclasses`, `datetime`, `pathlib`, `typing`, `urllib`. There is no
`requirements.txt`, `pyproject.toml`, or `setup.py`, and this is
deliberate: a benchmark script that has to bootstrap its own Python
environment before it can measure anything is a benchmark script that
measures the wrong thing. Any change that adds a third-party import
should also state why the stdlib version wasn't enough, and add the
matching pin.

### Quick start

```bash
# Spin up a GPU instance
cd ../gpu-lab && make model-bench-up

# SSH in and run
make model-bench-ssh

# On the instance:
git clone https://github.com/amayabdaniel/ai-inference-benchmark.git
cd ai-inference-benchmark

# Run a single benchmark (e.g., Qwen3 8B on vLLM)
python3 scripts/run_benchmark.py \
  --model qwen3:8b \
  --engine vllm \
  --workload all \
  --output results/
```

Matrix drivers (`run_matrix.py`, `analyze.py`) referenced in earlier
drafts are not yet in the repo — for a full sweep, invoke
`run_benchmark.py` per configuration and aggregate the JSON files from
`results/`. When a matrix driver is added, it will also be stdlib-only.

### Running tests

The security-critical helpers in `run_benchmark.py` are covered by
`scripts/test_run_benchmark.py` (27 cases, stdlib `unittest`):

```bash
python3 -m unittest scripts.test_run_benchmark -v
python3 -m unittest scripts.test_readme_claims -v
```

The suite pins the filename-sanitiser containment property (arbitrary
`--model` / `--engine` / `--gpu-type` values cannot escape `--output`),
the response-body cap (a rogue endpoint returning >8 MiB is refused, not
silently truncated), and the throughput denominator.

That last group was added 2026-12-17 against a live defect.
`aggregate_results` derived `tokens_per_second` and
`requests_per_second` from `sum(r.total_ms) / 1000` — the sum of
per-request *latencies*. For the sequential latency workload that is
approximately the elapsed time; for the two **concurrent** workloads it
is the elapsed time multiplied by however many requests were in flight,
so throughput was understated and `cost_per_1k_tokens` overstated by
exactly the concurrency factor. Measured on a synthetic 500-request run
at concurrency 50 against a true wall clock of 10.0 s:

| metric | reported | true | error |
|--------|----------|------|-------|
| `tokens_per_second` | 100.0 | 5000.0 | 50x low |
| `requests_per_second` | 1.0 | 50.0 | 50x low |
| `cost_per_1k_tokens` | 0.002222 | 0.000044 | **50x high** |
| `tokens_per_dollar` | 450000 | 22500000 | 50x low |

Both concurrent drivers already measured the elapsed time and assigned
it to `duration_seconds` one line *after* the division had happened, so
the correct denominator was on the same object the whole time. Two of
the new cases are structural rather than behavioural: every
`aggregate_results` call site must pass `wall_clock_sec`, and no caller
may assign `duration_seconds` afterwards — the defect was in the
callers, not in the arithmetic, and a fourth workload driver would
reintroduce it with every behavioural case still green.

**Any throughput or cost figure recorded by this tool before
2026-12-17 from a concurrent workload is wrong by its concurrency
factor and is not comparable with figures recorded after it.** Latency
percentiles are unaffected.

### Tear down

```bash
cd ../gpu-lab && make model-bench-down
```

## Results

**No benchmark result has been published from this repository.**

`results/` is in `.gitignore` — it holds local run artifacts, and the JSON written
there stays on the machine that produced it. There is no CSV writer and no
`analysis/` directory. Earlier wording here promised published CSVs and charts; the
only caveat was an HTML comment, which GitHub does not render, so the rendered page
asserted open data that was not there.

Before a result from this script is worth publishing it needs, in order: the fixed
prompt corpus, repetitions with intervals, and device telemetry (power, clocks,
temperature, throttle reasons) so a number can be read against the thermal state
that produced it.

## Related projects

- [inferctl](https://github.com/amayabdaniel/inferctl) — the `simulate` command predictions are validated against this benchmark
- [gpucast](https://github.com/amayabdaniel/gpucast) — cost tracking based on the same metrics this benchmark measures
- [gpu-lab](https://github.com/amayabdaniel/gpu-lab) — Terraform infrastructure to run these benchmarks

## License

Apache 2.0
