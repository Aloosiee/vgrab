import sys
from pathlib import Path

from PIL import Image, ImageDraw


def draw(size):
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    grad = Image.new("RGBA", (s, s))
    top, bottom = (59, 130, 246), (124, 58, 237)
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / (s - 1)
        gd.line([(0, y), (s, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    w = (255, 255, 255, 255)
    cx = s / 2
    shaft = s * 0.11
    d.rectangle([cx - shaft / 2, s * 0.18, cx + shaft / 2, s * 0.52], fill=w)
    d.polygon([(cx - s * 0.22, s * 0.46), (cx + s * 0.22, s * 0.46), (cx, s * 0.70)], fill=w)
    bar = s * 0.075
    d.rounded_rectangle([s * 0.22, s * 0.76, s * 0.78, s * 0.76 + bar], radius=bar / 2, fill=w)
    return img.resize((size, size), Image.LANCZOS)


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    big = draw(256)
    big.save(out / "icon.png")
    big.save(out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "assets")
