"""图片转 PDF 的核心实现（基于 Pillow + img2pdf）。

设计要点：
- WebP / PNG / GIF 等格式统一解码后用 Pillow 转成高质量 JPEG（4:4:4，无色度抽样）；
- JPEG 原图（RGB / L，且无需旋转）直接原样嵌入 PDF，不二次压缩；
- 使用 img2pdf 直接写入 JPEG 流（DCTDecode），避免 ReportLab 的 ASCII85 编码使文件膨胀约 25%；
- 写入时先落临时文件再原子替换，避免中途失败留下损坏的 PDF。
"""

from __future__ import annotations

import io
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

IMAGE_SUFFIXES = frozenset({
    ".webp", ".jpg", ".jpeg", ".jfif", ".png", ".gif",
    ".bmp", ".tif", ".tiff", ".avif",
})

_EXIF_ORIENTATION = 0x0112


@dataclass
class PdfResult:
    """一次 PDF 转换的结果。"""

    path: Path
    pages: int
    size: int
    elapsed: float
    skipped: list[tuple[Path, str]] = field(default_factory=list)


def natural_sort_key(value: object) -> tuple:
    """自然排序键：把字符串中的数字段按数值比较，保证 2 < 10。"""
    parts = re.split(r"(\d+)", str(value).lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p)


def collect_local_images(folder: Path) -> list[Path]:
    """递归收集目录内的图片文件，并按相对路径的自然顺序排序。"""
    folder = Path(folder)
    images: list[Path] = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(folder)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if path.suffix.lower() in IMAGE_SUFFIXES:
            images.append(path)
    images.sort(key=lambda p: natural_sort_key(p.relative_to(folder).as_posix()))
    return images


def _needs_alpha_flatten(img) -> bool:
    if img.mode in ("RGBA", "LA", "PA", "RGBa", "La"):
        return True
    return img.mode == "P" and "transparency" in img.info


def _flatten_on_white(img):
    """统一转换成可保存为 JPEG 的 RGB / L 图像，透明区域合成到白底。"""
    from PIL import Image

    if _needs_alpha_flatten(img):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if img.mode in ("RGB", "L"):
        return img
    if img.mode == "1":
        return img.convert("L")
    try:
        return img.convert("RGB")
    except Exception:
        return img.convert("L")


def prepare_image_bytes(path: Path, quality: int = 92) -> bytes:
    """把任意受支持格式的图片转换成可嵌入 PDF 的 JPEG 字节流。"""
    from PIL import Image, ImageOps

    path = Path(path)
    with Image.open(path) as img:
        fmt = (img.format or "").upper()
        try:
            orientation = img.getexif().get(_EXIF_ORIENTATION)
        except Exception:
            orientation = None

        # 本来就是 RGB/L 的 JPEG 且不需要旋转：直接复用原始字节，零损失、零重编码
        if fmt == "JPEG" and img.mode in ("RGB", "L") and orientation in (None, 1):
            return path.read_bytes()

        if orientation not in (None, 1):
            img = ImageOps.exif_transpose(img)

        # 动图（GIF / 动态 WebP）只取第一帧
        try:
            img.seek(0)
        except Exception:
            pass
        img.load()

        out = _flatten_on_white(img)
        save_kwargs: dict = {"quality": quality}
        if out.mode == "RGB":
            # 4:4:4 不做色度抽样，漫画文字和线条更清晰
            save_kwargs["subsampling"] = 0
        buf = io.BytesIO()
        out.save(buf, format="JPEG", **save_kwargs)
        return buf.getvalue()


def convert_images_to_pdf(
    image_paths: Sequence[Path],
    output_path: Path,
    *,
    quality: int = 92,
    title: Optional[str] = None,
    author: Optional[str] = None,
    progress: Optional[Callable[[int, int, Path], None]] = None,
) -> PdfResult:
    """按给定顺序把图片合并为一份 PDF（页面尺寸等于像素尺寸，1 px = 1 pt）。"""
    import img2pdf

    started = time.perf_counter()
    output_path = Path(output_path)
    total = len(image_paths)
    blobs: list[bytes] = []
    skipped: list[tuple[Path, str]] = []

    for index, raw_path in enumerate(image_paths, 1):
        path = Path(raw_path)
        try:
            blobs.append(prepare_image_bytes(path, quality))
        except Exception as exc:  # 损坏 / 非图片文件跳过，不中断整本转换
            skipped.append((path, str(exc)))
        if progress is not None:
            progress(index, total, path)

    if not blobs:
        raise RuntimeError("没有可转换的图片")

    metadata: dict = {
        "title": title or output_path.stem,
        "creator": "jm2pdf",
        "producer": "jm2pdf",
    }
    if author:
        metadata["author"] = author

    pdf_bytes = img2pdf.convert(
        blobs,
        # 固定 72 DPI：1 像素 = 1 pt，保持与原图完全一致的页面尺寸与比例
        layout_fun=img2pdf.get_fixed_dpi_layout_fun((72, 72)),
        **metadata,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=output_path.name + ".", suffix=".tmp", dir=str(output_path.parent)
    )
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(pdf_bytes)
        os.replace(tmp_name, output_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    return PdfResult(
        path=output_path,
        pages=len(blobs),
        size=len(pdf_bytes),
        elapsed=time.perf_counter() - started,
        skipped=skipped,
    )