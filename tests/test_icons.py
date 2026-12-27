"""Check icon resources on any host without the Windows SDK or Xcode."""

import plistlib
import struct
import unittest
from pathlib import Path
from xml.etree import ElementTree


DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
ASSETS = DESKTOP / "assets"


class DesktopIconTests(unittest.TestCase):
    def assert_png(self, data, size):
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack_from(">4sIIBB", data, 12), (b"IHDR", size, size, 8, 6))
        self.assertTrue(data.endswith(b"IEND\xaeB\x60\x82"))

    def test_windows_executable_includes_small_and_hidpi_icons(self):
        project = DESKTOP / "windows" / "CodexDeck.csproj"
        icon = ElementTree.parse(project).findtext(".//ApplicationIcon")
        data = (project.parent / icon.replace("\\", "/")).read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data)
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for index in range(count):
            width, height, bits, length, offset = struct.unpack_from("<BB4xHII", data, 6 + index * 16)
            size = width or 256
            self.assertEqual((height or 256, bits), (size, 32))
            png = data[offset:offset + length]
            self.assert_png(png, size)
            if size == 256:
                self.assertEqual(png, (ASSETS / "deck.png").read_bytes())
            sizes.add(size)
        self.assertTrue({16, 20, 24, 32, 40, 48, 64, 128, 256} <= sizes)

    def test_mac_bundle_includes_standard_and_retina_icons(self):
        plist = plistlib.loads((DESKTOP / "macos" / "Info.plist").read_bytes())
        data = (ASSETS / plist["CFBundleIconFile"]).read_bytes()
        self.assertEqual(struct.unpack_from(">4sI", data), (b"icns", len(data)))
        expected = {
            b"icp4": 16, b"icp5": 32, b"ic07": 128, b"ic08": 256, b"ic09": 512,
            b"ic11": 32, b"ic12": 64, b"ic13": 256, b"ic14": 512, b"ic10": 1024,
        }
        offset = 8
        while offset < len(data):
            kind, size = struct.unpack_from(">4sI", data, offset)
            self.assertGreater(size, 8)
            self.assert_png(data[offset + 8:offset + size], expected.pop(kind))
            offset += size
        self.assertEqual(offset, len(data))
        self.assertFalse(expected)
