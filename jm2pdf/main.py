"""jm2pdf 命令行入口：下载 JMComic 漫画并合并为 PDF。"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from . import __version__
from .converter import PdfResult, collect_local_images, convert_images_to_pdf

CACHE_DIR_NAME = "jm2pdf"


def default_cache_dir() -> Path:
    """返回跨平台的默认下载缓存根目录。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / CACHE_DIR_NAME
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / CACHE_DIR_NAME
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / CACHE_DIR_NAME


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def resolve_option_file(explicit: Optional[str]) -> Optional[Path]:
    """确定 jmcomic 的 option.yml：--option > $JM2PDF_OPTION > ./option.yml > ~/.jm2pdf/option.yml。"""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"找不到 option 配置文件：{path}")
        return path.resolve()

    candidates: list[Path] = []
    env_path = os.environ.get("JM2PDF_OPTION")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.append(Path.cwd() / "option.yml")
    candidates.append(Path.home() / ".jm2pdf" / "option.yml")

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def build_option(work_dir: Path, option_file: Optional[Path] = None):
    """基于默认配置或用户 option.yml 构造 JmOption，把下载目录固定到 work_dir。"""
    import jmcomic

    if option_file is not None:
        option = jmcomic.create_option_by_file(str(option_file))
    else:
        option = jmcomic.JmOption.construct({})

    # 每个章节单独一个子目录（以 photo id 命名），多章节合集不会互相覆盖；
    # 最终页序直接取自 jmcomic 返回的下载清单，不依赖目录名排序。
    option.dir_rule = jmcomic.DirRule(rule="Bd / Pid", base_dir=str(work_dir))

    # 禁用 option.yml 中的插件（如 zip/img2pdf），避免抢在转换前改动或删除原图
    for key in list(option.plugins.keys()):
        if key not in ("valid", "dependencies_strategy"):
            option.plugins.pop(key, None)
    return option


def _clean_empty_files(folder: Path) -> None:
    """清理上次异常中断残留的 0 字节文件，避免误命中下载缓存。"""
    if not folder.exists():
        return
    for path in folder.rglob("*"):
        if path.is_file():
            try:
                if path.stat().st_size == 0:
                    path.unlink()
            except OSError:
                pass


@dataclass
class DownloadBundle:
    album_id: str
    title: str
    author: str
    image_paths: list[Path]
    expected: int
    work_dir: Path


def download_album_bundle(
    album_id: str, work_dir: Path, option_file: Optional[Path] = None
) -> DownloadBundle:
    """下载整本漫画，并按章节顺序返回本次成功下载（含缓存命中）的图片路径。"""
    import jmcomic

    option = build_option(work_dir, option_file)
    result = jmcomic.download_album(album_id, option=option, check_exception=False)
    album = result.detail

    image_paths: list[Path] = []
    for raw_path in result.manifest.image_filepath_list:
        path = Path(raw_path)
        try:
            if path.is_file() and path.stat().st_size > 0:
                image_paths.append(path)
        except OSError:
            continue

    # 本子所有章节的图片总数（含未下载成功的），用于判断是否缺页
    expected = sum(len(photo) for photo in album)
    title = str(getattr(album, "name", "") or "").strip()
    author = str(getattr(album, "author", "") or "").strip()

    return DownloadBundle(
        album_id=album_id,
        title=title,
        author=author,
        image_paths=image_paths,
        expected=expected,
        work_dir=work_dir,
    )


def resolve_output_path(output: Optional[str], name: str) -> Path:
    """-o 指向 .pdf 文件时作为文件，否则作为目录并在其中生成 <name>.pdf。"""
    if output is None:
        return Path.cwd() / f"{name}.pdf"
    path = Path(output).expanduser()
    if path.is_dir() or path.suffix.lower() != ".pdf":
        return path / f"{name}.pdf"
    return path


def _progress_printer():
    is_tty = sys.stderr.isatty()

    def progress(index: int, total: int, _path: Path) -> None:
        if is_tty:
            sys.stderr.write(f"\r🖼️  正在转换图片：{index}/{total}")
            sys.stderr.flush()
            if index == total:
                sys.stderr.write("\n")

    return progress


def _print_skipped(pdf: PdfResult) -> None:
    for path, reason in pdf.skipped[:5]:
        print(f"⚠️  跳过无法识别的图片：{path.name}（{reason}）", file=sys.stderr)
    if len(pdf.skipped) > 5:
        print(f"⚠️  另有 {len(pdf.skipped) - 5} 张图片被跳过", file=sys.stderr)


