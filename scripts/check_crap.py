"""Check function CRAP scores against pytest coverage."""

import ast
from fractions import Fraction
from pathlib import Path
from tokenize import open as open_python_source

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


def check_function(path, function, statements, missing):
    complexity = cc_visit_ast(function)[0].complexity
    measured = function_lines(function).intersection(statements)
    uncovered = Fraction(len(measured & missing), len(measured)) if measured else 0
    score = complexity**2 * uncovered**3 + complexity
    status = "FAIL" if score > CRAP_LIMIT else "OK"
    print(
        f"{status:4} {path}:{function.lineno} {function.name}: "
        f"CRAP={float(score):.2f}, CC={complexity}, "
        f"line coverage={1 - uncovered:.1%}"
    )
    return score <= CRAP_LIMIT


def check_file(path, coverage):
    with open_python_source(path) as source:
        tree = ast.parse(source.read(), filename=str(path))
    _, statements, _, missing, _ = coverage.analysis2(str(path))
    results = [
        check_function(path, node, set(statements), set(missing))
        for node in ast.walk(tree)
        if isinstance(node, FUNCTION_NODES)
    ]
    return all(results)


def check_scores(coverage, paths):
    print(f"\nCRAP scores (each must be <= {CRAP_LIMIT}):")
    return all([check_file(path, coverage) for path in sorted(paths)])


def source_files(source: Path):
    if source.is_dir():
        yield from source.rglob("*.py")
    else:
        yield source.with_suffix(".py")


def main():
    coverage = Coverage()
    coverage.load()
    sources = coverage.get_option("run:source")
    paths = (path for source in sources for path in source_files(Path(source)))
    return 0 if check_scores(coverage, paths) else 1


if __name__ == "__main__":
    raise SystemExit(main())
