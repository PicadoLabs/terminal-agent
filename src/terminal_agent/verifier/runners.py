"""Test output parsers for extracting structured test results."""

import re
from dataclasses import dataclass
from collections import Counter


@dataclass
class ParsedSummary:
    passed: int
    failed: int
    errors: int
    skipped: int
    total: int


class TestOutputParser:
    """Parses standard test runners output (pytest, unittest, etc.)."""

    @classmethod
    def parse(cls, output: str, exit_code: int) -> ParsedSummary:
        """Extract passed/failed/error counts from output."""
        passed = 0
        failed = 0
        errors = 0
        skipped = 0

        # Strip ANSI color codes if present
        clean_output = re.sub(r"\x1b\[[0-9;]*m", "", output)

        # Check pytest summary line: e.g. "== 5 passed, 1 failed in 0.12s ==" or "== 5 passed in 0.12s (0:00:00) =="
        pytest_match = re.search(r"=+\s*(.*?)\s+in\s+[\d\.]+s(?:\s*\([^)]*\))?\s*=+", clean_output)
        if not pytest_match:
            # Also try without surrounding equal signs (e.g. quiet mode or multiline summary)
            pytest_match = re.search(r"((?:\d+\s+passed|\d+\s+failed|\d+\s+error|\d+\s+skipped)[^\n]*)\s+in\s+[\d\.]+s", clean_output)

        if pytest_match:
            summary_str = pytest_match.group(1)
            p_match = re.search(r"(\d+)\s+passed", summary_str)
            if p_match:
                passed = int(p_match.group(1))

            f_match = re.search(r"(\d+)\s+failed", summary_str)
            if f_match:
                failed = int(f_match.group(1))

            e_match = re.search(r"(\d+)\s+error", summary_str)
            if e_match:
                errors = int(e_match.group(1))

            s_match = re.search(r"(\d+)\s+skipped", summary_str)
            if s_match:
                skipped = int(s_match.group(1))

            total = passed + failed + errors + skipped
            return ParsedSummary(passed=passed, failed=failed, errors=errors, skipped=skipped, total=total)

        # Check unittest style: "Ran 5 tests in 0.001s\n\nOK"
        unittest_ran = re.search(r"Ran\s+(\d+)\s+tests?", output)
        if unittest_ran:
            total_ran = int(unittest_ran.group(1))
            if "OK" in output and exit_code == 0:
                return ParsedSummary(passed=total_ran, failed=0, errors=0, skipped=0, total=total_ran)
            
            f_match = re.search(r"failures=(\d+)", output)
            if f_match:
                failed = int(f_match.group(1))
            e_match = re.search(r"errors=(\d+)", output)
            if e_match:
                errors = int(e_match.group(1))
            
            passed = max(0, total_ran - failed - errors)
            return ParsedSummary(passed=passed, failed=failed, errors=errors, skipped=0, total=total_ran)

        for parser in (cls._javascript, cls._go):
            summary = parser(clean_output)
            if summary is not None:
                return summary

        # Fallback heuristics based on exit code
        if exit_code == 0:
            return ParsedSummary(passed=1, failed=0, errors=0, skipped=0, total=1)
        else:
            return ParsedSummary(passed=0, failed=1, errors=0, skipped=0, total=1)

    @staticmethod
    def _javascript(output: str) -> ParsedSummary | None:
        # Jest ends the Tests row with "N total", Vitest with "(N)" (optional).
        for summary in re.finditer(
            r"^[ \t]*Tests(?::[ \t]*|[ \t]+)([^\r\n]*?)(?:(\d+) total|\((\d+)\))?[ \t]*\r?$",
            output, re.MULTILINE,
        ):
            counts = {label: int(n) for n, label in re.findall(
                r"(\d+)\s+(passed|failed|skipped|pending|todo|errors?)\b", summary[1]
            )}
            if not counts:
                continue
            errors = re.search(r"^[ \t]*Errors[ \t]+(\d+) errors?\b", output, re.MULTILINE)
            passed = counts.get("passed", 0)
            failed = counts.get("failed", 0)
            inline_errors = counts.get("errors", counts.get("error", 0))
            skipped = sum(counts.get(label, 0) for label in ("skipped", "pending", "todo"))
            explicit_total = summary[2] or summary[3]
            total = int(explicit_total) if explicit_total else passed + failed + skipped + inline_errors
            return ParsedSummary(
                passed=passed,
                failed=failed,
                errors=int(errors[1]) if errors else inline_errors,
                skipped=skipped,
                total=total,
            )
        return None

    @staticmethod
    def _go(output: str) -> ParsedSummary | None:
        # Only count top-level tests. Nested subtests and package summaries repeat results.
        counts = Counter(re.findall(r"^--- (PASS|FAIL|SKIP): \S+", output, re.MULTILINE))
        if not counts:
            packages = re.findall(
                r"^(ok|FAIL)[ \t]+\S+[ \t]+(?:\d+(?:\.\d+)?s|\(cached\))(?:[ \t]+coverage:[^\r\n]*)?[ \t]*\r?$",
                output, re.MULTILINE,
            )
            if not packages:
                return None
            counts = Counter("PASS" if status == "ok" else "FAIL" for status in packages)
        return ParsedSummary(counts["PASS"], counts["FAIL"], 0, counts["SKIP"], sum(counts.values()))
