#!/usr/bin/env python3
"""Значок приложения: три карты веером рубашкой.

Собирает композитный SVG (сукно + три рубашки из static/cards/back.svg) и рендерит
его inkscape'ом в mipmap-* (обычная иконка до Android 8) и drawable-*
(передний план адаптивной иконки mipmap-anydpi-v26/ic_launcher.xml).

Геометрия задана в пространстве 512×512 и масштабируется на любой размер.
"""
import math
import os
import subprocess
import tempfile

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RES = os.path.join(BASE, "android", "app", "src", "main", "res")
WEB = os.path.join(BASE, "static", "icons")
BACK = os.path.join(BASE, "static", "cards", "back.svg")

TMP = tempfile.mkdtemp(prefix="durak-icon-", dir=os.environ.get("ICON_TMPDIR") or "/tmp/opencode")
BACK_PNG = os.path.join(TMP, "back.png")

# веер из руки: карты лежат одна на другой по порядку, нижние концы сходятся
# в точке PIVOT, каждая следующая карта рисуется поверх предыдущей
PIVOT = (256.0, 452.0)
ANGLES = [-28.0, 0.0, 28.0]
CARD_W, CARD_H = 150.0, 225.0


def render(src, out, size):
    # только ширина: если задать и высоту, inkscape на некоторых файлах молча ничего не пишет
    subprocess.run(["inkscape", src, "--export-type=png", f"--export-filename={out}",
                    f"--export-width={size}"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.exists(out):
        raise SystemExit(f"inkscape не отрисовал {out}")


def _corners(cx, cy, w, h, ang):
    rad = math.radians(ang)
    ca, sa = math.cos(rad), math.sin(rad)
    pts = []
    for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
        pts.append((cx + dx * ca - dy * sa, cy + dx * sa + dy * ca))
    return pts


def card_images(scale, size):
    """Карты веером, наложенные по порядку: левая, средняя, правая — так каждая
    следующая лежит поверх предыдущей. Белая рамка отделяет карты друг от друга:
    рисунок рубашки у всех одинаковый и без рамки сливается."""
    cw, ch = CARD_W * scale, CARD_H * scale
    pad = max(0.8, cw * 0.012)  # только тёмный контур, без белой окантовки
    rx = cw * 0.1
    stroke = max(0.5, cw * 0.008)
    px, py = PIVOT[0] * scale, PIVOT[1] * scale
    d = ch / 2
    cards = []
    for ang in ANGLES:
        rad = math.radians(ang)
        cx, cy = px + d * math.sin(rad), py - d * math.cos(rad)
        cards.append((cx, cy, ang))

    xs, ys = [], []
    for cx, cy, ang in cards:
        for x, y in _corners(cx, cy, cw + 2 * pad, ch + 2 * pad, ang):
            xs.append(x)
            ys.append(y)
    dx = size / 2 - (min(xs) + max(xs)) / 2
    dy = size / 2 - (min(ys) + max(ys)) / 2

    parts = []
    for idx, (cx, cy, ang) in enumerate(cards):
        x, y = cx - cw / 2, cy - ch / 2
        # карты из-под верхней чуть притемняем — так веер читается объёмнее
        shade = ("" if idx == len(cards) - 1 else
                 f'<rect x="{x:.2f}" y="{y:.2f}" width="{cw:.2f}" height="{ch:.2f}" '
                 f'rx="{rx:.2f}" fill="#0b1d16" opacity="0.16"/>')
        parts.append(
            f'<g transform="rotate({ang:.2f} {cx:.2f} {cy:.2f})">'
            f'<rect x="{x - pad:.2f}" y="{y - pad:.2f}" width="{cw + 2 * pad:.2f}" '
            f'height="{ch + 2 * pad:.2f}" rx="{rx:.2f}" fill="none" '
            f'stroke="#12241c" stroke-opacity="0.55" stroke-width="{stroke:.2f}"/>'
            f'<image x="{x:.2f}" y="{y:.2f}" width="{cw:.2f}" height="{ch:.2f}" '
            f'xlink:href="{BACK_PNG}"/>'
            f'{shade}'
            f'</g>'
        )
    return f'<g transform="translate({dx:.2f} {dy:.2f})">\n  ' + "\n  ".join(parts) + "\n</g>"


def svg(size, background):
    scale = size / 512.0
    radius = size * 0.1875
    bg = (f'<rect width="{size}" height="{size}" rx="{radius:.2f}" fill="url(#felt)"/>'
          if background else "")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     width="{size}" height="{size}" viewBox="0 0 {size} {size}">
  <defs>
    <linearGradient id="felt" x1="0" y1="0" x2="0.35" y2="1">
      <stop offset="0" stop-color="#256d51"/>
      <stop offset="0.55" stop-color="#1b543e"/>
      <stop offset="1" stop-color="#123d2e"/>
    </linearGradient>
  </defs>
  {bg}
  {card_images(scale, size)}
</svg>
'''


def write_svg(name, size, background):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(svg(size, background))
    return path


def main():
    os.chmod(TMP, 0o755)  # inkscape в песочнице не заходит в каталог 0700
    render(BACK, BACK_PNG, 718)

    legacy = write_svg("legacy.svg", 512, True)
    for density, size in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
        out_dir = os.path.join(RES, f"mipmap-{density}")
        os.makedirs(out_dir, exist_ok=True)
        render(legacy, os.path.join(out_dir, "ic_launcher.png"), size)

    foreground = write_svg("fg.svg", 432, False)
    for density, size in (("mdpi", 108), ("hdpi", 162), ("xhdpi", 216), ("xxhdpi", 324), ("xxxhdpi", 432)):
        out_dir = os.path.join(RES, f"drawable-{density}")
        os.makedirs(out_dir, exist_ok=True)
        render(foreground, os.path.join(out_dir, "ic_launcher_fg.png"), size)

    # иконки для веб-приложения: по ним браузер делает ярлык на главном экране,
    # который открывается без адресной строки
    os.makedirs(WEB, exist_ok=True)
    for size in (192, 512):
        render(legacy, os.path.join(WEB, f"icon-{size}.png"), size)
    render(legacy, os.path.join(WEB, "icon-maskable-512.png"), 512)

    render(legacy, os.path.join(TMP, "preview.png"), 512)
    print("иконка собрана:", TMP)


if __name__ == "__main__":
    main()
