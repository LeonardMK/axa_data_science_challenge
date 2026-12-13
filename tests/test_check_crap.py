import ast

from coverage import Coverage

from scripts.check_crap import check_scores, function_lines


def test_check_scores_reports_all_functions_and_enforces_limit(tmp_path, capsys):
    path = tmp_path / "sample.py"
    path.write_text(
        "def at_limit(value):\n"
        "    if value:\n"
        "        return True\n"
        "    return False\n"
        "\n"
        "def over_limit(value):\n"
        "    if value > 0:\n"
        "        return 1\n"
        "    if value < 0:\n"
        "        return -1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    coverage = Coverage(data_file=None, source=[str(tmp_path)])
    with coverage.collect():
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), {})

    assert not check_scores(coverage, [path])
    output = capsys.readouterr().out
    assert "OK" in output and "at_limit: CRAP=6.00" in output
    assert "FAIL" in output and "over_limit: CRAP=12.00" in output


def test_check_scores_passes_a_covered_function(tmp_path):
    path = tmp_path / "covered.py"
    path.write_text("def answer():\n    return 42\n\nanswer()\n", encoding="utf-8")
    coverage = Coverage(data_file=None, source=[str(tmp_path)])
    with coverage.collect():
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), {})

    assert check_scores(coverage, [path])


def test_function_lines_excludes_nested_function_body():
    tree = ast.parse("def outer():\n    def inner():\n        return 1\n    return inner()\n")
    assert function_lines(tree.body[0]) == {2, 4}


def test_main_loads_coverage_and_checks_source_directories(tmp_path, monkeypatch):
    from scripts import check_crap

    path = tmp_path / "covered.py"
    path.write_text("def answer():\n    return 42\n\nanswer()\n", encoding="utf-8")
    data_file = tmp_path / "coverage.data"
    coverage = Coverage(data_file=str(data_file), source=[str(tmp_path)])
    with coverage.collect():
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), {})
    coverage.save()
    monkeypatch.setattr(check_crap, "COVERAGE_DATA", data_file)
    monkeypatch.setattr(check_crap, "SOURCE_DIRECTORIES", (tmp_path,))

    assert check_crap.main() == 0
