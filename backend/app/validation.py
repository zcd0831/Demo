"""游戏静态校验：入口、基本 HTML 结构、外部资源引用与 JavaScript 语法。

校验入口是 :func:`validate_game`，它只读取游戏目录内 Agent 可见的
HTML / JS / CSS 文件，返回模型可读的中文错误列表；空列表表示通过。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

# 入口 index.html 必须具备的基本结构。
REQUIRED_INDEX_TAGS = ("html", "head", "body")
# 资源引用位置上的 URL 属性。
URL_ATTRIBUTES = frozenset(
    {
        "src",
        "href",
        "srcset",
        "poster",
        "data",
        "action",
        "formaction",
        "cite",
        "background",
        "longdesc",
        "manifest",
        "xlink:href",
        "codebase",
        "profile",
    }
)
GAME_EXTENSIONS = frozenset({".html", ".css", ".js"})
NODE_COMMAND = "node"
NODE_CHECK_TIMEOUT_SECONDS = 15
MAX_NODE_STDERR_CHARS = 2000
# 外部 URL：http(s):// 或协议相对的 //。
_EXTERNAL_URL_RE = re.compile(r"^(?:https?:)?//", re.IGNORECASE)
# 字符串中的内容在掩码后统一用 S 表示；掩码与原字符串等长，可用同一区间取回原文。
_MASKED_STRING_RE = re.compile(r"(['\"`])(S*)\1")
_CSS_URL_RE = re.compile(r"url\(\s*(?:(['\"])(S*)\1|([^)]*?))\s*\)", re.IGNORECASE)
_CSS_IMPORT_STRING_RE = re.compile(r"@import\s+(['\"])(S*)\1", re.IGNORECASE)
_JS_STATIC_IMPORT_RE = re.compile(
    r"\b(?:import|export)\b[^;]*?\bfrom\s*(['\"`])(S*)\1", re.DOTALL
)
_JS_SIDE_EFFECT_IMPORT_RE = re.compile(r"\bimport\s*(['\"`])(S*)\1")
_JS_DYNAMIC_IMPORT_RE = re.compile(r"\bimport\s*\(\s*(['\"`])(S*)\1")
_JS_IMPORT_SCRIPTS_RE = re.compile(r"\bimportScripts\s*\(([^)]*)\)")
_JS_WORKER_RE = re.compile(r"\bnew\s+(?:Shared)?Worker\s*\(\s*(['\"`])(S*)\1")
_JS_SERVICE_WORKER_RE = re.compile(
    r"\bserviceWorker\s*\.\s*register\s*\(\s*(['\"`])(S*)\1"
)
_JS_FETCH_RE = re.compile(r"\bfetch\s*\(\s*(['\"`])(S*)\1")
_JS_NETWORK_CTOR_RE = re.compile(
    r"\bnew\s+(?:WebSocket|EventSource)\s*\(\s*(['\"`])(S*)\1"
)
_JS_SEND_BEACON_RE = re.compile(r"\bsendBeacon\s*\(\s*(['\"`])(S*)\1")
_JS_URL_PROPERTY_RE = re.compile(r"\.(?:src|href|srcset|action)\s*=\s*(['\"`])(S*)\1")
_JS_SET_ATTRIBUTE_RE = re.compile(
    r"\bsetAttribute\s*\(\s*(['\"`])(S*)\1\s*,\s*(['\"`])(S*)\3"
)
_JS_REGEX_PREFIX_KEYWORDS = frozenset(
    {
        "return",
        "typeof",
        "instanceof",
        "in",
        "of",
        "new",
        "delete",
        "void",
        "throw",
        "case",
        "do",
        "else",
        "yield",
        "await",
        "if",
        "while",
        "for",
        "switch",
        "catch",
    }
)


@dataclass(slots=True)
class _ScriptRef:
    """一个被校验的脚本：内联内容或 ``src`` 指向的文件。"""

    html_label: str
    line: int
    is_module: bool
    src: str | None = None
    content: str | None = None


@dataclass(slots=True)
class _SyntaxCheck:
    """一次 ``node --check`` 检查：标签、模块类型与待检查源码。"""

    label: str
    is_module: bool
    content: str


def _is_external_url(value: str) -> bool:
    return bool(_EXTERNAL_URL_RE.match(value.strip()))


def _mask_js(text: str) -> str:
    """掩码 JS 注释、字符串与正则字面量，保留原文长度。

    只保留引号与字符串边界，便于后续在“代码位置”匹配 import / fetch 等，
    同时保证注释和普通文本里的 ``//`` 不会被当成外部资源。
    """
    chars = list(text)
    n = len(text)

    def mask(start: int, end: int) -> None:
        for index in range(start, end):
            if chars[index] != "\n":
                chars[index] = " "

    i = 0
    can_start_regex = True
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j == -1 else j
            mask(i, j)
            i = j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j == -1 else j + 2
            mask(i, end)
            i = end
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    chars[i] = "S"
                    if i + 1 < n:
                        chars[i + 1] = "S"
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                chars[i] = "S"
                i += 1
            can_start_regex = False
            continue
        if ch == "/" and can_start_regex:
            start = i
            i += 1
            in_class = False
            while i < n:
                current = text[i]
                if current == "\\":
                    i += 2
                    continue
                if current == "\n":
                    break
                if current == "[":
                    in_class = True
                elif current == "]":
                    in_class = False
                elif current == "/" and not in_class:
                    i += 1
                    break
                i += 1
            while i < n and (text[i].isalpha() or text[i] in "_$"):
                i += 1
            mask(start, i)
            can_start_regex = False
            continue
        if ch.isalpha() or ch in "_$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            word = text[i:j]
            can_start_regex = word in _JS_REGEX_PREFIX_KEYWORDS
            i = j
            continue
        if ch.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "."):
                j += 1
            can_start_regex = False
            i = j
            continue
        if ch in ")]}":
            can_start_regex = False
        elif ch in "([{,;:=!&|?+-*%<>~^/":
            can_start_regex = True
        elif ch == ".":
            can_start_regex = False
        i += 1
    return "".join(chars)


def _mask_css(text: str) -> str:
    """掩码 CSS 注释与字符串内容，保留原文长度。"""
    chars = list(text)
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    chars[i] = "S"
                    if i + 1 < n:
                        chars[i + 1] = "S"
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                chars[i] = "S"
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j == -1 else j + 2
            for index in range(i, end):
                if chars[index] != "\n":
                    chars[index] = " "
            i = end
            continue
        i += 1
    return "".join(chars)


def _css_external_refs(text: str) -> list[str]:
    masked = _mask_css(text)
    found: list[str] = []

    def record(value: str) -> None:
        value = value.strip()
        if _is_external_url(value):
            found.append(value)

    for match in _CSS_URL_RE.finditer(masked):
        if match.group(2) is not None:
            record(text[match.start(2) : match.end(2)])
        else:
            record(text[match.start(3) : match.end(3)])
    for match in _CSS_IMPORT_STRING_RE.finditer(masked):
        record(text[match.start(2) : match.end(2)])
    return _unique(found)


def _js_external_refs(text: str) -> list[str]:
    masked = _mask_js(text)
    found: list[str] = []

    def record_from_group(match: re.Match[str], group: int) -> None:
        value = text[match.start(group) : match.end(group)].strip()
        if _is_external_url(value):
            found.append(value)

    def record_strings_in_args(match: re.Match[str]) -> None:
        start, end = match.span(1)
        masked_args = masked[start:end]
        original_args = text[start:end]
        for literal in _MASKED_STRING_RE.finditer(masked_args):
            value = original_args[literal.start(2) : literal.end(2)].strip()
            if _is_external_url(value):
                found.append(value)

    for regex in (
        _JS_STATIC_IMPORT_RE,
        _JS_SIDE_EFFECT_IMPORT_RE,
        _JS_DYNAMIC_IMPORT_RE,
        _JS_WORKER_RE,
        _JS_SERVICE_WORKER_RE,
        _JS_FETCH_RE,
        _JS_NETWORK_CTOR_RE,
        _JS_SEND_BEACON_RE,
        _JS_URL_PROPERTY_RE,
    ):
        for match in regex.finditer(masked):
            record_from_group(match, 2)

    for match in _JS_IMPORT_SCRIPTS_RE.finditer(masked):
        record_strings_in_args(match)

    for match in _JS_SET_ATTRIBUTE_RE.finditer(masked):
        attribute = text[match.start(2) : match.end(2)].strip().lower()
        if attribute in {"src", "href", "srcset", "action"}:
            record_from_group(match, 4)

    return _unique(found)


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _is_js_script_type(script_type: str) -> bool:
    if script_type == "module":
        return True
    base = script_type.split(";", 1)[0].strip()
    return base in {
        "",
        "text/javascript",
        "application/javascript",
        "application/ecmascript",
        "text/ecmascript",
        "text/jscript",
        "text/livescript",
    }


class _GameHTMLParser(HTMLParser):
    """收集 HTML 文档的声明、标签、脚本与 CSS 来源；不构建 DOM。"""

    def __init__(self, label: str) -> None:
        super().__init__(convert_charrefs=True)
        self.label = label
        self.has_doctype = False
        self.tags: set[str] = set()
        self.issues: list[str] = []
        self.css_sources: list[tuple[str, str]] = []
        self.inline_scripts: list[_ScriptRef] = []
        self.script_srcs: list[_ScriptRef] = []
        self._inline: tuple[int, bool, list[str]] | None = None
        self._style: tuple[int, list[str]] | None = None

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower().startswith("doctype"):
            self.has_doctype = True

    def _check_attributes(self, tag: str, attributes: dict[str, str]) -> None:
        for name, value in attributes.items():
            if name in URL_ATTRIBUTES:
                if name == "srcset":
                    for candidate in value.split(","):
                        parts = candidate.strip().split()
                        if parts and _is_external_url(parts[0]):
                            self.issues.append(
                                f"{self.label} 的 {name} 引用了外部资源：{parts[0]}"
                            )
                elif _is_external_url(value):
                    self.issues.append(
                        f"{self.label} 的 {name} 引用了外部资源：{value.strip()}"
                    )
            elif name == "style":
                self.css_sources.append((f"{self.label} 的 style 属性", value))
        if tag == "meta" and attributes.get("http-equiv", "").strip().lower() == "refresh":
            content = attributes.get("content", "")
            match = re.search(r"url\s*=\s*([^;]+)", content, re.IGNORECASE)
            if match:
                url = match.group(1).strip().strip("'\"")
                if _is_external_url(url):
                    self.issues.append(
                        f"{self.label} 的 meta refresh 引用了外部资源：{url}"
                    )

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001 - 标准库签名
        tag = tag.lower()
        self.tags.add(tag)
        attributes = {
            name.lower(): (value if value is not None else "") for name, value in attrs
        }
        self._check_attributes(tag, attributes)
        line = self.getpos()[0]
        if tag == "script":
            script_type = attributes.get("type", "").strip().lower()
            is_module = script_type == "module"
            src = attributes.get("src", "").strip()
            if _is_js_script_type(script_type):
                if src:
                    self.script_srcs.append(
                        _ScriptRef(self.label, line, is_module, src=src)
                    )
                else:
                    self._inline = (line, is_module, [])
        elif tag == "style":
            self._style = (line, [])

    def handle_startendtag(self, tag: str, attrs) -> None:  # noqa: ANN001
        self.handle_starttag(tag, attrs)
        lowered = tag.lower()
        if lowered == "script" and self._inline is not None:
            self.handle_endtag("script")
        elif lowered == "style" and self._style is not None:
            self.handle_endtag("style")

    def handle_data(self, data: str) -> None:
        if self._inline is not None:
            self._inline[2].append(data)
        elif self._style is not None:
            self._style[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script" and self._inline is not None:
            line, is_module, chunks = self._inline
            self.inline_scripts.append(
                _ScriptRef(self.label, line, is_module, content="".join(chunks))
            )
            self._inline = None
        elif tag == "style" and self._style is not None:
            line, chunks = self._style
            self.css_sources.append(
                (f"{self.label} 第 {line} 行 <style>", "".join(chunks))
            )
            self._style = None

    def close(self) -> None:
        super().close()
        # 容错处理未闭合的 <script> / <style>。
        if self._inline is not None:
            line, is_module, chunks = self._inline
            self.inline_scripts.append(
                _ScriptRef(self.label, line, is_module, content="".join(chunks))
            )
            self._inline = None
        if self._style is not None:
            line, chunks = self._style
            self.css_sources.append(
                (f"{self.label} 第 {line} 行 <style>", "".join(chunks))
            )
            self._style = None


def _check_index_structure(game_dir: Path) -> list[str]:
    index_path = game_dir / "index.html"
    if not index_path.is_file():
        return ["缺少入口文件 index.html。"]
    try:
        content = index_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"无法读取 index.html：{exc}"]
    if not content.lstrip("\ufeff").strip():
        return ["index.html 为空。"]
    parser = _GameHTMLParser("index.html")
    parser.feed(content)
    parser.close()
    missing: list[str] = []
    if not parser.has_doctype:
        missing.append("<!doctype html> 声明")
    for tag in REQUIRED_INDEX_TAGS:
        if tag not in parser.tags:
            missing.append(f"<{tag}> 标签")
    if not missing:
        return []
    return [
        "index.html 缺少基本 HTML 结构："
        + "、".join(missing)
        + "（基本结构应包含 <!doctype html>、<html>、<head>、<body>）。"
    ]


def game_files(game_dir: Path) -> dict[str, Path]:
    """返回游戏目录内可校验的 HTML/CSS/JS 文件（相对路径 -> 绝对路径）。"""
    game_dir = game_dir.resolve()
    found: dict[str, Path] = {}
    for path in sorted(game_dir.rglob("*")):
        if not path.is_file():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(game_dir):
            continue
        if resolved.suffix.lower() not in GAME_EXTENSIONS:
            continue
        found[resolved.relative_to(game_dir).as_posix()] = resolved
    return dict(sorted(found.items()))


def _read_text(path: Path, label: str) -> tuple[str | None, str | None]:
    try:
        return path.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"无法读取 {label}：{exc}"


def _script_label(label: str, is_module: bool) -> str:
    return f"{label}（module）" if is_module else label


def _collect_script_checks(
    game_dir: Path,
    files: dict[str, Path],
    contents: dict[str, str],
    parsers: dict[str, _GameHTMLParser],
) -> tuple[list[_SyntaxCheck], list[str]]:
    """汇总需要做语法检查的脚本；同时报告缺失或无法解析的脚本引用。"""
    checks: list[_SyntaxCheck] = []
    errors: list[str] = []
    referenced: dict[str, set[bool]] = {}

    for html_relative in sorted(parsers):
        parser = parsers[html_relative]
        html_path = files[html_relative]
        for script in parser.inline_scripts:
            content = script.content or ""
            if not content.strip():
                continue
            base_label = f"{html_relative} 第 {script.line} 行的内联 <script>"
            checks.append(
                _SyntaxCheck(
                    _script_label(base_label, script.is_module),
                    script.is_module,
                    content,
                )
            )
        for script in parser.script_srcs:
            src = (script.src or "").strip()
            if not src or _is_external_url(src):
                continue
            if src.startswith("/"):
                errors.append(
                    f"{html_relative} 第 {script.line} 行的 <script> 引用必须使用相对路径：{src}"
                )
                continue
            path_part = src.split("#", 1)[0].split("?", 1)[0]
            resolved = (html_path.parent / path_part).resolve()
            if not resolved.is_relative_to(game_dir):
                errors.append(
                    f"{html_relative} 第 {script.line} 行的 <script> 引用越出游戏目录：{src}"
                )
                continue
            relative = resolved.relative_to(game_dir).as_posix()
            if resolved.suffix.lower() != ".js":
                errors.append(
                    f"{html_relative} 第 {script.line} 行的 <script> 引用的脚本必须是 .js 文件：{src}"
                )
                continue
            if relative not in files:
                errors.append(
                    f"{html_relative} 第 {script.line} 行的 <script> 引用的脚本不存在：{src}"
                )
                continue
            referenced.setdefault(relative, set()).add(script.is_module)

    for relative in sorted(referenced):
        content = contents.get(relative)
        if content is None:
            continue
        for is_module in sorted(referenced[relative]):
            checks.append(
                _SyntaxCheck(_script_label(relative, is_module), is_module, content)
            )

    for relative in sorted(contents):
        if not relative.lower().endswith(".js"):
            continue
        if relative in referenced:
            continue
        content = contents[relative]
        if not content.strip():
            continue
        checks.append(_SyntaxCheck(relative, False, content))

    return checks, errors


def _run_syntax_checks(checks: list[_SyntaxCheck]) -> list[str]:
    """用 ``node --check`` 检查脚本；module 写 ``.mjs``，其余写 ``.cjs``。"""
    if not checks:
        return []
    node = shutil.which(NODE_COMMAND)
    if node is None:
        return [
            "找不到 Node（node 命令），无法检查 JavaScript 语法；请在后端服务器安装 Node。"
        ]
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="game-agent-validate-") as temp_dir:
        temp_path = Path(temp_dir)
        for index, check in enumerate(checks):
            suffix = ".mjs" if check.is_module else ".cjs"
            target = temp_path / f"script-{index}{suffix}"
            try:
                target.write_text(check.content, encoding="utf-8")
            except OSError as exc:
                errors.append(f"无法准备 {check.label} 的语法检查文件：{exc}")
                continue
            try:
                result = subprocess.run(
                    [node, "--check", str(target)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=NODE_CHECK_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired:
                errors.append(f"{check.label} 的 JavaScript 语法检查超时。")
                continue
            except OSError as exc:
                errors.append(f"无法运行 Node 检查 JavaScript 语法：{exc}")
                break
            if result.returncode == 0:
                continue
            stderr = (result.stderr or result.stdout or "").strip()
            stderr = stderr.replace(str(target), check.label)
            if len(stderr) > MAX_NODE_STDERR_CHARS:
                stderr = stderr[:MAX_NODE_STDERR_CHARS] + "\n…（已截断）"
            if stderr:
                errors.append(f"{check.label} 存在 JavaScript 语法错误：\n{stderr}")
            else:
                errors.append(
                    f"{check.label} 存在 JavaScript 语法错误"
                    f"（node --check 退出码 {result.returncode}）。"
                )
    return errors


def validate_game(game_dir: Path) -> list[str]:
    """对游戏目录做静态校验，返回错误列表；空列表表示通过。"""
    game_dir = game_dir.resolve()
    errors = _check_index_structure(game_dir)
    files = game_files(game_dir)
    contents: dict[str, str] = {}
    parsers: dict[str, _GameHTMLParser] = {}

    for relative, path in files.items():
        suffix = path.suffix.lower()
        content, read_error = _read_text(path, relative)
        if read_error is not None:
            errors.append(read_error)
            continue
        assert content is not None
        contents[relative] = content
        if suffix == ".html":
            parser = _GameHTMLParser(relative)
            parser.feed(content)
            parser.close()
            parsers[relative] = parser
            errors.extend(parser.issues)
            for label, css in parser.css_sources:
                for url in _css_external_refs(css):
                    errors.append(f"{label} 的 CSS 引用了外部资源：{url}")
            for script in parser.inline_scripts:
                for url in _js_external_refs(script.content or ""):
                    errors.append(
                        f"{relative} 第 {script.line} 行的内联 JavaScript "
                        f"引用了外部资源：{url}"
                    )
        elif suffix == ".css":
            for url in _css_external_refs(content):
                errors.append(f"{relative} 的 CSS 引用了外部资源：{url}")
        elif suffix == ".js":
            for url in _js_external_refs(content):
                errors.append(f"{relative} 的 JavaScript 引用了外部资源：{url}")

    checks, script_errors = _collect_script_checks(game_dir, files, contents, parsers)
    errors.extend(script_errors)
    errors.extend(_run_syntax_checks(checks))
    return errors
