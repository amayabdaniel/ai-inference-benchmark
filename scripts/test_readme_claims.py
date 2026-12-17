"""Guards against the README claiming something the repository does not do.

Stdlib-only, like everything else here.

This file exists because the README overstated this repo for months and the
overstatement was believed by an outside reader: a research report described the
project as having a ShareGPT prompt corpus and thermal-throttling guards, because
the README said so. The code had 11 hardcoded prompts and reads no temperature at
all. Nothing in the build could notice -- a README is not compiled.

These are contradiction detectors, not prose checks. Each one pins a claim that is
mechanically checkable against the code or the repository layout, and each one
corresponds to a drift that actually happened. Claims that cannot be checked this
way (the designed-but-unimplemented matrix, the workload descriptions) are marked
in the README itself rather than asserted here, because a brittle guard on prose
fails for the wrong reasons and gets deleted.
"""

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
README = REPO / "README.md"
GITIGNORE = REPO / ".gitignore"

sys.path.insert(0, str(REPO / "scripts"))
import run_benchmark as rb  # noqa: E402


class ReadmeResultsClaim(unittest.TestCase):
    """`results/` is gitignored, so nothing in it ships. The README has to say so."""

    def test_gitignored_results_dir_is_disclosed(self):
        ignored = [
            line.strip()
            for line in GITIGNORE.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
        self.assertIn(
            "results/",
            ignored,
            "results/ is no longer gitignored -- if run artifacts are now tracked, "
            "this guard and the README's Results section both need rewriting",
        )

        readme = README.read_text()
        results_section = readme.split("## Results", 1)
        self.assertEqual(
            len(results_section), 2, "README has no '## Results' section any more"
        )
        body = results_section[1]

        self.assertIn(
            "No benchmark result has been published",
            body,
            "results/ is gitignored but the Results section does not disclose that "
            "nothing has been published. An HTML comment does not count: GitHub "
            "does not render it, which is exactly how the previous wording claimed "
            "open data that was not in the repo.",
        )

    def test_analysis_dir_is_not_claimed_as_populated(self):
        """`analysis/` holds no tracked file; the README must not promise charts."""
        analysis = REPO / "analysis"
        tracked = [
            p
            for p in (analysis.rglob("*") if analysis.exists() else [])
            if p.is_file() and p.name != ".gitkeep"
        ]
        if tracked:
            self.skipTest("analysis/ now has content; this guard no longer applies")

        readme = README.read_text()
        self.assertNotIn(
            "Analysis with charts is in",
            readme,
            "README promises charts in analysis/, which holds no files",
        )


class ReadmePromptCorpusClaim(unittest.TestCase):
    """The claim that fooled an outside reader. Pin both halves of it."""

    def _pools(self):
        return {
            name: getattr(rb, name)
            for name in dir(rb)
            if name.startswith("PROMPTS_")
        }

    def test_pools_exist(self):
        pools = self._pools()
        self.assertTrue(
            pools, "no PROMPTS_* pools found -- the corpus moved and this guard is blind"
        )

    def test_readme_unique_prompt_count_matches_the_code(self):
        pools = self._pools()
        unique = len({p for pool in pools.values() for p in pool})

        readme = README.read_text()
        m = re.search(r"\*\*(\d+)\s+are unique\*\*", readme)
        self.assertIsNotNone(
            m,
            "README no longer states a unique prompt count in the form "
            "'**N are unique**' -- restore the claim or delete this guard, but do "
            "not leave the count unstated",
        )
        claimed = int(m.group(1))
        self.assertEqual(
            claimed,
            unique,
            f"README claims {claimed} unique prompts, the pools hold {unique}",
        )

    def test_readme_total_prompt_count_matches_the_code(self):
        pools = self._pools()
        total = sum(len(pool) for pool in pools.values())

        readme = README.read_text()
        m = re.search(r"(\d+)\s+entries across three hardcoded pools", readme)
        self.assertIsNotNone(m, "README no longer states the total entry count")
        self.assertEqual(
            int(m.group(1)),
            total,
            f"README claims {m.group(1)} entries, the pools hold {total}",
        )

    def test_no_sharegpt_claim_without_a_sharegpt_corpus(self):
        """ShareGPT may be named as planned work, never as what the script uses."""
        source = (REPO / "scripts" / "run_benchmark.py").read_text().lower()
        if "sharegpt" in source:
            self.skipTest("run_benchmark.py now references ShareGPT; re-check by hand")

        readme = README.read_text()
        for m in re.finditer(r"[^\n]*ShareGPT[^\n]*", readme):
            line = m.group(0)
            self.assertTrue(
                "not implemented" in line.lower()
                or "designed" in line.lower()
                or "-style" in line,
                "README mentions ShareGPT outside a designed/not-implemented "
                f"context while the script has no ShareGPT corpus: {line!r}",
            )


class ReadmeTestCountClaim(unittest.TestCase):
    """A stale count is how both the README and STATUS.md said 11 for a 19-case suite.

    Both. That sentence was already in this docstring and the guard below
    only ever read the README, so STATUS.md kept its own copy of the
    number with nothing watching it. Found 2026-12-17 when a suite going
    from 19 cases to 27 turned the README claim red and left STATUS.md:12
    saying 19 -- the drift the guard was written for, recurring in the
    file the guard's own docstring names.

    Both documents are checked now, and both of the two test files'
    counts, in both documents. The closure at the end is the part that
    matters more than any individual row: every `<n> cases` phrase in
    either document must have been matched and verified by the pattern
    below. A claim worded differently enough to escape the regex is a
    claim this guard silently stops making.
    """

    DOCS = ("README.md", "STATUS.md")
    # <test_x.py> ... <n> cases, on one line. Paren-agnostic on purpose:
    # the README writes "`test_x.py` (27 cases," and STATUS.md writes
    # "(`scripts/test_x.py`, 19 cases," -- the parenthesis is on the
    # other side of the filename. The first version of this pattern
    # anchored on "(" after the name, matched the README and skipped
    # every claim in STATUS.md, which is the same blind spot one layer
    # up from the one being fixed. The completeness row below is what
    # reported it.
    CLAIM_RE = re.compile(r"(test_[a-z_]+)\.py`?[^\n]{0,30}?(\d+) cases")
    ANY_COUNT_RE = re.compile(r"\b(\d+) cases\b")

    def _actual_case_count(self, module):
        src = (REPO / "scripts" / f"{module}.py").read_text()
        return len(re.findall(r"^\s{4}def test", src, re.M))

    def test_every_stated_case_count_matches_its_suite(self):
        checked = 0
        for doc in self.DOCS:
            text = (REPO / doc).read_text()
            for module, claimed in self.CLAIM_RE.findall(text):
                actual = self._actual_case_count(module)
                self.assertGreater(
                    actual, 0,
                    f"{doc} states a count for {module}.py but no test "
                    f"methods were found in it -- the counter is wrong, "
                    f"not the document",
                )
                self.assertEqual(
                    int(claimed), actual,
                    f"{doc} says {claimed} cases for {module}.py, "
                    f"the suite has {actual}",
                )
                checked += 1
        # Floor: the README's claim about test_run_benchmark is the one
        # that already existed, so zero checks means the pattern broke
        # rather than that the documents went quiet.
        self.assertGreater(
            checked, 0,
            "verified no case counts at all -- CLAIM_RE no longer matches "
            "the way these documents state them",
        )

    def test_no_stated_case_count_escapes_the_pattern(self):
        # Completeness, not membership. The row above verifies what it
        # can parse; this one refuses to let an unparsed claim sit in a
        # document looking verified. Same shape as the awk-vs-yq
        # cross-check in aigov's wiring guard.
        for doc in self.DOCS:
            text = (REPO / doc).read_text()
            all_counts = set(self.ANY_COUNT_RE.findall(text))
            matched = {claimed for _, claimed in self.CLAIM_RE.findall(text)}
            unmatched = all_counts - matched
            self.assertEqual(
                unmatched, set(),
                f"{doc} states case count(s) {sorted(unmatched)} in a form "
                f"CLAIM_RE does not parse, so nothing verifies them. Reword "
                f"the claim as `test_<name>.py` (<n> cases ...) or widen the "
                f"pattern -- do not leave the number unchecked.",
            )


class NoDeviceTelemetryClaim(unittest.TestCase):
    """GPU-side metrics are unimplemented because there is no telemetry source."""

    def test_script_reads_no_gpu_telemetry(self):
        source = (REPO / "scripts" / "run_benchmark.py").read_text()
        for probe in ("nvidia-smi", "pynvml", "nvml", "dcgm"):
            self.assertNotIn(
                probe,
                source.lower(),
                f"{probe} appeared in run_benchmark.py -- device telemetry now "
                "exists, so the 'not implemented' rows in the README's metrics "
                "table are stale and this guard should be replaced by a real "
                "assertion on the emitted fields",
            )

    def test_emitted_fields_do_not_include_device_metrics(self):
        import dataclasses

        fields = {f.name for f in dataclasses.fields(rb.BenchmarkResult)}
        for name in ("gpu_util_pct", "gpu_mem_gb", "gpu_power_w", "energy_per_token_j"):
            self.assertNotIn(
                name,
                fields,
                f"BenchmarkResult now emits {name}; update the README metrics table",
            )


if __name__ == "__main__":
    unittest.main()
