"""Bounded, public transcript pages for the graphical grid."""

import json
import re
from hashlib import blake2s

from .model import normalize_item, safe


_PAGE_BYTES = 96 * 1024
_PAGE_ITEMS = 80
_MAX_TEXT = 16_000
_KINDS = {
    "userMessage": "user", "agentMessage": "agent", "reasoning": "summary",
    "plan": "plan", "note": "note", "error": "error", "handoff": "team",
    "collabAgentToolCall": "team", "subAgentActivity": "team", "webSearch": "search",
    "fileChange": "diff", "turnDiff": "diff", "commandExecution": "command",
    "mcpToolCall": "tool", "dynamicToolCall": "tool", "imageView": "media",
    "imageGeneration": "media", "browserImages": "media",
}
_STATUS = {
    "inProgress": "Running", "completed": "Completed", "failed": "Failed",
    "declined": "Declined", "cancelled": "Cancelled", "interrupted": "Stopped",
}
_TASKS = [
    (re.compile(r"\b(?:pytest|unittest|vitest|jest|tests?|test:unit)\b", re.I), "Tests"),
    (re.compile(r"\bdeploy(?:ment)?\b", re.I), "Deploy"),
    (re.compile(r"\b(?:build|compile|assembleRelease)\b", re.I), "Build"),
]
# Display hygiene, not a guarantee that arbitrary user-supplied text is secret-free.
_BINARY = re.compile(r"data:[\w.+/-]+(?:;[^,\s]{0,100})?;base64,[A-Za-z0-9+/=]*|[A-Za-z0-9+/=_-]{512,}", re.I)
_SECRETS = re.compile(
    r"""(?i)(?:\b(?:authorization|proxy-authorization|cookie|set-cookie)["']?\s*[:=]\s*[^\n]+"""
    r"""|\b(?:[\w-]{0,64}?(?:api[_-]?key|token|secret|password)|passwd)["']?\s*[:=]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+)"""
    r"""|\b(?:bearer\s+|sk-|gh[pousr]_|github_pat_|npm_)[A-Za-z0-9/+_.=\-]{12,}"""
    r"""|://[^/\s:]+:[^/\s@]+@)"""
)
_CONTROL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\u202a-\u202e\u2066-\u2069]")


def _clean(value, limit=_MAX_TEXT):
    if not isinstance(value, str):
        return ""
    text = safe(_CONTROL.sub("", value[:limit + 1]))
    text = _SECRETS.sub("[redacted]", _BINARY.sub("[binary omitted]", text))
    if len(text) > limit or len(value) > limit:
        text = text[:limit].rstrip() + "\n… [excerpt]"
    return text.strip()


def _key(value):
    # IDs belong to the runtime. A display cursor must not expose them to the page.
    return blake2s(str(value).encode("utf-8", "replace"), digest_size=12).hexdigest()


def _project(item):
    kind = _KINDS.get(item.get("type"))
    if not kind:
        return None
    fields = {}
    status = _STATUS.get(item.get("status"))
    if kind == "command":
        command = _clean(item.get("command"), 2048)
        code = item.get("exitCode")
        if type(code) is int:
            fields["exit"] = code
            if code != 0:
                status = "Failed"
        label = next((name for pat, name in _TASKS if pat.search(command)), "Command")
        output = item.get("aggregatedOutput")
        if isinstance(output, str) and len(output) > 8000:
            output = "… [last output]\n" + output[-8000:]
        body = "\n".join(filter(None, [command, _clean(output)]))
    elif kind == "diff":
        label = "Changes"
        if item.get("type") == "turnDiff":
            body = _clean(item.get("diff"))
        else:
            lines, files = [], []
            for change in (item.get("changes") or [])[:32]:
                if isinstance(change, dict):
                    path = _clean(change.get("path"), 256)
                    if path:
                        files.append(path)
                        lines.append(path)
                    lines.append(_clean(change.get("diff")))
            fields["files"] = files
            body = _clean("\n".join(lines))
    elif kind == "tool":
        # Do not serialize the raw call, its arguments or its result object.
        label = "Tool"
        body = " / ".join(filter(None, [_clean(item.get(key), 120) for key in ("server", "tool")]))
        result = item.get("result")
        if isinstance(result, dict):
            for part in (result.get("content") or [])[:8]:
                if isinstance(part, dict) and part.get("type") == "text":
                    body += "\n" + _clean(part.get("text"), 4096)
        body = _clean(body)
    elif kind == "media":
        label = "Image"
        body = "Image generation failed" if item.get("failure") or status == "Failed" else (
            "Generating image…" if status == "Running" else "Image in conversation"
        )
    else:
        # The terminal normalizer already handles public reasoning summaries,
        # question cards, structured replies, team events and attachment labels.
        label, body = normalize_item(item, "full")
        label = _clean(label, 60)
        body = _clean(body)
        if kind == "note":
            kind = {"You": "user", "ChatGPT": "agent"}.get(label, kind)
    if not body:
        return None
    if status:
        fields["status"] = status
    return {"kind": kind, "label": label, "text": body, **fields}


def page_for(pane, before=None):
    """Newest visible rows before a cursor, returned in reading order."""
    rows, remaining = [], _PAGE_BYTES - 64
    found = before is None
    more = bool(pane.cursor)
    for key in reversed(pane.items):
        cursor = _key(key)
        if not found:
            found = cursor == before
            continue
        try:
            item = _project(pane.items[key])
        except (KeyError, ValueError, AttributeError, TypeError):
            # A malformed historical item should not take every agent offline.
            continue
        if not item:
            continue
        item["key"] = cursor
        size = len(json.dumps(item)) + 2
        if not rows and size > remaining:
            # Ensure even a single row composed entirely of Unicode escapes fits.
            item.pop("files", None)
            item["text"] = item["text"][:7000] + "\n… [excerpt]"
            size = len(json.dumps(item)) + 2
        if size > remaining or len(rows) >= _PAGE_ITEMS:
            more = True
            break
        remaining -= size
        rows.append(item)
    if not found:
        raise ValueError("This history page changed. Reopen History to refresh.")
    return {"items": rows[::-1], "more": more}


def items_for(pane):
    return page_for(pane)["items"]
