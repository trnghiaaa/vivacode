"""Language-aware function, notebook cell, and 30-line block extraction (M4, PBI-15)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from vivacode.analysis.languages import FileClassification, classify_file, load_parser

UnitKind = Literal["function", "block", "notebook_cell"]

BLOCK_FALLBACK_LINES = 30

_JS_FAMILY = frozenset({"javascript", "typescript", "tsx"})
_JS_FUNCTION_NODE_TYPES = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "method_definition",
    }
)
_JS_FUNCTION_VALUE_TYPES = frozenset(
    {
        "arrow_function",
        "function_expression",
        "generator_function",
    }
)
_JS_SCRIPT_MIME_TYPES = frozenset({"", "text/javascript", "application/javascript", "module"})
_GENERIC_FUNCTION_NODE_TYPES = frozenset(
    {
        "function_definition",
        "function_declaration",
        "function_item",
        "method_declaration",
        "method_definition",
        "constructor_declaration",
        "method",
        "singleton_method",
    }
)


@dataclass(frozen=True, slots=True)
class ExtractedUnit:
    """A parsed function, notebook cell, or 30-line fallback block."""

    file_path: str
    language: str
    kind: UnitKind
    best_effort: bool
    name: str
    start_line: int
    end_line: int


def normalize_source_lines(text: str) -> tuple[str, list[str]]:
    """Normalize CRLF to LF and split strictly on '\\n' to stay aligned with git blame."""
    normalized = text.replace("\r\n", "\n")
    if not normalized:
        return "", []
    lines = normalized.split("\n")
    if normalized.endswith("\n"):
        lines = lines[:-1]
    return normalized, lines


def _node_text(node: Any, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _walk_preorder(root: Any) -> Iterator[Any]:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        children = node.children
        for child in reversed(children):
            stack.append(child)


def _java_start_line(node: Any) -> int:
    """Return the 1-based signature line of a Java method/constructor, skipping annotations."""
    modifiers = next((child for child in node.children if child.type == "modifiers"), None)
    if modifiers is None:
        return int(node.start_point.row) + 1

    for mod_child in modifiers.children:
        if mod_child.type not in {"annotation", "marker_annotation"}:
            return int(mod_child.start_point.row) + 1

    # Every child inside modifiers was an annotation: start at the next sibling after modifiers.
    found_modifiers = False
    for child in node.children:
        if child is modifiers:
            found_modifiers = True
            continue
        if found_modifiers:
            return int(child.start_point.row) + 1
    return int(node.start_point.row) + 1


def _extract_java_functions(
    root: Any,
    source_bytes: bytes,
    *,
    rel_path: str,
) -> list[ExtractedUnit]:
    units: list[ExtractedUnit] = []
    for node in _walk_preorder(root):
        if node.type not in {"method_declaration", "constructor_declaration"}:
            continue
        name_node = node.child_by_field_name("name")
        if name_node is None:
            continue
        name = _node_text(name_node, source_bytes).strip()
        if not name:
            continue
        start_line = _java_start_line(node)
        end_line = max(start_line, int(node.end_point.row) + 1)
        units.append(
            ExtractedUnit(
                file_path=rel_path,
                language="java",
                kind="function",
                best_effort=False,
                name=name,
                start_line=start_line,
                end_line=end_line,
            )
        )
    return units


def _js_method_start_line(node: Any) -> int:
    for child in node.children:
        if child.type != "decorator":
            return int(child.start_point.row) + 1
    return int(node.start_point.row) + 1


def _extract_js_family_functions(
    root: Any,
    source_bytes: bytes,
    *,
    rel_path: str,
    language: str,
    best_effort: bool,
    line_offset: int = 0,
) -> list[ExtractedUnit]:
    units: list[ExtractedUnit] = []
    for node in _walk_preorder(root):
        if node.type in _JS_FUNCTION_NODE_TYPES:
            name_node = node.child_by_field_name("name")
            if name_node is None:
                continue
            name = _node_text(name_node, source_bytes).strip()
            if not name:
                continue
            start_row = (
                _js_method_start_line(node) - 1
                if node.type == "method_definition"
                else int(node.start_point.row)
            )
            start_line = line_offset + start_row + 1
            end_line = max(start_line, line_offset + int(node.end_point.row) + 1)
            units.append(
                ExtractedUnit(
                    file_path=rel_path,
                    language=language,
                    kind="function",
                    best_effort=best_effort,
                    name=name,
                    start_line=start_line,
                    end_line=end_line,
                )
            )
        elif node.type == "variable_declarator":
            name_node = node.child_by_field_name("name")
            value_node = node.child_by_field_name("value")
            if (
                name_node is None
                or value_node is None
                or name_node.type != "identifier"
                or value_node.type not in _JS_FUNCTION_VALUE_TYPES
            ):
                continue
            name = _node_text(name_node, source_bytes).strip()
            if not name:
                continue
            parent = node.parent
            if parent is not None and parent.type in {
                "lexical_declaration",
                "variable_declaration",
            }:
                declarator_count = sum(
                    1 for child in parent.children if child.type == "variable_declarator"
                )
                start_row = (
                    int(parent.start_point.row)
                    if declarator_count == 1
                    else int(node.start_point.row)
                )
            else:
                start_row = int(node.start_point.row)
            start_line = line_offset + start_row + 1
            end_line = max(start_line, line_offset + int(value_node.end_point.row) + 1)
            units.append(
                ExtractedUnit(
                    file_path=rel_path,
                    language=language,
                    kind="function",
                    best_effort=best_effort,
                    name=name,
                    start_line=start_line,
                    end_line=end_line,
                )
            )
    return units


def _find_declarator_identifier(node: Any, source_bytes: bytes) -> str | None:
    """Locate the function identifier inside C/C++ style declarators."""
    if node.type in {"identifier", "field_identifier", "destructor_name", "operator_name"}:
        text = _node_text(node, source_bytes).strip()
        return text or None
    if node.type == "qualified_identifier":
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            return _find_declarator_identifier(name_node, source_bytes)
    declarator = node.child_by_field_name("declarator")
    if declarator is not None:
        return _find_declarator_identifier(declarator, source_bytes)
    for child in node.children:
        if child.type in {"identifier", "field_identifier", "function_declarator"}:
            found = _find_declarator_identifier(child, source_bytes)
            if found:
                return found
    return None


def _extract_generic_functions(
    root: Any,
    source_bytes: bytes,
    *,
    rel_path: str,
    language: str,
) -> list[ExtractedUnit]:
    units: list[ExtractedUnit] = []
    for node in _walk_preorder(root):
        if node.type not in _GENERIC_FUNCTION_NODE_TYPES:
            continue
        name: str | None = None
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            name = _node_text(name_node, source_bytes).strip() or None
        if name is None:
            declarator = node.child_by_field_name("declarator")
            if declarator is not None:
                name = _find_declarator_identifier(declarator, source_bytes)
        if not name:
            continue
        start_line = int(node.start_point.row) + 1
        end_line = max(start_line, int(node.end_point.row) + 1)
        units.append(
            ExtractedUnit(
                file_path=rel_path,
                language=language,
                kind="function",
                best_effort=True,
                name=name,
                start_line=start_line,
                end_line=end_line,
            )
        )
    return units


def _html_script_attributes(start_tag: Any, source_bytes: bytes) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for child in start_tag.children:
        if child.type != "attribute":
            continue
        attr_name: str | None = None
        attr_val = ""
        for part in child.children:
            if part.type == "attribute_name":
                attr_name = _node_text(part, source_bytes).strip().lower()
            elif part.type in {"attribute_value", "quoted_attribute_value"}:
                raw_val = _node_text(part, source_bytes).strip()
                if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in {"'", '"'}:
                    raw_val = raw_val[1:-1]
                attr_val = raw_val.strip()
        if attr_name is not None:
            attrs[attr_name] = attr_val
    return attrs


def _extract_html_script_functions(source_bytes: bytes, *, rel_path: str) -> list[ExtractedUnit]:
    html_parser = load_parser("html")
    js_parser = load_parser("javascript")
    if html_parser is None or js_parser is None:
        return []

    tree = html_parser.parse(source_bytes)
    units: list[ExtractedUnit] = []
    for node in _walk_preorder(tree.root_node):
        if node.type != "script_element":
            continue
        start_tag = next((c for c in node.children if c.type == "start_tag"), None)
        if start_tag is not None:
            attrs = _html_script_attributes(start_tag, source_bytes)
            if "src" in attrs:
                continue
            mime = attrs.get("type", "").split(";", 1)[0].strip().lower()
            if mime not in _JS_SCRIPT_MIME_TYPES:
                continue

        raw_node = next((c for c in node.children if c.type == "raw_text"), None)
        if raw_node is None:
            continue
        raw_bytes = source_bytes[raw_node.start_byte : raw_node.end_byte]
        if not raw_bytes.strip():
            continue
        js_tree = js_parser.parse(raw_bytes)
        units.extend(
            _extract_js_family_functions(
                js_tree.root_node,
                raw_bytes,
                rel_path=rel_path,
                language="javascript",
                best_effort=False,
                line_offset=int(raw_node.start_point.row),
            )
        )
    return units


def _json_string_text(node: Any, source_bytes: bytes) -> str | None:
    raw = _node_text(node, source_bytes)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, str) else None


def _extract_notebook_cells(
    rel_path: str,
    normalized_text: str,
) -> tuple[str, list[ExtractedUnit]]:
    try:
        parsed = json.loads(normalized_text)
    except json.JSONDecodeError:
        return "python", []

    if not isinstance(parsed, dict):
        return "python", []

    metadata = parsed.get("metadata")
    kernel_lang = "python"
    if isinstance(metadata, dict):
        kernelspec = metadata.get("kernelspec")
        lang_info = metadata.get("language_info")
        if isinstance(kernelspec, dict) and isinstance(kernelspec.get("language"), str):
            kernel_lang = kernelspec["language"].strip().lower() or "python"
        elif isinstance(lang_info, dict) and isinstance(lang_info.get("name"), str):
            kernel_lang = lang_info["name"].strip().lower() or "python"

    json_parser = load_parser("json")
    if json_parser is None:
        return kernel_lang, []

    source_bytes = normalized_text.encode("utf-8")
    tree = json_parser.parse(source_bytes)
    root_obj = next((c for c in tree.root_node.children if c.type == "object"), None)
    if root_obj is None:
        return kernel_lang, []

    cells_array: Any | None = None
    for pair in root_obj.children:
        if pair.type != "pair":
            continue
        key_node = pair.child_by_field_name("key")
        if key_node is not None and _json_string_text(key_node, source_bytes) == "cells":
            val_node = pair.child_by_field_name("value")
            if val_node is not None and val_node.type == "array":
                cells_array = val_node
            break

    if cells_array is None:
        return kernel_lang, []

    units: list[ExtractedUnit] = []
    code_cell_index = 0
    for item in cells_array.children:
        if item.type != "object":
            continue
        cell_type: str | None = None
        source_node: Any | None = None
        for pair in item.children:
            if pair.type != "pair":
                continue
            key_node = pair.child_by_field_name("key")
            val_node = pair.child_by_field_name("value")
            if key_node is None or val_node is None:
                continue
            key_name = _json_string_text(key_node, source_bytes)
            if key_name == "cell_type":
                cell_type = _json_string_text(val_node, source_bytes)
            elif key_name == "source":
                source_node = val_node

        if cell_type != "code" or source_node is None:
            continue

        code_cell_index += 1
        if source_node.type == "array":
            string_nodes = [c for c in source_node.children if c.type == "string"]
            if string_nodes:
                start_line = int(string_nodes[0].start_point.row) + 1
                end_line = int(string_nodes[-1].end_point.row) + 1
            else:
                start_line = int(source_node.start_point.row) + 1
                end_line = int(source_node.end_point.row) + 1
        else:
            start_line = int(source_node.start_point.row) + 1
            end_line = int(source_node.end_point.row) + 1

        end_line = max(start_line, end_line)
        units.append(
            ExtractedUnit(
                file_path=rel_path,
                language=kernel_lang,
                kind="notebook_cell",
                best_effort=True,
                name=f"cell {code_cell_index}",
                start_line=start_line,
                end_line=end_line,
            )
        )

    return kernel_lang, units


def _extract_block_units(
    rel_path: str,
    *,
    language: str,
    line_count: int,
    block_size: int = BLOCK_FALLBACK_LINES,
) -> list[ExtractedUnit]:
    if line_count <= 0:
        return []
    units: list[ExtractedUnit] = []
    block_index = 1
    for start in range(1, line_count + 1, block_size):
        end = min(line_count, start + block_size - 1)
        units.append(
            ExtractedUnit(
                file_path=rel_path,
                language=language,
                kind="block",
                best_effort=True,
                name=f"block {block_index}",
                start_line=start,
                end_line=end,
            )
        )
        block_index += 1
    return units


def extract_units(rel_path: str, text: str) -> tuple[FileClassification, list[ExtractedUnit]]:
    """Extract function units, notebook cells, or 30-line fallback blocks from a source file."""
    classification = classify_file(rel_path)
    normalized, lines = normalize_source_lines(text)
    line_count = len(lines)

    if line_count == 0 or classification.mode == "non_function":
        return classification, []

    if classification.mode == "block":
        return classification, _extract_block_units(
            rel_path,
            language=classification.language,
            line_count=line_count,
        )

    if classification.mode == "notebook":
        kernel_lang, units = _extract_notebook_cells(rel_path, normalized)
        updated_cls = FileClassification(mode="notebook", language=kernel_lang, best_effort=True)
        return updated_cls, units

    source_bytes = normalized.encode("utf-8")

    if classification.mode == "html":
        units = _extract_html_script_functions(source_bytes, rel_path=rel_path)
        units.sort(key=lambda u: (u.start_line, u.end_line, u.name))
        return classification, units

    parser = load_parser(classification.language)
    if parser is None:
        fallback_cls = FileClassification(
            mode="block",
            language=classification.language,
            best_effort=True,
        )
        return fallback_cls, _extract_block_units(
            rel_path,
            language=classification.language,
            line_count=line_count,
        )

    tree = parser.parse(source_bytes)
    if classification.language == "java":
        units = _extract_java_functions(tree.root_node, source_bytes, rel_path=rel_path)
    elif classification.language in _JS_FAMILY:
        units = _extract_js_family_functions(
            tree.root_node,
            source_bytes,
            rel_path=rel_path,
            language=classification.language,
            best_effort=classification.best_effort,
        )
    else:
        units = _extract_generic_functions(
            tree.root_node,
            source_bytes,
            rel_path=rel_path,
            language=classification.language,
        )

    units.sort(key=lambda u: (u.start_line, u.end_line, u.name))
    return classification, units
