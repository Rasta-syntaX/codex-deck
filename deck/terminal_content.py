"""Transcript previews and explicit clipboard actions for the terminal grid."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from .grid_content import _project, page_for
from .model import compact, normalize_item, safe
from .rpc import process_options


def _native_copy(text):
    """Use standard input, never command interpolation or a temporary file."""
    if sys.platform == "win32":
        shell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if not shell.is_absolute():
            raise OSError("No system PowerShell available.")
        script = (
            "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Windows.Forms; "
            "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false); "
            "[Windows.Forms.Clipboard]::SetText([Console]::In.ReadToEnd())"
        )
        command = [str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command", script]
    elif sys.platform == "darwin":
        command = ["/usr/bin/pbcopy"]
    else:
        raise OSError("Use terminal clipboard.")
    subprocess.run(command, input=text.encode("utf-8"), check=True, timeout=6,
                   capture_output=True, **process_options())


def copy_text(app, text):
    """Request a single copy without blocking the event loop or sending input."""
    if not text:
        app.notice("No result to copy.")
        return
    if getattr(app, "_copying_text", False):
        app.notice("Finish copying the previous result first.")
        return

    async def transfer():
        try:
            await asyncio.to_thread(_native_copy, text)
        except (OSError, subprocess.SubprocessError):
            app.copy_to_clipboard(text)
            app.notice("Sent to terminal clipboard. Support depends on your terminal.")
        else:
            app.notice("Result copied.")
        finally:
            app._copying_text = False

    app._copying_text = True
    app.engine.schedule(transfer())


def latest_result(pane, history):
    rows = (history if history is not None else page_for(pane))["items"]
    for row in reversed(rows):
        if row["kind"] in {"agent", "command", "tool", "diff", "error", "plan", "search"}:
            return row["text"]
    return ""


def _row(item, display):
    kind = item.get("type")
    if kind in {"fileChange", "turnDiff", "commandExecution", "mcpToolCall", "dynamicToolCall"}:
        if display == "quiet":
            return None
        if display == "compact":
            # Avoid repeatedly scanning large tool payloads on every streamed delta.
            if kind in {"mcpToolCall", "dynamicToolCall"}:
                item = {**item, "result": None}
            elif (kind == "commandExecution" and item.get("status") not in {"failed", "declined"}
                  and item.get("exitCode") in (None, 0) and item.get("command")):
                item = {**item, "aggregatedOutput": None}
        result = _project(item)
        if result and display == "compact":
            if result["kind"] == "command" and result.get("status") not in {"Failed", "Declined"}:
                result["text"] = compact(result["text"].split("\n", 1)[0], 155)
            elif result["kind"] == "tool":
                result["text"] = result["text"].split("\n", 1)[0]
        return result
    label, value = normalize_item(item, display)
    value = safe(value).strip()
    if kind == "plan" and len(value) > 16000:
        value = value[:15985] + "\n… [excerpt]"
    return {"kind": kind, "label": label, "text": value[-16000:]}


def transcript_rows(pane, display, *, summary=False, history=None):
    """Keep existing terminal output modes. Explicit History uses the GUI's pages."""
    if history is not None:
        return history["items"]
    rows, budget = [], 55_000
    for item in reversed(pane.items.values()):
        try:
            row = _row(item, display)
        except (AttributeError, ValueError, KeyError, TypeError):
            continue
        if not row or not row["text"]:
            continue
        if summary:
            row["text"] = compact(row["text"], 260)
            return [row]
        rows.append(row)
        budget -= len(row["text"])
        if budget <= 0 or len(rows) >= 380:
            break
    return reversed(rows)
