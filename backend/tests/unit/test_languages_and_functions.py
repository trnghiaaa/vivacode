"""Unit tests for language classification and function/cell/block extraction (M4, PBI-15)."""

from __future__ import annotations

import json

from vivacode.analysis.functions import (
    BLOCK_FALLBACK_LINES,
    extract_units,
    normalize_source_lines,
)
from vivacode.analysis.languages import classify_file


def test_classify_file_distinguishes_tested_best_effort_non_function_and_blocks() -> None:
    java = classify_file("src/main/java/Cart.java")
    assert (java.mode, java.language, java.best_effort) == ("grammar", "java", False)

    js = classify_file("js/app.mjs")
    assert (js.mode, js.language, js.best_effort) == ("grammar", "javascript", False)

    html = classify_file("public/index.html")
    assert (html.mode, html.language, html.best_effort) == ("html", "html", False)

    py = classify_file("scripts/helper.py")
    assert (py.mode, py.language, py.best_effort) == ("grammar", "python", True)

    nb = classify_file("notebooks/loans.ipynb")
    assert (nb.mode, nb.language, nb.best_effort) == ("notebook", "python", True)

    css = classify_file("css/styles.css")
    assert css.mode == "non_function"

    md = classify_file("README.md")
    assert md.mode == "non_function"

    vb = classify_file("legacy/ReportExport.vb")
    assert (vb.mode, vb.language, vb.best_effort) == ("block", "vb", True)


def test_normalize_source_lines_handles_crlf_and_unicode_line_separators() -> None:
    # \u2028 must not split a line because git blame counts only LF lines.
    raw = "first();\r\nconst s = '\u2028';\r\nlast();\r\n"
    normalized, lines = normalize_source_lines(raw)
    assert normalized == "first();\nconst s = '\u2028';\nlast();\n"
    assert lines == ["first();", "const s = '\u2028';", "last();"]
    assert normalize_source_lines("") == ("", [])


def test_java_methods_constructors_and_annotations_start_at_signature() -> None:
    source = (
        "package shop;\n"
        "\n"
        "public class Order {\n"
        "    private final String id;\n"
        "\n"
        "    public Order(String id) {\n"
        "        this.id = id;\n"
        "    }\n"
        "\n"
        "    @Override\n"
        '    @SuppressWarnings("unused")\n'
        "    public String toString() {\n"
        "        return id;\n"
        "    }\n"
        "\n"
        "    @Deprecated\n"
        "    int rank() {\n"
        "        return 1;\n"
        "    }\n"
        "}\n"
    )
    cls, units = extract_units("src/main/java/shop/Order.java", source)
    assert cls.language == "java"
    assert not cls.best_effort
    assert [(u.name, u.kind, u.start_line, u.end_line) for u in units] == [
        ("Order", "function", 6, 8),
        ("toString", "function", 12, 14),
        ("rank", "function", 17, 19),
    ]


def test_javascript_declarations_arrows_methods_and_callbacks() -> None:
    source = (
        "function greet(name) {\n"
        "  return 'hi ' + name;\n"
        "}\n"
        "\n"
        "const double = (x) => {\n"
        "  return x * 2;\n"
        "};\n"
        "\n"
        "class Counter {\n"
        "  inc(step) {\n"
        "    return step + 1;\n"
        "  }\n"
        "}\n"
        "\n"
        "test('anonymous callback ignored', function () {\n"
        "  return greet('a');\n"
        "});\n"
    )
    cls, units = extract_units("src/app.js", source)
    assert (cls.language, cls.best_effort) == ("javascript", False)
    assert [(u.name, u.start_line, u.end_line) for u in units] == [
        ("greet", 1, 3),
        ("double", 5, 7),
        ("inc", 10, 12),
    ]


def test_html_extracts_inline_script_functions_and_ignores_external_or_json() -> None:
    source = (
        "<!doctype html>\n"
        "<html>\n"
        "<head>\n"
        '  <script src="js/app.js"></script>\n'
        '  <script type="application/json">{"a": 1}</script>\n'
        "</head>\n"
        "<body>\n"
        "  <script>\n"
        "    function showBanner(msg) {\n"
        "      return msg.trim();\n"
        "    }\n"
        "  </script>\n"
        "</body>\n"
        "</html>\n"
    )
    cls, units = extract_units("index.html", source)
    assert cls.mode == "html"
    assert len(units) == 1
    assert (units[0].name, units[0].language, units[0].best_effort) == (
        "showBanner",
        "javascript",
        False,
    )
    assert (units[0].start_line, units[0].end_line) == (9, 11)


def test_python_functions_mark_best_effort_and_exclude_decorators() -> None:
    source = (
        "def helper(x):\n    return x + 1\n\n@staticmethod\ndef decorated(y):\n    return y * 2\n"
    )
    cls, units = extract_units("app/calc.py", source)
    assert (cls.language, cls.best_effort) == ("python", True)
    assert [(u.name, u.start_line, u.end_line, u.best_effort) for u in units] == [
        ("helper", 1, 2, True),
        ("decorated", 5, 6, True),
    ]


def test_notebook_extracts_only_code_cells_and_handles_invalid_json() -> None:
    nb = {
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": ["# Heading"]},
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": ["x = 1\n", "y = 2"],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": ["print(x + y)"],
            },
        ],
        "metadata": {"kernelspec": {"language": "python"}},
        "nbformat": 4,
    }
    text = json.dumps(nb, indent=2)
    cls, units = extract_units("notebooks/demo.ipynb", text)
    assert (cls.mode, cls.language, cls.best_effort) == ("notebook", "python", True)
    assert [(u.name, u.kind, u.best_effort) for u in units] == [
        ("cell 1", "notebook_cell", True),
        ("cell 2", "notebook_cell", True),
    ]
    assert units[0].end_line > units[0].start_line

    bad_cls, bad_units = extract_units("notebooks/broken.ipynb", "{not valid json")
    assert bad_cls.mode == "notebook"
    assert bad_units == []


def test_unknown_code_language_falls_back_to_30_line_blocks_and_non_function_has_none() -> None:
    vb_lines = "\n".join(f"Dim x{i} As Integer = {i}" for i in range(1, 46)) + "\n"
    cls, units = extract_units("legacy/Export.vb", vb_lines)
    assert (cls.mode, cls.language, cls.best_effort) == ("block", "vb", True)
    assert [(u.name, u.kind, u.best_effort, u.start_line, u.end_line) for u in units] == [
        ("block 1", "block", True, 1, BLOCK_FALLBACK_LINES),
        ("block 2", "block", True, BLOCK_FALLBACK_LINES + 1, 45),
    ]

    css_cls, css_units = extract_units("css/site.css", "body {\n  margin: 0;\n}\n")
    assert css_cls.mode == "non_function"
    assert css_units == []
