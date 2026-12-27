"""jm2pdf 单元测试（不依赖网络）。"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from PIL import Image
import pikepdf

from jm2pdf.converter import (
    collect_local_images,
    convert_images_to_pdf,
    natural_sort_key,
    prepare_image_bytes,
)
from jm2pdf.main import build_option, main, resolve_output_path


def _make_image(path: Path, size, color, fmt=None, mode="RGB", **save_kwargs) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new(mode, size, color)
    img.save(path, format=fmt, **save_kwargs)
    return path


class ConverterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_natural_sort_key(self) -> None:
        names = ["10.webp", "2.webp", "1.webp", "第10话/1.webp", "第2话/1.webp"]
        self.assertEqual(
            sorted(names, key=natural_sort_key),
            ["1.webp", "2.webp", "10.webp", "第2话/1.webp", "第10话/1.webp"],
        )

    def test_collect_local_images_recursive_and_sorted(self) -> None:
        folder = self.root / "book"
        _make_image(folder / "ch10" / "1.webp", (20, 20), "red")
        _make_image(folder / "ch2" / "10.png", (20, 20), "red")
        _make_image(folder / "ch2" / "2.jpg", (20, 20), "red")
        (folder / "ch2" / "notes.txt").write_text("not an image", encoding="utf-8")
        (folder / ".hidden").mkdir()
        _make_image(folder / ".hidden" / "1.webp", (20, 20), "red")

        images = collect_local_images(folder)
        self.assertEqual(
            [p.relative_to(folder).as_posix() for p in images],
            ["ch2/2.jpg", "ch2/10.png", "ch10/1.webp"],
        )

    def test_webp_alpha_flattened_and_pdf_page_size(self) -> None:
        folder = self.root / "img"
        _make_image(folder / "1.webp", (120, 80), (255, 0, 0, 128), mode="RGBA")
        pdf_path = self.root / "out" / "alpha.pdf"

        result = convert_images_to_pdf([folder / "1.webp"], pdf_path, quality=90, title="测试标题")

        self.assertEqual(result.pages, 1)
        self.assertEqual(result.skipped, [])
        self.assertTrue(pdf_path.is_file())

        with pikepdf.open(pdf_path) as pdf:
            self.assertEqual(len(pdf.pages), 1)
            self.assertEqual([float(x) for x in pdf.pages[0].MediaBox], [0, 0, 120, 80])
            self.assertEqual(str(pdf.docinfo.get("/Title")), "测试标题")
            page_image = next(iter(pdf.pages[0].get_images().values()))
            self.assertEqual(str(page_image.get("/Filter")), "/DCTDecode")

        # 透明区域应合成到白底，而不是变黑
        rgb = Image.open(io.BytesIO(prepare_image_bytes(folder / "1.webp", 95))).convert("RGB")
        self.assertGreater(rgb.getpixel((60, 40))[1], 100)  # 半透明红色叠白底 -> 绿色通道变大

    def test_mixed_formats_order_and_corrupt_skip(self) -> None:
        folder = self.root / "mixed"
        _make_image(folder / "a" / "10.png", (100, 50), "blue")
        _make_image(folder / "a" / "2.jpg", (80, 60), "green")
        _make_image(folder / "b" / "1.webp", (90, 70), (0, 255, 0, 255), mode="RGBA")
        (folder / "b" / "broken.png").write_bytes(b"not an image")

        images = collect_local_images(folder)
        self.assertEqual(
            [p.relative_to(folder).as_posix() for p in images],
            ["a/2.jpg", "a/10.png", "b/1.webp", "b/broken.png"],
        )

        pdf_path = self.root / "mixed.pdf"
        result = convert_images_to_pdf(images, pdf_path, quality=92)
        self.assertEqual(result.pages, 3)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0][0].name, "broken.png")

        with pikepdf.open(pdf_path) as pdf:
            boxes = [[float(x) for x in page.MediaBox] for page in pdf.pages]
        self.assertEqual(
            boxes,
            [[0, 0, 80, 60], [0, 0, 100, 50], [0, 0, 90, 70]],
        )

    def test_jpeg_passthrough_and_cmyk_conversion(self) -> None:
        rgb_jpg = _make_image(self.root / "plain.jpg", (60, 40), "orange")
        self.assertEqual(prepare_image_bytes(rgb_jpg, 92), rgb_jpg.read_bytes())

        cmyk_jpg = _make_image(self.root / "cmyk.jpg", (60, 40), (0, 0, 0, 0), mode="CMYK")
        converted = Image.open(io.BytesIO(prepare_image_bytes(cmyk_jpg, 92)))
        self.assertEqual(converted.format, "JPEG")
        self.assertEqual(converted.mode, "RGB")

    def test_cli_local_directory(self) -> None:
        folder = self.root / "comic"
        _make_image(folder / "1.webp", (50, 70), "red")
        _make_image(folder / "2.webp", (55, 75), "green")

        out_file = self.root / "cli.pdf"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main([str(folder), "-o", str(out_file)])
        self.assertEqual(code, 0)
        with pikepdf.open(out_file) as pdf:
            self.assertEqual(len(pdf.pages), 2)

        out_dir = self.root / "outputs"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main([str(folder), "-o", str(out_dir)])
        self.assertEqual(code, 0)
        self.assertTrue((out_dir / "comic.pdf").is_file())

    def test_resolve_output_path(self) -> None:
        self.assertEqual(resolve_output_path(None, "123").name, "123.pdf")
        self.assertEqual(resolve_output_path(str(self.root / "a.pdf"), "123"), self.root / "a.pdf")
        self.assertEqual(resolve_output_path(str(self.root / "dir"), "123"), self.root / "dir" / "123.pdf")

    def test_build_option_overrides_dir_rule(self) -> None:
        work = self.root / "cache" / "350333"
        option = build_option(work)

        self.assertEqual(option.dir_rule.rule_dsl, "Bd / Pid")
        self.assertEqual(option.dir_rule.base_dir, os.path.abspath(work))
        self.assertNotIn("after_album", option.plugins)
        self.assertNotIn("after_photo", option.plugins)


if __name__ == "__main__":
    unittest.main()