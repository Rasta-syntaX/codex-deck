"""Bounded, display-only Markdown for streaming agent replies."""

import re
from functools import lru_cache

from rich.text import Text

from .model import safe

# The transcript already has a per-item limit. Also bound span counts for
# punctuation-heavy messages and keep markup or lexer names out of Rich styles.
_LIMIT = 16_000
_SPANS = 512
_FENCE = re.compile(r"^ {0,3}(\x60{3,}+|~{3,}+)(.*)")
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+")
_LIST = re.compile(r"^([ \t]*)([-+*]|\d{1,9}[.)])[ \t]+")
_CHECK = re.compile(r"^[ \t]*[-+*] +\[([ xX])\] +")
_INLINE = re.compile(
    r"(?P<ticks>\x60{1,2})(?P<code>[^\x60]++)(?P=ticks)"
    r"|\*\*(?=\S)(?P<bold>(?:(?!\*\*).)++)(?<!\s)\*\*"
    r"|(?<!\w)__(?=\S)(?P<under>(?:(?!__).)++)(?<!\s)__(?!\w)"
    r"|(?P<image>!?)\[(?P<label>[^\[\]]{0,512})\]\((?P<url>(?:[^()]++|\([^()]*+\))++)\)"
)
_INLINE_CODE = "#ffdc74 on #20284a"
_LINK = "underline #81eeff"
_GRAPHITE = {
    _INLINE_CODE: "#bce2d2 on #282f31", _LINK: "underline #b1d9cc",
    "#81eeff": "#b1d9cc", "#a7c7ff": "#b6bbc1", "#c6dafd": "#cfd5da",
    "#b8ff52": "#a9dfbc", "#ff91a3": "#f19f93", "#b8ff90": "#a1d7b6",
    "bold #32ffcb": "bold #efefec", "bold #c5a4ff": "bold #d4d9de",
    "bold #81eeff": "bold #a9dfbc", "bold #d6aaff": "bold #c4b7ed",
    "italic #a3b2d3": "italic #91999e", "#61e9ff": "#bdd7e2", "#ffd46a": "#efd3ab",
}


def _inline(text, line, style=None, nested=False):
    cursor = 0
    for match in _INLINE.finditer(line):
        if len(text.spans) >= _SPANS:
            break
        text.append(line[cursor:match.start()], style)
        if match["code"]:
            text.append(match["code"], _INLINE_CODE)
        elif strong := match["bold"] or match["under"]:
            if nested:
                text.append(strong, "bold")
            else:
                _inline(text, strong, style or "bold", nested=True)
        else:
            # Show the destination as plain text, never a terminal escape or a
            # Rich link action. An image data URL can contain megabytes of text.
            label, destination = match["label"], match["url"].strip()
            if match["image"] and destination.lower().startswith("data:image/"):
                text.append((label or "Image") + " · Ctrl+G gallery", "#81eeff")
            else:
                if label and label != destination:
                    text.append(label, _LINK)
                    text.append(" ")
                text.append(destination, "#a7c7ff")
        cursor = match.end()
    text.append(line[cursor:], style)


# A small fixed tokenizer avoids loading a plugin by an agent-supplied name.
# Match one line at a time, consuming non-escaped string runs without backtracking.
_TOKEN = re.compile(
    r"""(?P<string>"(?:[^"\\]++|\\.)*+"|'(?:[^'\\]++|\\.)*+')"""
    r"|(?P<number>\b(?:0x[\da-fA-F]+|\d+(?:\.\d+)?)\b)"
    r"|(?P<comment>//|#|--)"
    r"|(?P<word>[a-zA-Z_$][\w$]*+)"
)
_KEYWORDS = frozenset(
    "and as async await break case catch class const continue create def default delete do "
    "else elif end enum except export extends false finally fn for foreach from func function "
    "if import in insert interface into is join let match new not null none of or order pass "
    "private public raise return select static struct switch then this throw true try type "
    "update use var void where while with yield".split()
)
_HASH = {"py", "python", "python3", "sh", "bash", "shell", "zsh", "ps1", "powershell",
         "pwsh", "ruby", "rb", "yaml", "yml", "toml"}


