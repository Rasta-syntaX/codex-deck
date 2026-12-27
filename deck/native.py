"""Desktop launcher and private UTF-8 line protocol for the native Deck clients."""
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 24 * 1024 * 1024


def desktop_target():
    arch = "arm64" if platform.machine().lower() in {"arm64", "aarch64"} else "x64"
    if sys.platform == "win32":
        home = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        base = home / "Codex Deck" / "Desktop" / __version__ / ("win-" + arch)
        return base, Path("CodexDeck.exe")
    if sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/Codex Deck/Desktop" / __version__ / arch
        return base, Path("Codex Deck.app/Contents/MacOS/CodexDeck")
    raise RuntimeError("The desktop app requires Windows or macOS. Start codex-deck for the terminal.")


def build_client(base, relative):
    """Build into a staging folder. A cancelled build cannot become the launcher."""
    base.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base.parent) as tmp:
        stage = Path(tmp) / "app"
        stage.mkdir()
        if sys.platform == "win32":
            dotnet = shutil.which("dotnet.exe", path=os.environ.get("PATH", ""))
            if not dotnet:
                raise RuntimeError("Install the .NET 8 SDK for the first desktop build. Terminal mode is ready.")
            arch = base.name.split("-")[-1]
            command = [dotnet, "publish", str(ROOT / "desktop/windows/CodexDeck.csproj"),
                       "-c", "Release", "-r", base.name, "-p:Platform=" + arch, "--self-contained",
                       "--artifacts-path", str(Path(tmp) / "build"), "-o", str(stage), "--nologo"]
        else:
            command = ["/bin/bash", str(ROOT / "desktop/macos/build.sh"), str(stage)]
        print("Building the native app for this device. This is only needed once per version.", flush=True)
        result = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL)
        if result.returncode or not (stage / relative).is_file():
            tool = ".NET 8 SDK and NuGet access" if sys.platform == "win32" else "Xcode 15+ command line tools"
            raise RuntimeError(f"Desktop build failed. Check {tool}. Run codex-deck for the terminal.")
        if not (base / relative).is_file():
            stage.rename(base)


def launch(project, args):
    base, relative = desktop_target()
    exe = base / relative
    node = os.environ.get("CODEX_DECK_NODE") or shutil.which("node")
    if not node or not Path(node).is_absolute():
        raise RuntimeError("Launch with codex-deck --gui using Node.js 22 or newer.")
    if not exe.is_file():
        build_client(base, relative)
    options = ["--mode", args.mode, "--effort", args.effort]
    if args.layout:
        options += ["--layout", args.layout]
    if args.model:
        options += ["--model", args.model]
    for session in args.session:
        options += ["--session", session]
    for flag in ("read_only", "latest", "chats"):
        if getattr(args, flag):
            options.append("--" + flag.replace("_", "-"))
    options.append(str(project))
    env = dict(os.environ, CODEX_DECK_NODE=node, CODEX_DECK_LAUNCHER=str(ROOT / "bin/codex-deck.cjs"),
               CODEX_DECK_ARGS=json.dumps(options))
    subprocess.Popen([str(exe)], cwd=project, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                     creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)


async def dispatch(controller, line):
    seq = None
    try:
        request = json.loads(line.decode("utf-8"))
        if (not isinstance(request, dict) or type(request.get("seq")) is not int
                or not isinstance(request.get("action"), str)):
            raise ValueError
        seq = request.pop("seq")
    except (ValueError, RecursionError):
        return {"seq": None, "ok": False, "error": "Invalid request."}
    try:
        return {"seq": seq, "ok": True, "data": await controller.handle(request)}
    except (ValueError, RuntimeError) as exc:
        return {"seq": seq, "ok": False, "error": str(exc)}
    except Exception:
        return {"seq": seq, "ok": False, "error": "Deck could not complete that action."}


async def serve(controller, source=None, sink=None):
    """Only the owning desktop process holds the pipes. Never listen on a socket."""
    source = source or sys.stdin.buffer
    sink = sink or sys.stdout.buffer
    while line := await asyncio.to_thread(source.readline, LIMIT + 1):
        if len(line) > LIMIT or not line.endswith(b"\n"):
            return
        result = await dispatch(controller, line)
        try:
            data = json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        except (ValueError, TypeError, RecursionError):
            data = json.dumps({"seq": result["seq"], "ok": False, "error": "Invalid result."})
        try:
            await asyncio.to_thread(sink.write, (data + "\n").encode("ascii"))
            await asyncio.to_thread(sink.flush)
        except (BrokenPipeError, OSError):
            return
