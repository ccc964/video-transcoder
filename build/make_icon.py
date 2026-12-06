# -*- coding: utf-8 -*-
"""生成应用图标：深色圆角底 + 白色环 + 红点（「录制中」符号）。

设计约束（上一版踩的坑）：
- 旧图标画了胶片格、竖条纹、播放三角、金色描边、底部横条，细节太密；
  缩到 16×16 全部糊在一起，看起来像放射状的「太阳」。
- 现在只用三个形状：圆角底、环、点。每个尺寸**单独绘制**而不是从大图缩放，
  小尺寸自动加粗环/放大点，保证 16px 也认得出。
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "app.ico"
PREVIEW = Path(r"C:\Users\asus\AppData\Local\Temp\icon_preview.png")

BG = (26, 26, 29, 255)        # 近黑底
RING = (255, 255, 255, 238)   # 白环
DOT = (255, 59, 48, 255)      # 系统红


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2.0

    # 圆角方块底（用系统图标常见的圆角比例）
    d.rounded_rectangle([0, 0, size - 1, size - 1],
                        radius=size * 0.26, fill=BG)

    if size <= 20:
        ring_r, ring_w, dot_r = size * 0.300, size * 0.135, size * 0.160
    elif size <= 32:
        ring_r, ring_w, dot_r = size * 0.305, size * 0.100, size * 0.140
    else:
        ring_r, ring_w, dot_r = size * 0.300, size * 0.072, size * 0.125

    ring_w = max(1, int(round(ring_w)))
    d.ellipse([c - ring_r, c - ring_r, c + ring_r, c + ring_r],
              outline=RING, width=ring_w)
    d.ellipse([c - dot_r, c - dot_r, c + dot_r, c + dot_r], fill=DOT)
    return img


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    big = draw(256)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    big.save(OUT, format="ICO", sizes=[(s, s) for s in sizes],
             append_images=[draw(s) for s in sizes[:-1]])
    print(f"图标已生成 -> {OUT}（{OUT.stat().st_size} 字节）")

    # 预览：左边 256 实样，右边 16px 放大 8 倍看小尺寸是否可辨
    small = draw(16).resize((128, 128), Image.NEAREST)
    mid = draw(32).resize((128, 128), Image.NEAREST)
    canvas = Image.new("RGBA", (256 + 16 + 128 + 16 + 128, 256), (245, 245, 247, 255))
    canvas.paste(big, (0, 0), big)
    canvas.paste(small, (272, 64), small)
    canvas.paste(mid, (416, 64), mid)
    canvas.save(PREVIEW)
    print("预览:", PREVIEW)
    return 0


if __name__ == "__main__":
    sys.exit(main())
