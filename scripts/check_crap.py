"""Collect pytest coverage and check Citi Bike CRAP scores in separate steps."""

import argparse
import ast
from fractions import Fraction
from pathlib import Path
from tokenize import open as open_python_source

import pytest
from coverage import Coverage
from radon.complexity import cc_visit_ast

CRAP_LIMIT = 6
COVERAGE_DATA = Path(".pytest_cache/crap.coverage")
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def function_lines(function):
    lines = set(range(function.body[0].lineno, function.end_lineno + 1))
    for child in ast.walk(function):
        if child is not function and isinstance(child, FUNCTION_NODES):
            start = max(child.body[0].lineno, child.lineno + 1)
            lines.difference_update(range(start, child.end_lineno + 1))
    return lines


def check_scores(coverage):
    passed = True
    print(f"\nCRAP scores (each must be <= {CRAP_LIMIT}):")
    for path in sorted(Path("citibike").rglob("*.py")):
        with open_python_source(path) as source:
            tree = ast.parse(source.read(), filename=str(path))
        _, statements, _, missing, _ = coverage.analysis2(str(path))
        missing = set(missing)
        for node in ast.walk(tree):
            if not isinstance(node, FUNCTION_NODES):
                continue
            complexity = cc_visit_ast(node)[0].complexity
            measured = function_lines(node).intersection(statements)
            uncovered = Fraction(len(measured & missing), len(measured)) if measured else 0
            score = complexity**2 * uncovered**3 + complexity
            status = "FAIL" if score > CRAP_LIMIT else "OK"
            print(
                f"{status:4} {path}:{node.lineno} {node.name}: "
                f"CRAP={float(score):.2f}, CC={complexity}, "
                f"line coverage={1 - uncovered:.1%}"
            )
            passed &= score <= CRAP_LIMIT
    return 0 if passed else 1


def run_tests(has_application):
    COVERAGE_DATA.unlink(missing_ok=True)
    if not has_application:
        if not Path("tests").is_dir():
            print("pytest skipped: no application code or tests are present.")
            return 0
        return pytest.main(["-q"])

    coverage = Coverage(source=["citibike"], data_file=str(COVERAGE_DATA.resolve()))
    with coverage.collect():
        result = pytest.main(["-q"])
    if result == pytest.ExitCode.OK:
        COVERAGE_DATA.parent.mkdir(parents=True, exist_ok=True)
        coverage.save()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("test", "score"))
    step = parser.parse_args().step
    has_application = any(Path("citibike").rglob("*.py"))
    if step == "test":
        return run_tests(has_application)
    if not has_application:
        print("CRAP skipped: no Citi Bike application code is present.")
        return 0
    if not COVERAGE_DATA.is_file():
        parser.exit(1, "Missing coverage data. Run the pytest step first.\n")

    coverage = Coverage(data_file=str(COVERAGE_DATA.resolve()))
    coverage.load()
    return check_scores(coverage)


if __name__ == "__main__":
    raise SystemExit(main())
