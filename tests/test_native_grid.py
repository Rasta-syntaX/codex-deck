"""Exercise the desktop bridge and ensure Deck's UI never needs a browser."""
import argparse
import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import launch
from deck import native
from deck.graphic import Grid


class NativeGridTests(unittest.IsolatedAsyncioTestCase):
    async def test_bootstrap_and_private_state(self):
        grid = Grid(str(ROOT), mode="solo", read_only=True)
        self.addAsyncCleanup(grid.engine.close)
        result = await native.dispatch(grid, b'{"seq":1,"action":"state"}')
        state = result["data"]
        self.assertEqual(len(state["panes"]), 4)
        self.assertEqual(state["layout"], "adaptive")
        self.assertEqual(result["seq"], 1)
        lead = state["panes"][0]
        unchanged = await native.dispatch(grid, json.dumps(dict(seq=2,action="state",version=state["version"])).encode())
        self.assertEqual(unchanged, {"seq":2,"ok":True,"data":None})
        items = [dict(seq=3,action="draft",id=lead["id"],text="Step 1\nStep 2 • 🚀"),dict(seq=4,action="state")]
        source = io.BytesIO(b"".join((json.dumps(item,ensure_ascii=False)+"\n").encode() for item in items))
        reply = io.BytesIO()
        await native.serve(grid,source,reply)
        saved, changed = map(json.loads,reply.getvalue().splitlines())
        self.assertTrue(saved["ok"])
        self.assertEqual(changed["data"]["panes"][0]["draft"], items[0]["text"])

    async def test_no_socket_or_browser(self):
        controller = AsyncMock()
        controller.handle.return_value = {}
        with patch("socket.socket.bind",side_effect=AssertionError()), patch("webbrowser.open",side_effect=AssertionError()):
            await native.serve(controller,io.BytesIO(b'{"seq":3,"action":"state"}\n'),io.BytesIO())
        controller.handle.assert_awaited_once_with({"action":"state"})

    async def test_malformed_invalid_and_oversized_requests(self):
        controller = AsyncMock()
        for line in (b"\xff", b"[]", b"{}", b'{"seq":true,"action":"send"}', b'{"seq":1}'):
            self.assertFalse((await native.dispatch(controller,line))["ok"])
        with patch.object(native,"LIMIT",8):
            await native.serve(controller,io.BytesIO(b'{"seq":2,"action":"send"}\n'),io.BytesIO())
        await native.serve(controller,io.BytesIO(b'{"seq":2,"action":"send"}'),io.BytesIO())
        controller.handle.assert_not_called()

    async def test_action_errors_are_scoped(self):
        controller = AsyncMock()
        controller.handle.side_effect = [ValueError("Wrong pane"), Exception("private fields"), {}]
        sink = io.BytesIO()
        await native.serve(controller,io.BytesIO(b'{"seq":2,"action":"send"}\n'*3),sink)
        first,second,third = map(json.loads,sink.getvalue().splitlines())
        self.assertEqual(first,dict(seq=2,ok=False,error="Wrong pane"))
        self.assertNotIn("private",second["error"])
        self.assertTrue(third["ok"])

    def test_native_command_preserves_permissions_and_project_without_shell(self):
        args = argparse.Namespace(layout="equal",model="a",effort="high",mode="solo",latest=True,
                                  chats=False,session=["one","two"],read_only=True)
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            exe=base/"CodexDeck.exe"
            exe.touch()
            with patch.object(native,"desktop_target",return_value=(base,Path(exe.name))), \
                    patch.object(native.subprocess,"Popen") as start, \
                    patch("webbrowser.open",side_effect=AssertionError()):
                native.launch(base,args)
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0],[str(exe)])
            self.assertFalse(start.call_args.kwargs.get("shell"))
            env=start.call_args.kwargs["env"]
            options=json.loads(env["CODEX_DECK_ARGS"])
            self.assertIn("--read-only",options)
            self.assertEqual(options.count("--session"),2)
            self.assertNotIn("--gui",options)
            self.assertEqual(options[-1],str(base))
            self.assertEqual(Path(env["CODEX_DECK_LAUNCHER"]),ROOT/"bin"/"codex-deck.cjs")

    def test_package_contains_only_native_ui(self):
        files=json.loads((ROOT/"package.json").read_text())["files"]
        for file in ("desktop/windows/CodexDeck.csproj","desktop/macos/build.sh","deck/native.py",
                     "deck/terminal_grid.py","deck/terminal_content.py"):
            self.assertIn(file,files)
        self.assertNotIn("deck/grid_server.py",files)
        self.assertFalse(any(f.startswith("deck/") and f.endswith((".html",".js")) for f in files))
        self.assertTrue(all((ROOT/file).is_file() for file in files if file.startswith("desktop/")))