def _code_line(text, line, language):
    if language in {"diff", "patch"} and line.startswith(("+", "-")):
        text.append(line, "#b8ff52" if line[0] == "+" else "#ff91a3")
        return
    offset = len(text)
    text.append(line, "#c6dafd")
    if language in {"text", "plain", "plaintext", "txt"}:
        return
    marker = "#" if language in _HASH else "--" if language == "sql" else "//"
    for token in _TOKEN.finditer(line):
        if len(text.spans) >= _SPANS:
            break
        word = token[0]
        if word == marker:
            text.stylize("italic #a3b2d3", offset + token.start())
            break
        if token["string"]:
            color = "#b8ff90"
        elif token["number"] or word.startswith("$"):
            color = "#ffd46a"
        elif word.lower() in _KEYWORDS:
            color = "bold #d6aaff"
        elif line.startswith("(", token.end()):
            color = "#61e9ff"
        else:
            continue
        text.stylize(color, offset + token.start(), offset + token.end())


@lru_cache(maxsize=48)
def _format(value, graphite=False):
    text = Text(style="#edf1ff", overflow="fold", no_wrap=False)
    if not value.strip():
        return text.append(value)
    fence = language = ""
    first = True
    for line in value.split("\n"):
        marker = _FENCE.match(line)
        if marker:
            delimiter, info = marker.groups()
            if not fence:
                fence = delimiter
                language = info.strip().partition(" ")[0].lower()
                continue
            if delimiter.startswith(fence) and not info.strip():
                fence = language = ""
                continue
        if not first:
            text.append("\n")
        first = False
        if len(text.spans) >= _SPANS:
            text.append(line)
        elif fence:
            _code_line(text, line, language)
        elif heading := _HEADING.match(line):
            color = "#32ffcb" if len(heading[1]) <= 2 else "#c5a4ff"
            _inline(text, line[heading.end():], "bold " + color)
        elif bullet := _LIST.match(line):
            indent, mark = bullet.groups()
            text.append(indent + ("•" if mark in "-+*" else mark) + " ", "bold #81eeff")
            _inline(text, line[bullet.end():])
        else:
            _inline(text, line)
    if graphite:
        text.style = "#e7eaed"
        text.spans = [span._replace(style=_GRAPHITE.get(span.style, span.style)) for span in text.spans]
    return text


def format_message(value: str, *, graphite=False) -> Text:
    """Return a fresh, inert Rich Text instance, safe to append or modify."""
    clean = safe(value[-_LIMIT:])
    return _format(clean, graphite).copy()


def format_plan(value: str, *, graphite=False) -> Text:
    """Count the reported checklist only. Code samples do not represent work."""
    message = format_message(value, graphite=graphite)
    if len(value) > _LIMIT or "… [excerpt]" in value:
        return message
    total = done = 0
    fence = ""
    for line in value.splitlines():
        if marker := _FENCE.match(line):
            delimiter, info = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not info.strip():
                fence = ""
        elif not fence and (task := _CHECK.match(line)):
            total += 1
            done += task[1] != " "
    if not total:
        return message
    bars = int(done * 8 / total)
    progress = Text("━" * bars, style="#a9dfbc")
    progress.append("─" * (8 - bars), style="#666f76")
    progress.append(f"  {done} of {total} checked\n", style="#b6bbc1")
    progress.append_text(message)
    return progress


def format_diff(value: str, *, preview=False) -> Text:
    """Style actual reported changes as inert text and keep compact panes short."""
    lines = safe(value[:_LIMIT]).splitlines()
    add = sum(line.startswith("+") and not line.startswith("+++") for line in lines)
    remove = sum(line.startswith("-") and not line.startswith("---") for line in lines)
    result = Text()
    if add or remove:
        result.append(f"+{add}", style="#a9dfbc")
        result.append(f"  −{remove}", style="#f19f93")
        if len(value) > _LIMIT or "… [excerpt]" in value:
            result.append("  excerpt", style="#a8adb5")
        result.append("\n")
    if preview:
        lines = [line for line in lines if not line.startswith(("index ", "--- ", "+++ ", "@@ "))]
        if add or remove:
            # Never spend a small preview on hunk context alone.
            lines = [line for line in lines if line and not line.startswith(" ")]
    for index, line in enumerate(lines):
        if preview and index == 4:
            result.append("… /diff for changes", style="#a8adb5")
            break
        color = "#c1c6cc"
        if line.startswith(("diff --git ", "@@", "--- ", "+++ ")):
            color = "#a8adb5"
        elif line.startswith("+"):
            color = "#a9dfbc"
        elif line.startswith("-"):
            color = "#f19f93"
        if len(result.spans) >= _SPANS:
            result.append("\n".join(lines[index:]))
            break
        result.append(line + ("\n" if index < len(lines) - 1 else ""), style=color)
    return result
