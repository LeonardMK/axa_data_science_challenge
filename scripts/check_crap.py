"""Run pytest and enforce a per-function CRAP threshold for Citi Bike code."""

import ast
from fractions import Fraction
from pathlib import Path
from tokenize import open as open_python_source

import pytest
from coverage import Coverage
from radon.complexity import cc_visit_ast

CRAP_LIMIT = 6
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


def main():
    if not any(Path("citibike").rglob("*.py")):
        if not Path("tests").is_dir():
            print("pytest and CRAP checks will run when application code or tests are added.")
            return 0
        return pytest.main(["-q"])

    coverage = Coverage(source=["citibike"], data_file=None)
    with coverage.collect():
        result = pytest.main(["-q"])
    if result:
        return result
    return check_scores(coverage)


if __name__ == "__main__":
    raise SystemExit(main())
