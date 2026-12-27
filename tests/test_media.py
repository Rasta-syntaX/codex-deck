"""Image extraction, format boundaries and real npm decoder smoke tests."""

import asyncio
import base64
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

from deck import media


def png(width, height, rows):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


# Upper half is red/green and lower half blue/white.
SAMPLE = png(2, 2, bytes.fromhex("00 ff0000 00ff00 00 0000ff ffffff"))
BASE64 = base64.b64encode(SAMPLE).decode("ascii")
DATA_URL = "data:image/png;base64," + BASE64


def sixel_pixels(frame, width, height):
    """Read the actual painted dots, including six-row bands and run lengths."""
    header = f'\x1bPq"1;1;{width};{height}'
    if not frame.startswith(header) or not frame.endswith("\x1b\\"):
        raise ValueError("Wrong dimensions or delimiters")
    body = frame[len(header):-2]
    definition = r"#(\d+);2;(\d+);(\d+);(\d+)"
    palette = {
        slot: tuple(round(int(channel) * 255 / 100) for channel in channels)
        for slot, *channels in re.findall(definition, body)
    }
    pixels = [None] * (width * height)
    for band, line in enumerate(re.sub(definition, "", body).split("-")):
        for plane in line.split("$"):
            if not plane:
                continue
            slot, dots = re.fullmatch(r"#(\d+)([!-~]+)", plane).groups()
            dots = re.sub(r"!(\d+)([?-~])", lambda m: m[2] * int(m[1]), dots)
            if len(dots) > width:
                raise ValueError("Plane extends beyond frame")
            for x, mask in enumerate(dots):
                for dy in range(6):
                    if (ord(mask) - 63) & (1 << dy):
                        pixels[(band * 6 + dy) * width + x] = palette[slot]
    return pixels


class MediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.project = self.base / "space & tools"
        self.project.mkdir()
        self.cache = self.base / "data"
        self.image = self.project / "a b.png"
        self.image.write_bytes(SAMPLE)

    def collect(self, item):
        return media.collect(item, self.project, self.cache)

    def write_pixels(self, width, height, pixels):
        rows = b"".join(
            b"\0" + b"".join(map(bytes, pixels[i:i + width]))
            for i in range(0, len(pixels), width)
        )
        self.image.write_bytes(png(width, height, rows))

    def test_live_saved_and_tool_images_share_content_cache(self):
        items = [
            {"type": "imageGeneration", "result": BASE64},
            {"type": "imageGeneration", "savedPath": "gone.png", "result": BASE64},
            {"type": "mcpToolCall", "result": {"content": [{"type": "image", "data": BASE64}]}},
            {"type": "dynamicToolCall", "contentItems": [{"type": "inputImage", "imageUrl": DATA_URL}]},
            {"type": "userMessage", "content": [{"type": "image", "url": DATA_URL}]},
            {"type": "agentMessage", "text": f"![Home]({DATA_URL})"},
            {"type": "note", "images": [DATA_URL, DATA_URL]},
        ]
        pictures = []
        for item in items:
            with self.subTest(item=item["type"]):
                picture, = self.collect(item)
                pictures.append(picture)
                self.assertEqual(media.read_image(picture.path), SAMPLE)
        self.assertEqual(len({p.path for p in pictures}), 1)
        self.assertEqual(len(list((self.cache / "media").iterdir())), 1)
        self.assertEqual(pictures[-2].title, "Home")
        self.assertEqual(pictures[-1].source, "Browser")

    def test_local_images_saved_path_and_generated_folder(self):
        for item in [
            {"type": "imageGeneration", "savedPath": str(self.image), "result": BASE64},
            {"type": "imageView", "path": str(self.image)},
            {"type": "agentMessage", "text": '![Logo](a%20b.png "Label")'},
            {"type": "userMessage", "content": [{"type": "localImage", "path": "a b.png"}]},
        ]:
            with self.subTest(kind=item["type"]):
                picture, = self.collect(item)
                self.assertEqual(picture.path, str(self.image))
                self.assertEqual(media.collect(item | {"result": ""}, None, self.cache), [])
        codex = self.base / "codex"
        target = codex / "generated_images" / "thread" / "diagram.png"
        target.parent.mkdir(parents=True)
        target.write_bytes(SAMPLE)
        with patch.dict(os.environ, {"CODEX_HOME": str(codex)}):
            picture, = self.collect({"type": "imageView", "path": str(target)})
            self.assertEqual(picture.path, str(target))
        duplicate = self.project / "Screenshot (2).png"
        duplicate.write_bytes(SAMPLE)
        picture, = self.collect({"type": "agentMessage", "text": "![Alt](Screenshot (2).png)"})
        self.assertEqual(picture.path, str(duplicate))
        self.assertFalse(self.cache.exists())

    def test_never_read_outside_workspace_or_fetch_urls(self):
        outside = self.base / "private.png"
        outside.write_bytes(SAMPLE)
        blocked = [
            "../private.png",
            str(outside),
            "https://example.org/p.png",
            r"\\server\share\image.png",
            "file:///Users/me/image.png",
            "drive.png:stream.png",
            r"\\?\UNC\server\share\file.png",
            "not.png\x00",
            "photo.html",
        ]
        with patch.object(media, "read_image") as read:
            for name in blocked:
                self.assertEqual(self.collect({"type": "imageView", "path": name}), [])
            read.assert_not_called()
        with patch.object(media, "_link", return_value=True):
            self.assertEqual(self.collect({"type": "imageView", "path": str(self.image)}), [])
        self.assertFalse(self.cache.exists())

    def test_ignore_nonimage_private_malformed_and_oversize_items(self):
        huge = png(10_000, 10_000, b"")
        self.assertIsNone(media.image_type(huge))
        self.assertIsNone(media.cached_image("data:image/jpeg;base64," + BASE64, self.cache))
        self.assertIsNone(media.cached_image("data:image/svg+xml;base64," + BASE64, self.cache))
        for item in [
            {"type": "reasoning", "text": "![private](a b.png)", "images": [DATA_URL]},
            {"type": "imageGeneration", "fileId": "not-a-local-path"},
            {"type": "imageGeneration", "result": "invalid"},
            {"type": "mcpToolCall", "result": {"content": [None, {}, {"type": "text"}]}},
            {"type": "dynamicToolCall", "contentItems": {"type": "image"}},
            {"type": "userMessage", "content": [False]},
            {"type": "agentMessage", "text": "![remote](https://image.test/file.png)"},
            {"type": "note", "images": [None, {"dataUrl": "invalid"}]},
        ]:
            self.assertEqual(self.collect(item), [])
        self.assertFalse(self.cache.exists())

    def test_gif_webp_identification_and_no_control_codes_in_fallback(self):
        raw_gif = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
        raw_webp = base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")
        self.assertEqual(media.image_type(raw_gif), "gif")
        self.assertEqual(media.image_type(raw_webp), "webp")
        self.image.write_bytes(b"\x1b]52;\x07")
        self.assertFalse(self.collect({"type": "imageView", "path": str(self.image)}))
        self.assertIn("Preview unavailable", media.preview(self.image, 20, 4).plain)
        self.assertEqual(media.sixel(self.image, 30, 20), "")

    def test_runtime_file_ids_are_read_from_the_originating_turn_only(self):
        server = AsyncMock()
        server.call.return_value = {"result": BASE64}
        generated = {"type": "imageGeneration", "id": "item", "fileId": "private"}

        def load(item, root):
            return asyncio.run(media.collect_live(item, root, self.cache, server, "thread", "turn"))

        self.assertFalse(load(generated, None))
        self.assertFalse(load(generated | {"status": "inProgress"}, self.project))
        server.call.assert_not_awaited()
        image, = load(generated, self.project)
        self.assertEqual(media.read_image(image.path), SAMPLE)
        server.call.assert_awaited_once_with(
            "thread/images/read",
            {"threadId": "thread", "turnId": "turn", "itemId": "item", "index": 0},
            timeout=6,
        )
        user = {"type": "userMessage", "id": "in", "content": [
            {"type": "text", "text": "look"}, {"type": "image", "fileId": "img"}
        ]}
        server.call.return_value = {"url": DATA_URL}
        image, = load(user, self.project)
        self.assertEqual(server.call.await_args.args[1]["index"], 1)
        self.assertEqual(image.source, "You")
        server.call.side_effect = RuntimeError("Unsupported method")
        self.assertFalse(load(user, self.project))

    def test_real_truecolor_sample_pan_zoom_and_native_sixel(self):
        thumb = media.preview(self.image, 2, 1)
        self.assertEqual(thumb.plain, "▀▀")
        first = thumb.spans[0].style
        self.assertEqual(first.color.triplet, (255, 0, 0))
        self.assertEqual(first.bgcolor.triplet, (0, 0, 255))
        right = media.preview(self.image, 2, 1, zoom=2, pan_x=1, pan_y=0)
        self.assertEqual(right.spans[0].style.color.triplet, (0, 255, 0))
        body = media.sixel(self.image, 2, 2)
        self.assertRegex(body, r'^\x1bPq"1;1;2;2[ -~]+\x1b\\$')
        self.assertIn("#180;2;100;0;0", body)
        self.assertIn("#5;2;0;0;100", body)
        self.assertIn("$#180@", body)
        self.assertIn("$#5A", body)
        self.assertIn("$#30?@", body)
        self.assertIn("$#215?A", body)
        # Same name, new contents should invalidate earlier pixel samples.
        self.image.write_bytes(png(1, 1, b"\x00\x00\x00\x00"))
        self.assertEqual(media.preview(self.image, 2, 1).spans[0].style.color.triplet, (0, 0, 0))

    def test_sixel_preserves_fine_shades_and_edges_across_bands(self):
        # Subtle shading with a contrasting, single-pixel diagonal.
        pixels = [
            (250, 230, 180) if x == y else (31 + x * 3, 70 + x * 3, 95 + x * 3)
            for y in range(13) for x in range(48)
        ]
        self.write_pixels(48, 13, pixels)
        frame = media.sixel(self.image, 48, 30)
        rendered = sixel_pixels(frame, 48, 13)
        # SIXEL uses integer percentages, accurate to within two 8-bit values.
        errors = (abs(a - b) for p, q in zip(pixels, rendered) for a, b in zip(p, q))
        self.assertLessEqual(max(errors), 2)

    def test_sixel_adapts_to_many_colors_and_reuses_unchanged_frames(self):
        pixels = [(30 + x, 90 + y, 120 + x + y) for y in range(32) for x in range(96)]
        self.write_pixels(96, 32, pixels)
        frame = media.sixel(self.image, 96, 32)
        rendered = sixel_pixels(frame, 96, 32)
        self.assertTrue(64 <= len(set(rendered)) <= 256)
        errors = (abs(a - b) for p, q in zip(pixels, rendered) for a, b in zip(p, q))
        self.assertLess(sum(errors) / (3 * len(pixels)), 4)
        with patch.object(media, "_node", side_effect=FileNotFoundError):
            self.assertEqual(media.sixel(self.image, 96, 32), frame)
        self.image.write_bytes(SAMPLE)
        self.assertNotEqual(media.sixel(self.image, 96, 32), frame)

    def test_sixel_respects_raster_bounds_pan_and_compression(self):
        for bounds in [(0, 10), (10, 0), (-1, -1)]:
            self.assertEqual(media.sixel(self.image, *bounds), "")
        frame = media.sixel(self.image, 81, 17, zoom=8, pan_x=1, pan_y=0)
        # At 8x the scaled frame is 136 pixels wide. The rightmost 81
        # contain the last 13 red columns followed by all 68 green columns.
        row = [(255, 0, 0)] * 13 + [(0, 255, 0)] * 68
        self.assertTrue(sixel_pixels(frame, 81, 17) == row * 17)
        large = media.sixel(self.image, 9000, 1200, zoom=8, pan_x=1, pan_y=0)
        self.assertTrue(large.startswith('\x1bPq"1;1;1200;900'))
        self.assertLess(len(large), 4096)

    def test_sixel_rejects_control_sequences_or_oversized_worker_output(self):
        with patch.object(media.subprocess, "run") as worker:
            for output in [
                b"\x00\x01\x00\x01#1@\x1b]52;c;bad\a",
                b'\x00\x01\x00\x01"1;1;200;200#1@',
                b"\x00\x03\x00\x02#1@",
            ]:
                worker.return_value.stdout = output
                self.assertEqual(media.sixel(self.image, 2, 2), "")

    def test_jpeg_browser_capture_and_decoder_failure(self):
        data = subprocess.check_output(
            ["node", "-e", (
                "process.stdout.write(require('jpeg-js').encode({"
                "width:1,height:1,data:Buffer.from([255,0,0,255])}).data)"
            )],
            cwd=ROOT,
        )
        self.assertEqual(media.image_type(data), "jpg")
        item = {"images": ["data:image/jpeg;base64," + base64.b64encode(data).decode()]}
        picture, = media.collect(item, None, self.cache)
        self.assertGreater(media.preview(picture.path, 1, 1).spans[0].style.color.triplet.red, 240)
        pixel, = sixel_pixels(media.sixel(picture.path, 1, 1), 1, 1)
        self.assertGreater(pixel[0], 240)
        with patch.object(media, "_node", side_effect=FileNotFoundError):
            self.assertIn("Preview unavailable", media.preview(picture.path, 4, 2).plain)


if __name__ == "__main__":
    unittest.main()
