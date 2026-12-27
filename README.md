# jm2pdf

一个轻量级 Python 命令行工具：通过 [JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python) 下载漫画，自动按顺序把图片合并为 PDF，成功后清理原图。

## 功能特点

- 支持单章节本子和多章节合集，按章节、页码顺序合并为一个 PDF
- 下载目录固定在缓存目录，已下载的图片自动跳过，中断后重新运行即可续传
- 下载不完整时默认报错并保留缓存，不会悄悄生成缺页 PDF（可用 `--allow-partial` 强制生成）
- 使用 Pillow + img2pdf 生成 PDF：
  - WebP / PNG / GIF 等转为高质量 JPEG（4:4:4 无色度抽样，质量可调）
  - JPEG 原图直接无损嵌入，不二次压缩
  - 直接写入 JPEG 流（DCTDecode），不再经过 ReportLab 的 ASCII85 编码，体积更小、速度更快
  - 透明图自动合成白底，自动处理 EXIF 旋转方向
  - 支持 WebP / JPEG / PNG / GIF / BMP / TIFF / AVIF
- PDF 先写临时文件再原子替换，避免中途失败留下损坏文件
- 支持 jmcomic 的 `option.yml`（账号、Cookie、代理等）
- 支持把本地图片目录直接转换为 PDF

## 安装

需要 Python ≥ 3.10（旧版 jmcomic 与 Python 3.9 不兼容）。下面以 Homebrew 的 `python3.12` 为例，在项目根目录执行：

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e .
```

### 把 `jm` 命令加入 zsh

```bash
echo "export PATH=\"$PWD/.venv/bin:\$PATH\"" >> ~/.zshrc
source ~/.zshrc
```

之后在任意目录都可以直接运行 `jm`（同时提供 `jm2pdf` 命令）。

## 使用方法

```bash
jm <漫画ID> [选项]
jm <本地图片目录> [选项]
```

示例：

```bash
jm 350333                    # 当前目录生成 350333.pdf
jm 350333 -o ~/Documents     # 生成到 ~/Documents/350333.pdf
jm 350333 -k                 # 保留原图
jm 350333 -q 95              # 提高转 JPEG 的质量（默认 92）
jm 350333 --option my.yml    # 使用指定的 jmcomic option.yml
jm ./已下载目录 -o book.pdf  # 本地图片目录直接合成 PDF
```

> 纯数字参数一律视为漫画 ID；转换本地目录时请使用路径写法（如 `./350333`）。

### 选项

| 参数 | 说明 |
| --- | --- |
| `-o, --output PATH` | 输出位置：`.pdf` 文件或目录；默认在当前目录生成 `<漫画ID>.pdf` |
| `-q, --quality N` | WebP / PNG 等转 JPEG 的质量，1–100，默认 `92`（4:4:4 无色度抽样） |
| `-k, --keep` | 生成 PDF 后保留下载的原图（默认成功后自动清理缓存） |
| `-w, --work-dir DIR` | 下载缓存根目录（默认 macOS 为 `~/Library/Caches/jm2pdf`） |
| `--option FILE` | 指定 jmcomic 的 `option.yml` |
| `--allow-partial` | 部分图片下载失败时，仍用已成功下载的图片生成 PDF |

### 缓存与续传

- 原图下载到缓存目录的 `<漫画ID>/<章节ID>/` 下，PDF 生成成功后默认删除该漫画的缓存目录。
- 下载失败或中途 Ctrl+C 时缓存会保留，重新运行同一条命令会跳过已下载图片、只补下缺失部分。
- 使用 `-k` 或 `-w DIR` 可以保留或指定原图位置。

### 自定义配置（option.yml）

按以下顺序自动查找 jmcomic 的配置文件，格式与 jmcomic 的 `option.yml` 一致（例如配置账号密码、Cookie、代理等）：

1. 命令行 `--option FILE`
2. 环境变量 `$JM2PDF_OPTION`
3. 当前目录的 `./option.yml`
4. `~/.jm2pdf/option.yml`

```yaml
# 示例：使用账号密码登录
auth:
  username: "your_username"
  password: "your_password"
```

下载目录规则会被强制设为缓存目录，配置文件里会影响图片的插件（zip、img2pdf 等）会被忽略。

## 开发与测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 依赖说明

| 包 | 用途 |
| --- | --- |
| jmcomic | 漫画下载核心（≥ 2.7.15） |
| Pillow | 图片解码、颜色处理与格式转换 |
| img2pdf | 将 JPEG 无损封装为 PDF |

## 致谢

- [JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python) – 漫画下载核心
- [Pillow](https://python-pillow.org/) – 图像处理
- [img2pdf](https://gitlab.mister-muffin.de/josch/img2pdf) – PDF 生成

## 许可证

本项目采用 MIT License，详见 [LICENSE](LICENSE)。