"""tree-sitter 解析：抽取符号（类/函数/方法/接口）、起止行、签名、docstring 与导入关系。

支持 python、typescript/javascript（含 tsx/jsx）与 vue（提取 <script> 块后按 TS/TSX 解析）。
解析失败不抛异常，返回 parse_ok=False，由上层降级为行窗口切片。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import tree_sitter
import tree_sitter_language_pack as pack

# 语法对象只取一次
_PARSERS: dict[str, tree_sitter.Parser] = {}


def _parser(name: str) -> tree_sitter.Parser:
    if name not in _PARSERS:
        _PARSERS[name] = tree_sitter.Parser(pack.get_language(name))
    return _PARSERS[name]


@dataclass
class SymbolDraft:
    kind: str  # class / function / method / interface
    name: str
    qualname: str
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    parent_qualname: str | None = None


@dataclass
class ImportDraft:
    module: str  # 模块路径；python 相对导入时可为空
    line: int
    level: int = 0  # python 相对导入层级（. 的个数）
    names: list[str] = field(default_factory=list)  # from x import a, b 里的名字


@dataclass
class ParsedFile:
    symbols: list[SymbolDraft] = field(default_factory=list)
    imports: list[ImportDraft] = field(default_factory=list)
    parse_ok: bool = True


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _first_line(text: str, limit: int = 200) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return _collapse(line)[:limit]


def _clean_py_docstring(raw: str) -> str:
    text = raw.strip()
    # 去掉字符串前缀与引号
    text = re.sub(r"^[rRbBuUfF]{0,2}('''|\"\"\"|'|\")", "", text)
    text = re.sub(r"('''|\"\"\"|'|\")$", "", text)
    return text.strip()[:400]


# --------------------------------------------------------------------------- python
def _py_docstring(body_node, source: bytes) -> str | None:
    if body_node is None:
        return None
    for child in body_node.children:
        if child.type == "docstring":
            return _clean_py_docstring(source[child.start_byte : child.end_byte].decode("utf-8", "replace"))
        if child.type == "expression_statement" and child.child_count >= 1:
            first = child.children[0]
            if first.type in ("string", "concatenated_string"):
                return _clean_py_docstring(source[first.start_byte : first.end_byte].decode("utf-8", "replace"))
        break  # 只看第一条语句
    return None


def _py_signature(node, source: bytes) -> str | None:
    params = node.child_by_field_name("parameters")
    if params is None:
        return _first_line(source[node.start_byte : node.end_byte].decode("utf-8", "replace"))
    text = source[node.start_byte : params.end_byte].decode("utf-8", "replace")
    return _collapse(text)[:240]


def _parse_python(source: bytes) -> ParsedFile:
    tree = _parser("python").parse(source)
    parsed = ParsedFile()
    root = tree.root_node

    def add_function(node, scope: list[str], in_class: bool, start_row: int, end_row: int) -> SymbolDraft | None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return None
        name = name_node.text.decode("utf-8", "replace")
        body = node.child_by_field_name("body")
        sym = SymbolDraft(
            kind="method" if in_class else "function",
            name=name,
            qualname=".".join(scope + [name]),
            start_line=start_row + 1,
            end_line=end_row + 1,
            signature=_py_signature(node, source),
            docstring=_py_docstring(body, source),
            parent_qualname=".".join(scope) if scope else None,
        )
        parsed.symbols.append(sym)
        return sym

    def add_class(node, scope: list[str], start_row: int, end_row: int) -> SymbolDraft | None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return None
        name = name_node.text.decode("utf-8", "replace")
        body = node.child_by_field_name("body")
        sym = SymbolDraft(
            kind="class",
            name=name,
            qualname=".".join(scope + [name]),
            start_line=start_row + 1,
            end_line=end_row + 1,
            signature=_first_line(source[node.start_byte : node.end_byte].decode("utf-8", "replace")),
            docstring=_py_docstring(body, source),
            parent_qualname=".".join(scope) if scope else None,
        )
        parsed.symbols.append(sym)
        return sym

    def visit_class_body(class_node, scope: list[str]) -> None:
        body = class_node.child_by_field_name("body")
        if body is None:
            return
        for child in body.children:
            if child.type == "decorated_definition":
                inner = child.child_by_field_name("definition")
                if inner is None:
                    continue
                if inner.type == "function_definition":
                    add_function(inner, scope, True, child.start_point[0], child.end_point[0])
                elif inner.type == "class_definition":
                    add_class(inner, scope, child.start_point[0], child.end_point[0])
            elif child.type == "function_definition":
                add_function(child, scope, True, child.start_point[0], child.end_point[0])
            elif child.type == "class_definition":
                add_class(child, scope, child.start_point[0], child.end_point[0])

    def visit_module(module_node) -> None:
        for child in module_node.children:
            t = child.type
            if t == "import_statement":
                for sub in child.children:
                    if sub.type == "dotted_name":
                        parsed.imports.append(ImportDraft(module=sub.text.decode(), line=child.start_point[0] + 1))
                    elif sub.type == "aliased_import":
                        name_node = sub.child_by_field_name("name")
                        if name_node is not None:
                            parsed.imports.append(
                                ImportDraft(module=name_node.text.decode(), line=child.start_point[0] + 1)
                            )
            elif t == "import_from_statement":
                module_node_ = child.child_by_field_name("module_name")
                raw_module = module_node_.text.decode() if module_node_ is not None else ""
                level = 0
                while raw_module.startswith("."):
                    level += 1
                    raw_module = raw_module[1:]
                names: list[str] = []
                for sub in child.children:
                    if sub.type in ("dotted_name", "aliased_import") and sub != module_node_:
                        if sub.type == "aliased_import":
                            n = sub.child_by_field_name("name")
                            if n is not None:
                                names.append(n.text.decode())
                        else:
                            names.append(sub.text.decode())
                parsed.imports.append(
                    ImportDraft(module=raw_module, line=child.start_point[0] + 1, level=level, names=names)
                )
            elif t == "decorated_definition":
                inner = child.child_by_field_name("definition")
                if inner is None:
                    continue
                if inner.type == "function_definition":
                    add_function(inner, [], False, child.start_point[0], child.end_point[0])
                elif inner.type == "class_definition":
                    add_class(inner, [], child.start_point[0], child.end_point[0])
                    visit_class_body(inner, [inner.child_by_field_name("name").text.decode()])
            elif t == "function_definition":
                add_function(child, [], False, child.start_point[0], child.end_point[0])
            elif t == "class_definition":
                add_class(child, [], child.start_point[0], child.end_point[0])
                visit_class_body(child, [child.child_by_field_name("name").text.decode()])

    visit_module(root)
    return parsed


# --------------------------------------------------------------------------- TS / JS
TS_FUNCTION_TYPES = {"function_declaration", "generator_function_declaration", "function_expression"}
TS_CLASS_TYPES = {"class_declaration", "abstract_class_declaration", "class"}


def _ts_signature(node, source: bytes) -> str | None:
    body = node.child_by_field_name("body")
    if body is not None and body.start_byte > node.start_byte:
        raw = source[node.start_byte : body.start_byte].decode("utf-8", "replace")
        raw = raw.rstrip().rstrip("=>").strip()
        return _collapse(raw)[:240] or None
    return _first_line(source[node.start_byte : node.end_byte].decode("utf-8", "replace"))


def _ts_module_source(node, source: bytes) -> str | None:
    src = node.child_by_field_name("source")
    if src is None:
        return None
    return source[src.start_byte : src.end_byte].decode("utf-8", "replace").strip("'\"`")


def _parse_ts(source: bytes, grammar: str, line_offset: int = 0) -> ParsedFile:
    tree = _parser(grammar).parse(source)
    parsed = ParsedFile()
    root = tree.root_node

    def add_function(node, scope: list[str], start_row: int, end_row: int) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = name_node.text.decode("utf-8", "replace")
        parsed.symbols.append(
            SymbolDraft(
                kind="function",
                name=name,
                qualname=".".join(scope + [name]),
                start_line=start_row + line_offset + 1,
                end_line=end_row + line_offset + 1,
                signature=_ts_signature(node, source),
                parent_qualname=".".join(scope) if scope else None,
            )
        )

    def add_class(node, scope: list[str], start_row: int, end_row: int) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = name_node.text.decode("utf-8", "replace")
        qual = ".".join(scope + [name])
        parsed.symbols.append(
            SymbolDraft(
                kind="class",
                name=name,
                qualname=qual,
                start_line=start_row + line_offset + 1,
                end_line=end_row + line_offset + 1,
                signature=_first_line(source[node.start_byte : node.end_byte].decode("utf-8", "replace")),
                parent_qualname=".".join(scope) if scope else None,
            )
        )
        body = node.child_by_field_name("body")
        if body is None:
            return
        for child in body.children:
            if child.type == "method_definition":
                mname = child.child_by_field_name("name")
                if mname is None:
                    continue
                mname_text = mname.text.decode("utf-8", "replace").strip("'\"")
                parsed.symbols.append(
                    SymbolDraft(
                        kind="method",
                        name=mname_text,
                        qualname=f"{qual}.{mname_text}",
                        start_line=child.start_point[0] + line_offset + 1,
                        end_line=child.end_point[0] + line_offset + 1,
                        signature=_ts_signature(child, source),
                        parent_qualname=qual,
                    )
                )

    def visit_statements(node) -> None:
        for child in node.children:
            t = child.type
            if t in TS_CLASS_TYPES:
                add_class(child, [], child.start_point[0], child.end_point[0])
            elif t in TS_FUNCTION_TYPES:
                add_function(child, [], child.start_point[0], child.end_point[0])
            elif t == "interface_declaration":
                name_node = child.child_by_field_name("name")
                if name_node is not None:
                    name = name_node.text.decode("utf-8", "replace")
                    parsed.symbols.append(
                        SymbolDraft(
                            kind="interface",
                            name=name,
                            qualname=name,
                            start_line=child.start_point[0] + line_offset + 1,
                            end_line=child.end_point[0] + line_offset + 1,
                            signature=_first_line(source[child.start_byte : child.end_byte].decode("utf-8", "replace")),
                        )
                    )
            elif t == "import_statement":
                mod = _ts_module_source(child, source)
                if mod:
                    parsed.imports.append(
                        ImportDraft(module=mod, line=child.start_point[0] + line_offset + 1)
                    )
            elif t == "export_statement":
                src = child.child_by_field_name("source")
                if src is not None:
                    mod = source[src.start_byte : src.end_byte].decode("utf-8", "replace").strip("'\"`")
                    if mod:
                        parsed.imports.append(
                            ImportDraft(module=mod, line=child.start_point[0] + line_offset + 1)
                        )
                visit_statements(child)
            elif t == "lexical_declaration" or t == "variable_declaration":
                for sub in child.children:
                    if sub.type != "variable_declarator":
                        continue
                    name_node = sub.child_by_field_name("name")
                    value = sub.child_by_field_name("value")
                    if name_node is None or value is None:
                        continue
                    if value.type in ("arrow_function", "function_expression", "function"):
                        if name_node.type != "identifier":
                            continue
                        name = name_node.text.decode("utf-8", "replace")
                        parsed.symbols.append(
                            SymbolDraft(
                                kind="function",
                                name=name,
                                qualname=name,
                                start_line=child.start_point[0] + line_offset + 1,
                                end_line=sub.end_point[0] + line_offset + 1,
                                signature=_first_line(source[sub.start_byte : sub.end_byte].decode("utf-8", "replace")),
                            )
                        )

    visit_statements(root)
    return parsed


# --------------------------------------------------------------------------- vue
_SCRIPT_LANG_RE = re.compile(r"<script\b[^>]*\blang\s*=\s*[\"']([A-Za-z]+)[\"']", re.IGNORECASE)


def _parse_vue(source: bytes, source_text: str) -> ParsedFile:
    parsed = ParsedFile()
    tree = _parser("vue").parse(source)

    def walk(node) -> None:
        if node.type == "script_element":
            raw = next((c for c in node.children if c.type == "raw_text"), None)
            if raw is None:
                return
            content = source[raw.start_byte : raw.end_byte]
            if not content.strip():
                return
            open_tag = source[node.start_byte : raw.start_byte].decode("utf-8", "replace")
            m = _SCRIPT_LANG_RE.search(open_tag)
            lang_attr = (m.group(1).lower() if m else "js")
            grammar = "tsx" if lang_attr in ("tsx", "jsx") else ("typescript" if lang_attr == "ts" else "javascript")
            try:
                sub = _parse_ts(content, grammar, line_offset=raw.start_point[0])
            except Exception:  # pragma: no cover - 语法解析异常降级
                return
            parsed.symbols.extend(sub.symbols)
            parsed.imports.extend(sub.imports)
            return
        for child in node.children:
            walk(child)

    walk(tree.root_node)
    return parsed


# --------------------------------------------------------------------------- entry
def parse_file(path: str, lang: str, source_text: str) -> ParsedFile:
    source = source_text.encode("utf-8", "replace")
    try:
        if lang == "python":
            return _parse_python(source)
        if lang == "typescript":
            grammar = "tsx" if Path(path).suffix.lower() in (".tsx",) else "typescript"
            return _parse_ts(source, grammar)
        if lang == "javascript":
            grammar = "tsx" if Path(path).suffix.lower() in (".jsx",) else "javascript"
            return _parse_ts(source, grammar)
        if lang == "vue":
            return _parse_vue(source, source_text)
        return ParsedFile(parse_ok=True)  # markdown 等由 chunker 单独处理
    except Exception:  # pragma: no cover - 解析失败降级
        return ParsedFile(parse_ok=False)
