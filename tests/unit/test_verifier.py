"""Unit tests for Independent Verification Engine and test output parser."""

from terminal_agent.verifier.runners import ParsedSummary, TestOutputParser
from terminal_agent.session.models import VerificationStatus


def test_pytest_output_parser():
    sample_output = """
    ============================= test session starts =============================
    collecting ... collected 5 items
    tests/test_auth.py ....F                                                 [100%]
    =================================== FAILURES ===================================
    _____________________________ test_token_expiration ___________________________
    E   AssertionError: Token expired but passed validation
    =========================== 4 passed, 1 failed in 0.15s ===========================
    """
    parsed = TestOutputParser.parse(sample_output, exit_code=1)
    assert parsed.passed == 4
    assert parsed.failed == 1
    assert parsed.total == 5


def test_pytest_all_passed_parser():
    sample_output = "=========================== 5 passed in 0.05s ==========================="
    parsed = TestOutputParser.parse(sample_output, exit_code=0)
    assert parsed.passed == 5
    assert parsed.failed == 0
    assert parsed.total == 5


def test_jest_counts_tests_instead_of_suites():
    output = "Test Suites: 1 failed, 1 passed, 2 total\nTests: 2 failed, 1 skipped, 5 passed, 8 total"
    assert TestOutputParser.parse(output, 1) == ParsedSummary(5, 2, 0, 1, 8)
    assert TestOutputParser.parse("Tests: 7 passed, 7 total", 0) == ParsedSummary(7, 0, 0, 0, 7)


def test_vitest_counts_tests_and_unhandled_errors():
    output = " Test Files  1 failed (1)\r\n      Tests  \x1b[31m2 failed\x1b[0m | 3 passed (5)\r\n     Errors  1 error"
    assert TestOutputParser.parse(output, 1) == ParsedSummary(3, 2, 1, 0, 5)


def test_go_verbose_avoids_counting_subtests_and_packages_twice():
    output = (
        "--- PASS: TestOne (0.00s)\n    --- PASS: TestOne/sub (0.00s)\n"
        "--- PASS: TestTwo (0.00s)\n--- SKIP: TestSlow (0.00s)\n"
        "--- FAIL: TestThree (0.01s)\nFAIL\nFAIL\texample/app\t0.02s"
    )
    assert TestOutputParser.parse(output, 1) == ParsedSummary(2, 1, 0, 1, 4)


def test_go_package_summaries_and_unknown_output():
    output = "ok  example/a  (cached)\nok  example/b  0.020s\nFAIL  example/c  0.01s"
    assert TestOutputParser.parse(output, 1) == ParsedSummary(2, 1, 0, 0, 3)
    assert TestOutputParser.parse("FAIL unexpected input", 1) == ParsedSummary(0, 1, 0, 0, 1)


def test_javascript_ignores_unrelated_tests_line():
    assert TestOutputParser.parse("Tests: loaded fixtures (123)\nAll done", 0) == ParsedSummary(1, 0, 0, 0, 1)
    assert TestOutputParser.parse("Tests: loaded fixtures\nTests: 2 failed, 3 passed, 5 total", 1) == ParsedSummary(
        3, 2, 0, 0, 5
    )


def test_javascript_without_trailing_total():
    assert TestOutputParser.parse("Tests  3 passed | 1 failed", 1) == ParsedSummary(3, 1, 0, 0, 4)
    assert TestOutputParser.parse("Tests  2 passed | 1 error", 1) == ParsedSummary(2, 0, 1, 0, 3)


def test_go_package_summaries_with_coverage():
    output = "ok  \texample/a\t0.123s\tcoverage: 80.0% of statements\r\nFAIL\texample/b\t0.050s\r\n"
    assert TestOutputParser.parse(output, 1) == ParsedSummary(1, 1, 0, 0, 2)
