"""Tests for the two security-critical functions introduced 2026-09-19.

Kept in stdlib `unittest` — same "zero-dependency Python script" property
the rest of `run_benchmark.py` holds; adding pytest or requirements just
to run these tests would defeat the point of that constraint.

Run with:

    python3 -m unittest scripts.test_run_benchmark -v

Or from the scripts/ directory:

    python3 -m unittest test_run_benchmark -v
"""

import contextlib
import importlib.util
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_run_benchmark():
    # Import the sibling module by path so the tests keep working
    # regardless of the current working directory.
    spec = importlib.util.spec_from_file_location(
        "run_benchmark", os.path.join(_HERE, "run_benchmark.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rb = _load_run_benchmark()


class SafeFilenameSegmentTests(unittest.TestCase):
    # The sanitiser replaces anything outside [A-Za-z0-9._-] with `-`,
    # strips leading dots, and returns `unnamed` for degenerate cases.
    # The security property under test is that the RETURNED value is
    # always a single-filename component that cannot escape a `--output`
    # directory when joined with `Path(output_dir) / result`.

    def test_typical_model_name(self):
        # Colons are common in Ollama-style model refs; they must not
        # break the filename.
        self.assertEqual(rb.safe_filename_segment("qwen3:8b"), "qwen3-8b")

    def test_slashes_become_dashes(self):
        # This is the security-critical case. Without the sanitiser
        # (or with the old ":"-only replacement), `foo/bar` produced
        # a two-segment path that `Path(output_dir) / segment` would
        # interpret as a subdirectory.
        self.assertEqual(rb.safe_filename_segment("foo/bar"), "foo-bar")

    def test_traversal_flattened_to_single_segment(self):
        # `../../etc/passwd` becomes something ugly but single-flat.
        # Dots are legitimate filename characters (`.tar.gz`), so we
        # keep them — the load-bearing invariant is "no path
        # separators", not "no dots".
        got = rb.safe_filename_segment("../../etc/passwd")
        self.assertNotIn("/", got)
        self.assertNotIn("\\", got)
        # No leading dots either.
        self.assertFalse(got.startswith("."))

    def test_leading_dot_stripped(self):
        # ".env" would be a hidden file, and lets a caller controlling
        # the model name produce shell-hidden output files.
        self.assertEqual(rb.safe_filename_segment(".env"), "env")

    def test_all_dots_returns_unnamed(self):
        # ".", "..", "..." all resolve to path components that either
        # refer to cwd/parent or start with dots. After stripping
        # leading dots the string is empty, so the sanitiser returns
        # a fixed placeholder instead of an empty filename.
        for evil in [".", "..", "....", "..."]:
            with self.subTest(evil=evil):
                self.assertEqual(rb.safe_filename_segment(evil), "unnamed")

    def test_spaces_and_symbols_become_dashes(self):
        self.assertEqual(rb.safe_filename_segment("has spaces"), "has-spaces")
        self.assertEqual(rb.safe_filename_segment("has#special!"), "has-special-")

    def test_preserves_legitimate_dots_underscores_dashes(self):
        # These characters are what the sanitiser explicitly allows.
        # If a future edit tightens the regex, this test forces the
        # editor to consider the impact on real model names.
        self.assertEqual(
            rb.safe_filename_segment("model_v1.2.3-base"), "model_v1.2.3-base"
        )

    def test_empty_string_returns_unnamed(self):
        # Reaches the `or "unnamed"` fallback: no regex substitutions
        # fire, .lstrip(".") returns "". The fallback exists so an
        # empty --model doesn't produce an empty output filename (which
        # would crash the JSON writer with a directory-vs-file error).
        self.assertEqual(rb.safe_filename_segment(""), "unnamed")

    def test_control_characters_neutralised(self):
        # A newline, tab, or NUL in --model arriving from a shell heredoc
        # or an automated feeder must not reach the output filename or a
        # log line — some filesystems, log pipelines, and terminal
        # sessions do surprising things with these bytes (log injection
        # via embedded CR/LF, ANSI-escape smuggling, filesystem quirks).
        # The property we assert: after sanitisation, every character is
        # printable ASCII in [A-Za-z0-9._-], nothing else.
        for evil in [
            "a\x00b",       # NUL byte
            "a\nb",         # newline
            "a\rb",         # CR
            "a\tb",         # tab
            "a\x1bb",       # ESC (ANSI-escape smuggling)
            "a\x7fb",       # DEL
            "\x00\x00\x00", # all-NUL
        ]:
            with self.subTest(evil=evil):
                out = rb.safe_filename_segment(evil)
                for c in out:
                    self.assertTrue(
                        c.isascii(),
                        f"non-ASCII char {c!r} (U+{ord(c):04X}) in sanitised output {out!r} from input {evil!r}",
                    )
                    self.assertGreaterEqual(
                        ord(c), 0x20,
                        f"control char U+{ord(c):04X} in sanitised output {out!r} from input {evil!r}",
                    )
                    self.assertIn(
                        c, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-",
                        f"disallowed char {c!r} in sanitised output {out!r} from input {evil!r}",
                    )

    def test_unicode_replaced_not_preserved(self):
        # Python 3's re.sub on the ASCII-only class [A-Za-z0-9._-]
        # replaces non-ASCII codepoints (they don't match the safe set).
        # Result: no codepoint above U+007F survives. Model names shared
        # across ecosystems sometimes carry accented characters or CJK
        # names — those should map to dashes, not travel through as-is.
        for unicode_input in ["model-é", "中文", "мoдель", "🚀-fast"]:
            with self.subTest(unicode_input=unicode_input):
                out = rb.safe_filename_segment(unicode_input)
                for c in out:
                    self.assertLessEqual(
                        ord(c), 0x7F,
                        f"non-ASCII codepoint U+{ord(c):04X} survived in {out!r}",
                    )


class FilenameContainmentTests(unittest.TestCase):
    # The end-to-end property: joining `Path(output_dir) /
    # safe_filename_segment(evil)` MUST stay inside output_dir.

    def test_evil_inputs_stay_under_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for evil in [
                "../../etc/passwd",
                "/etc/passwd",
                "../../../root",
                "..",
                ".",
                "foo/bar/baz",
                "\\..\\..\\windows\\path",
            ]:
                with self.subTest(evil=evil):
                    seg = rb.safe_filename_segment(evil)
                    joined = (root / seg).resolve()
                    # `joined` must be a direct child of root.
                    self.assertEqual(
                        joined.parent, root,
                        f"input={evil!r} sanitised={seg!r} joined={joined} escaped {root}",
                    )


class ResponseCapTests(unittest.TestCase):
    # The response-body cap prevents a rogue endpoint from making the
    # script allocate an unbounded body into memory. Two load-bearing
    # properties: (1) the cap exists and is a reasonable size, (2)
    # hitting the cap raises rather than silently truncating.

    def test_max_response_bytes_is_set_reasonably(self):
        # 1 MiB lower bound: chat completions with reasoning traces +
        # function-call metadata can approach hundreds of KiB. 100 MiB
        # upper bound: past that we're back to "effectively unbounded".
        self.assertGreaterEqual(rb.MAX_RESPONSE_BYTES, 1 * 1024 * 1024)
        self.assertLessEqual(rb.MAX_RESPONSE_BYTES, 100 * 1024 * 1024)

    def test_make_request_rejects_oversized_body(self):
        # A response body larger than the cap must produce success=False
        # on the RequestResult, not a silent truncation that parses as
        # malformed JSON (which would look like a real 500 from the
        # endpoint and hide the fact that the cap fired).
        oversized = b"x" * (rb.MAX_RESPONSE_BYTES + 1)

        class FakeResp:
            def read(self, n=None):
                if n is None or n > len(oversized):
                    return oversized
                return oversized[:n]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        original = rb.urlopen
        rb.urlopen = lambda *a, **kw: FakeResp()
        try:
            result = rb.make_request("http://fake", "test-model", "hello")
        finally:
            rb.urlopen = original

        self.assertFalse(
            result.success,
            f"oversized response must yield success=False, got {result}",
        )
        self.assertIn(
            "response body exceeded", result.error,
            f"error must name the cap; got: {result.error!r}",
        )

    def test_make_request_accepts_body_under_cap(self):
        # Positive companion: a legitimate small body succeeds. Guards
        # against a regression that mistakes normal-sized responses
        # for oversized ones.
        small_body = b'{"usage": {"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15}}'

        class FakeResp:
            def __init__(self):
                self._pos = 0

            def read(self, n=None):
                if n is None:
                    n = len(small_body)
                out = small_body[self._pos: self._pos + n]
                self._pos += len(out)
                return out

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        original = rb.urlopen
        rb.urlopen = lambda *a, **kw: FakeResp()
        try:
            result = rb.make_request("http://fake", "test-model", "hello")
        finally:
            rb.urlopen = original

        self.assertTrue(
            result.success,
            f"small body must succeed; got success={result.success} error={result.error!r}",
        )
        self.assertEqual(result.prompt_tokens, 5)
        self.assertEqual(result.completion_tokens, 10)
        # completion_tokens=10 with a non-zero elapsed interval must
        # yield a positive tpot_ms — the arithmetic at run_benchmark.py:
        # `(end - first_byte) * 1000 / completion_tokens`. A zero tpot_ms
        # in the positive path would mean either the division was
        # skipped or the timer measured negative time, both of which
        # need to be caught here rather than in the aggregated
        # percentile output where the value is folded into a p50.
        self.assertGreater(
            result.tpot_ms, 0,
            f"tpot_ms must be positive when completion_tokens>0 and the response was successful; got {result.tpot_ms}",
        )

    def test_malformed_json_produces_failure_not_silent_success(self):
        # The `except (URLError, TimeoutError, json.JSONDecodeError,
        # ValueError)` clause in make_request has a JSONDecodeError
        # branch that never fires against a real endpoint returning
        # good JSON. But it's the error path for the response-cap fix:
        # a truncated body from a rogue endpoint is exactly what
        # produces malformed JSON, and the cap + this branch have to
        # agree — a cap that silently passes junk through would be
        # worse than no cap. Pin that a body of garbage bytes flows
        # into success=False with the parser error surfaced in `error`.
        garbage = b"<html>Bad Gateway</html>this is not json"

        class FakeResp:
            def __init__(self):
                self._pos = 0

            def read(self, n=None):
                if n is None:
                    n = len(garbage)
                out = garbage[self._pos: self._pos + n]
                self._pos += len(out)
                return out

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        original = rb.urlopen
        rb.urlopen = lambda *a, **kw: FakeResp()
        try:
            result = rb.make_request("http://fake", "test-model", "hello")
        finally:
            rb.urlopen = original

        self.assertFalse(
            result.success,
            f"non-JSON body must yield success=False, got success=True",
        )
        # The error string must be informative — Python's JSONDecodeError
        # str() is of the shape "Expecting value: line 1 column 1 (char
        # 0)". Assert one of the diagnostic keywords so a future
        # refactor that catches and reformats the error can't silently
        # replace it with something opaque like "request failed".
        err_lower = result.error.lower()
        self.assertTrue(
            any(k in err_lower for k in ("json", "expecting", "decode")),
            f"malformed-JSON error must name the failure class; got: {result.error!r}",
        )


class AggregateResultsTtftFilterTests(unittest.TestCase):
    # Sibling of AggregateResultsTpotFilterTests below for the OTHER
    # filter in aggregate_results:
    #
    # run_benchmark.py:290 inside aggregate_results reads
    #   `ttfts = [r.ttft_ms for r in successful if r.ttft_ms > 0]`
    #
    # which silently drops any RequestResult whose ttft_ms is 0 (the
    # dataclass default). The zero case is NOT currently production-
    # reachable: in make_request at run_benchmark.py:143-175, the
    # ttft_ms assignment at :165 and `success = True` at :171 sit in
    # the same try block with no branch between them, and the except
    # handler at :175 sets success = False, so success=True implies
    # ttft_ms was assigned a positive value. The ttft filter is
    # DEFENSIVE-REACHABLE only — it catches a test fixture that
    # constructs RequestResult() directly (the _mk_result helper
    # below is exactly that), a future refactor that decouples the
    # timer from the success flag, or a float-precision edge where
    # first_byte == start.
    #
    # Classification correction per orchestrator [9c3280] 2026-11-24
    # review of commit c67cd90, whose body incorrectly asserted that
    # ttft shared tpot's production-reachable zero path. The real
    # split among the three comprehensions at run_benchmark.py:290-292
    # is {tpot} vs {ttft, e2e} — tpot's :168 `if completion_tokens
    # > 0` branch is the one production-reachable zero path; ttft
    # and e2e are both structurally covered on the success path,
    # with ttft keeping its belt filter and e2e lacking one. See
    # feedback_reachability_claim_is_a_measurement.
    #
    # Pinning a defensive filter is still correct work: an unpinned
    # belt gets deleted by a future refactor with no signal, which
    # is exactly what the M-pre run on fe7f83f demonstrated when
    # dropping this filter left the 17-test suite green. The debt
    # class is unchanged — declared-but-inert — but the reader
    # should know it is belt against the test-and-future surface,
    # not load-bearing against production today.

    def _mk_result(self, ttft_ms, completion_tokens=10):
        r = rb.RequestResult()
        r.success = True
        r.ttft_ms = ttft_ms
        r.completion_tokens = completion_tokens
        r.total_tokens = completion_tokens + 5
        r.total_ms = 100.0
        r.tpot_ms = 8.0  # non-zero so the tpot filter is not tripped
        return r

    def test_zero_ttft_filtered_from_p50(self):
        # Mixed zero + positive. If the filter is present (correct),
        # percentile([20, 40, 60], 50) = 40.0.
        # If the filter is removed (red-verify mutation), the input
        # becomes [0, 20, 40, 60]; percentile for 50 is
        # sorted[1] + 0.5 * (sorted[2] - sorted[1]) = 20 + 0.5*20 = 30.0.
        # The mutation is a single-line drop of the `if r.ttft_ms > 0`
        # clause — compiles trivially, exercises exactly the invariant
        # under test, and no other guard in this file trips on it
        # (the tpot filter's own tests set ttft_ms = 20.0 to keep the
        # ttft filter untripped — see _mk_result in TpotFilterTests).
        results = [
            self._mk_result(0.0),
            self._mk_result(20.0),
            self._mk_result(40.0),
            self._mk_result(60.0),
        ]
        bench = rb.aggregate_results(results, "latency", concurrency=1)
        self.assertEqual(
            bench.ttft_p50_ms, 40.0,
            f"filter must exclude zero ttft_ms from the p50 computation; "
            f"got {bench.ttft_p50_ms} on inputs [0, 20, 40, 60] "
            f"(a filter-removed mutation would produce 30.0)",
        )

    def test_all_zero_ttft_yields_zero_p50_without_computation(self):
        # Belt companion: if EVERY successful result has ttft_ms=0
        # (e.g. a run against a mock endpoint that never populates the
        # first-byte timer), the filter produces an empty ttfts list,
        # the `if ttfts:` guard at run_benchmark.py:305 skips the
        # assignment, and ttft_p50_ms stays at the dataclass default
        # 0. Pin that this does NOT raise or produce a nonsense value
        # from percentile([], 50) (which returns 0 via the early-return
        # at run_benchmark.py:184).
        results = [self._mk_result(0.0) for _ in range(4)]
        bench = rb.aggregate_results(results, "latency", concurrency=1)
        self.assertEqual(
            bench.ttft_p50_ms, 0.0,
            f"all-zero ttft must yield ttft_p50_ms=0 (default); "
            f"got {bench.ttft_p50_ms}",
        )
        # error_count is counted from success=False only; zero-ttft
        # successful requests are NOT errors by this metric.
        self.assertEqual(bench.error_count, 0)
        self.assertEqual(bench.error_rate, 0)


class AggregateResultsTpotFilterTests(unittest.TestCase):
    # The claim this pins:
    #
    # run_benchmark.py:292 inside aggregate_results reads
    #   `tpots = [r.tpot_ms for r in successful if r.tpot_ms > 0]`
    #
    # which silently drops any RequestResult whose tpot_ms is 0
    # (the dataclass default — fired when completion_tokens==0 at
    # make_request:168-169 skips the division). The filter is the
    # reason the comment on test_make_request_accepts_body_under_cap
    # above ("value is folded into a p50") does NOT come true in the
    # aggregate: without the filter, zero-tpot results WOULD land
    # inside the percentile sort. Nothing in the suite before this
    # pinned that filter, so a refactor removing the `if r.tpot_ms
    # > 0` clause would silently change every reported tpot_p50_ms
    # on runs that include zero-completion-token responses (safety
    # refusals, empty answers with HTTP 200 + valid JSON) and no
    # test would catch it. Debt class: declared-but-inert — the
    # filter is declared in code and load-bearing for the shipped
    # claim, but inert as far as the test harness could tell.

    def _mk_result(self, tpot_ms, completion_tokens=10):
        r = rb.RequestResult()
        r.success = True
        r.tpot_ms = tpot_ms
        r.completion_tokens = completion_tokens
        r.total_tokens = completion_tokens + 5
        r.total_ms = 100.0
        r.ttft_ms = 20.0
        return r

    def test_zero_tpot_filtered_from_p50(self):
        # Mixed zero + positive. If the filter is present (correct),
        # percentile([10, 20, 30], 50) = 20.0.
        # If the filter is removed (red-verify mutation), the input
        # becomes [0, 10, 20, 30]; percentile for 50 is
        # sorted[1] + 0.5 * (sorted[2] - sorted[1]) = 10 + 5 = 15.0.
        # The mutation is a single-line drop of the `if r.tpot_ms > 0`
        # clause — compiles trivially, exercises exactly the invariant
        # under test, and no other guard in this file trips on it.
        results = [
            self._mk_result(0.0, completion_tokens=0),
            self._mk_result(10.0),
            self._mk_result(20.0),
            self._mk_result(30.0),
        ]
        bench = rb.aggregate_results(results, "latency", concurrency=1)
        self.assertEqual(
            bench.tpot_p50_ms, 20.0,
            f"filter must exclude zero tpot_ms from the p50 computation; "
            f"got {bench.tpot_p50_ms} on inputs [0, 10, 20, 30] "
            f"(a filter-removed mutation would produce 15.0)",
        )

    def test_all_zero_tpot_yields_zero_p50_without_computation(self):
        # Belt companion to the filter guard: if EVERY successful
        # result has tpot_ms=0 (e.g. a run against an endpoint that
        # returns empty completions), the filter produces an empty
        # tpots list, the `if tpots:` guard at
        # run_benchmark.py:315 skips the assignment, and
        # tpot_p50_ms stays at the dataclass default 0. Pin that
        # this does NOT raise a divide-by-zero or produce a
        # nonsense value from percentile([], 50).
        results = [self._mk_result(0.0, completion_tokens=0) for _ in range(4)]
        bench = rb.aggregate_results(results, "latency", concurrency=1)
        self.assertEqual(
            bench.tpot_p50_ms, 0.0,
            f"all-zero tpot must yield tpot_p50_ms=0 (default); "
            f"got {bench.tpot_p50_ms}",
        )
        # error_count is counted from success=False only; zero-tpot
        # successful requests are NOT errors by this metric. Pinning
        # that so a future change that reclassifies zero-tpot as an
        # error surfaces here rather than silently changing
        # error_rate across every historic dashboard.
        self.assertEqual(bench.error_count, 0)
        self.assertEqual(bench.error_rate, 0)


class ThroughputDenominatorTests(unittest.TestCase):
    # aggregate_results derived its throughput denominator from
    # `sum(r.total_ms for r in successful) / 1000` — the sum of
    # per-request LATENCIES, not elapsed time. For the sequential
    # latency workload those are approximately equal. For the two
    # CONCURRENT workloads the sum is the elapsed time multiplied by
    # however many requests were in flight, so every throughput and
    # cost figure was off by exactly the concurrency factor.
    #
    # The number the metric needed was already being measured.
    # run_throughput_test and run_sustained_test each computed
    # `duration = time.perf_counter() - start` and assigned it to
    # bench.duration_seconds ONE LINE AFTER aggregate_results had
    # already divided by the wrong thing. Right value, right object,
    # one line too late.
    #
    # These cases are not a defensive belt. The understatement was
    # live in every concurrent run this repo has ever recorded, and
    # throughput is the metric the README's whole comparison argument
    # rests on.

    def _mk(self, n, total_ms=1000.0, completion_tokens=100):
        out = []
        for _ in range(n):
            r = rb.RequestResult()
            r.success = True
            r.total_ms = total_ms
            r.ttft_ms = 50.0
            r.tpot_ms = 10.0
            r.completion_tokens = completion_tokens
            r.total_tokens = completion_tokens + 10
            out.append(r)
        return out

    def test_concurrent_throughput_uses_wall_clock_not_sum_of_latencies(self):
        # 500 requests, each 1000 ms, 100 completion tokens, concurrency
        # 50. Sum of latencies is 500 s; true elapsed is 10 s. The
        # correct answer is 500*100/10 = 5000 tok/s. The pre-fix answer
        # was 100 tok/s.
        results = self._mk(500)
        bench = rb.aggregate_results(results, "throughput", 50,
                                     wall_clock_sec=10.0)
        self.assertEqual(
            bench.tokens_per_second, 5000.0,
            "throughput must divide completion tokens by ELAPSED time; "
            f"got {bench.tokens_per_second}, which is what the sum of "
            "per-request latencies yields",
        )
        self.assertEqual(bench.requests_per_second, 50.0)

    def test_reported_duration_is_the_denominator_that_was_used(self):
        # The old code reported duration_seconds and divided by
        # something else. Pinning them equal is what stops the two from
        # drifting apart again, which is the condition under which this
        # bug was invisible: the right number was printed beside the
        # wrong one.
        results = self._mk(100)
        bench = rb.aggregate_results(results, "throughput", 10,
                                     wall_clock_sec=4.0)
        self.assertEqual(bench.duration_seconds, 4.0)
        self.assertEqual(
            bench.tokens_per_second,
            round(100 * 100 / bench.duration_seconds, 1),
            "tokens_per_second must be recomputable from the duration "
            "the same result reports",
        )

    def test_cost_metrics_follow_the_corrected_throughput(self):
        # cost_per_1k_tokens is derived from tokens_per_second, so the
        # pre-fix understatement OVERSTATED cost by the same factor —
        # the direction that makes a configuration look worse than it
        # is, which is the direction this repo's comparisons act on.
        results = self._mk(500)
        bench = rb.aggregate_results(results, "throughput", 50,
                                     wall_clock_sec=10.0)
        rb.add_cost_metrics(bench, 0.80)
        self.assertEqual(bench.cost_per_1k_tokens,
                         round((0.80 / (5000.0 * 3600)) * 1000, 6))
        self.assertEqual(bench.tokens_per_dollar,
                         round(5000.0 * 3600 / 0.80))

    def test_missing_clock_at_concurrency_above_one_warns(self):
        # The fallback still produces a number, because a caller with no
        # clock is better served by a flagged figure than by a crash.
        # It must SAY the figure is wrong and by roughly how much — a
        # silent fallback is the state this bug lived in.
        results = self._mk(50)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rb.aggregate_results(results, "throughput", 50)
        out = buf.getvalue()
        self.assertIn("WARNING", out)
        self.assertIn("50x", out, "the warning must name the factor")

    def test_missing_clock_at_concurrency_one_does_not_warn(self):
        # Deliberately-green sibling of the case above. At concurrency 1
        # the sum of latencies IS the sequential approximation, so a
        # warning there would be noise the next reader silences.
        results = self._mk(50)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rb.aggregate_results(results, "latency", 1)
        self.assertNotIn("WARNING", buf.getvalue())

    def test_run_that_failed_entirely_still_reports_its_duration(self):
        # The early return for "no successful requests" built a bare
        # BenchmarkResult, so a total outage reported 0 s elapsed, 0
        # requests and concurrency 0 — indistinguishable from a run that
        # never started. The error_rate of 1.0 was the only signal, and
        # it is the same 1.0 either way.
        failed = []
        for _ in range(10):
            r = rb.RequestResult()
            r.success = False
            r.total_ms = 5000.0
            failed.append(r)
        bench = rb.aggregate_results(failed, "throughput", 50,
                                     wall_clock_sec=7.5)
        self.assertEqual(bench.duration_seconds, 7.5)
        self.assertEqual(bench.num_requests, 10)
        self.assertEqual(bench.concurrency, 50)
        self.assertEqual(bench.error_rate, 1.0)


class AggregateCallSiteTests(unittest.TestCase):
    # Structural net. The three behavioural cases above pin the
    # function; this pins the CALLERS, because the defect was not in
    # aggregate_results' arithmetic — the arithmetic was fine for the
    # input it was given. It was that two of the three callers had the
    # elapsed time and did not pass it. A fourth workload driver added
    # later would reintroduce the bug with every behavioural test still
    # green.
    #
    # Keyed on the call token rather than on a vocabulary of workload
    # names, so renaming a workload does not quietly shrink what this
    # measures.

    def test_every_aggregate_results_call_passes_a_wall_clock(self):
        source = Path(_HERE, "run_benchmark.py").read_text(encoding="utf-8")
        # Calls can wrap, so join continuation lines before matching.
        flat = re.sub(r"\s*\n\s*", " ", source)
        calls = re.findall(r"aggregate_results\((?!results: list)[^)]*\)", flat)
        self.assertGreater(
            len(calls), 0,
            "found no aggregate_results call sites — this guard would "
            "pass by measuring nothing",
        )
        self.assertEqual(
            len(calls), 3,
            f"expected the three workload drivers to call "
            f"aggregate_results; found {len(calls)}: {calls}. A new "
            f"driver must pass wall_clock_sec and be counted here.",
        )
        for call in calls:
            self.assertIn(
                "wall_clock_sec", call,
                f"call site without an elapsed-time argument: {call}. "
                f"Without it the throughput metrics are understated by "
                f"the concurrency factor.",
            )

    def test_no_caller_assigns_duration_seconds_after_aggregation(self):
        # Both concurrent drivers used to set bench.duration_seconds
        # after the fact, which is how the reported duration and the
        # denominator came apart. aggregate_results owns the field now.
        source = Path(_HERE, "run_benchmark.py").read_text(encoding="utf-8")
        offenders = [
            line.strip()
            for line in source.splitlines()
            if re.search(r"\.duration_seconds\s*=", line)
            and "duration_seconds=" not in line.replace(".duration_seconds=", "")
        ]
        self.assertEqual(
            offenders, [],
            f"duration_seconds is assigned outside aggregate_results: "
            f"{offenders}. The reported elapsed time and the figure the "
            f"throughput was divided by must be the same value.",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