def run_album(album_id: str, args: argparse.Namespace) -> int:
    started = time.perf_counter()
    cache_root = Path(args.work_dir).expanduser() if args.work_dir else default_cache_dir()
    work_dir = cache_root / album_id
    _clean_empty_files(work_dir)

    try:
        option_file = resolve_option_file(args.option)
    except FileNotFoundError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    print(f"🔍 开始下载漫画 {album_id} ...")
    try:
        bundle = download_album_bundle(album_id, work_dir, option_file)
    except KeyboardInterrupt:
        print("\n⚠️  已中断下载；已下载的图片保留在缓存目录，重新运行即可续传。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"❌ 下载失败：{exc}", file=sys.stderr)
        print(f"   缓存目录：{work_dir}（修复网络后重新运行会自动续传）", file=sys.stderr)
        return 1

    missing = max(bundle.expected - len(bundle.image_paths), 0)
    if missing and not args.allow_partial:
        print(
            f"❌ 下载不完整：成功 {len(bundle.image_paths)}/{bundle.expected} 张，缺少 {missing} 张",
            file=sys.stderr,
        )
        print(f"   已下载的图片保留在：{work_dir}", file=sys.stderr)
        print(f"   重新运行 `jm {album_id}` 会跳过已下载的图片，只补下缺失部分。", file=sys.stderr)
        print("   若接受缺页，可添加 --allow-partial 强制用已下载的图片生成 PDF。", file=sys.stderr)
        return 1
    if missing:
        print(
            f"⚠️  部分图片未下载成功（{len(bundle.image_paths)}/{bundle.expected}），"
            "已按 --allow-partial 继续生成",
            file=sys.stderr,
        )

    if not bundle.image_paths:
        print("❌ 没有下载到任何图片，无法生成 PDF", file=sys.stderr)
        return 1

    output_path = resolve_output_path(args.output, album_id)
    print(f"🧩 已获取 {len(bundle.image_paths)} 张图片，正在生成 PDF ...")
    try:
        pdf = convert_images_to_pdf(
            bundle.image_paths,
            output_path,
            quality=args.quality,
            title=bundle.title or album_id,
            author=bundle.author or None,
            progress=_progress_printer(),
        )
    except KeyboardInterrupt:
        print("\n⚠️  已中断生成 PDF；原图保留在缓存目录。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"❌ 生成 PDF 失败：{exc}", file=sys.stderr)
        print(f"   原图保留在：{work_dir}", file=sys.stderr)
        return 1

    _print_skipped(pdf)
    if args.keep:
        print(f"📁 原图已保留：{work_dir}")
    else:
        shutil.rmtree(work_dir, ignore_errors=True)

    elapsed = time.perf_counter() - started
    print(
        f"✅ PDF 已保存：{output_path.resolve()}"
        f"（{pdf.pages} 页，{format_size(pdf.size)}，用时 {elapsed:.1f}s）"
    )
    return 0


def run_local_dir(folder: Path, args: argparse.Namespace) -> int:
    folder = folder.expanduser().resolve()
    images = collect_local_images(folder)
    if not images:
        print(f"❌ 目录中未找到图片：{folder}", file=sys.stderr)
        return 1

    output_path = resolve_output_path(args.output, folder.name)
    print(f"🧩 发现 {len(images)} 张图片，正在生成 PDF ...")
    try:
        pdf = convert_images_to_pdf(
            images,
            output_path,
            quality=args.quality,
            title=folder.name,
            progress=_progress_printer(),
        )
    except KeyboardInterrupt:
        print("\n⚠️  已中断生成 PDF。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"❌ 生成 PDF 失败：{exc}", file=sys.stderr)
        return 1

    _print_skipped(pdf)
    print(
        f"✅ PDF 已保存：{output_path.resolve()}"
        f"（{pdf.pages} 页，{format_size(pdf.size)}，用时 {pdf.elapsed:.1f}s）"
    )
    return 0


def _quality_type(value: str) -> int:
    try:
        quality = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("质量必须是 1-100 的整数")
    if not 1 <= quality <= 100:
        raise argparse.ArgumentTypeError("质量必须在 1-100 之间")
    return quality


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jm",
        description="下载 JMComic 漫画并合并为 PDF；也可以直接把本地图片目录转换为 PDF。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  jm 350333                    下载 350333 并在当前目录生成 350333.pdf\n"
            "  jm 350333 -o ~/Documents     生成到 ~/Documents/350333.pdf\n"
            "  jm 350333 -k                 保留下载的原图\n"
            "  jm 350333 -q 95              设置转 JPEG 的质量（默认 92）\n"
            "  jm 350333 --option my.yml    使用指定的 jmcomic option.yml\n"
            "  jm ./已下载目录 -o book.pdf  把本地图片目录直接合成 PDF\n"
        ),
    )
    parser.add_argument(
        "targets",
        nargs="+",
        metavar="漫画ID|图片目录",
        help="一个或多个漫画 ID（纯数字），或本地图片目录（如 ./350333）",
    )
    parser.add_argument(
        "-o", "--output",
        metavar="PATH",
        help="输出位置：.pdf 文件或目录（默认在当前目录生成 <漫画ID>.pdf）",
    )
    parser.add_argument(
        "-q", "--quality",
        type=_quality_type,
        default=92,
        metavar="N",
        help="WebP/PNG 等转 JPEG 的质量，1-100（默认 92，使用 4:4:4 无色度抽样）",
    )
    parser.add_argument(
        "-k", "--keep",
        action="store_true",
        help="生成 PDF 后保留下载的原图（默认成功后自动清理缓存）",
    )
    parser.add_argument(
        "-w", "--work-dir",
        metavar="DIR",
        help="下载缓存根目录（默认 macOS 为 ~/Library/Caches/jm2pdf）",
    )
    parser.add_argument(
        "--option",
        metavar="FILE",
        help="jmcomic 的 option.yml 路径（默认依次查找 $JM2PDF_OPTION、./option.yml、~/.jm2pdf/option.yml）",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="部分图片下载失败时，仍用已成功下载的图片生成 PDF",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if len(args.targets) > 1 and args.output:
        out = Path(args.output).expanduser()
        if not out.is_dir() and out.suffix.lower() == ".pdf":
            print("❌ 一次处理多个目标时，-o 必须是一个目录", file=sys.stderr)
            return 2

    failures = 0
    for target in args.targets:
        if target.isdigit():
            code = run_album(target, args)
        else:
            folder = Path(target).expanduser()
            if folder.is_dir():
                code = run_local_dir(folder, args)
            else:
                print(f"❌ 无效的漫画 ID 或图片目录：{target}", file=sys.stderr)
                code = 2
        if code != 0:
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())