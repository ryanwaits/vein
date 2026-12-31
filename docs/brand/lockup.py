"""Set the rendered vein into flat type: vein-light.png and vein-dark.png.

1. Copy vein_mark.bloodshot to bloodshot/src/examples/flagship/vein_mark.blood, build it, then:
   ./target/vein_mark --no-verify --stills OUT --at f0,f6 --set variant=1 --set final=1
2. python lockup.py OUT DMSerifDisplay-Regular.ttf   (needs pillow, numpy; font is OFL, Google Fonts)
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

UNIT = 438.6                 # render pixels per model unit; cap height is 2 units
CENTER = (960, 540)          # model origin in the render
SIZE = (3300, 1500)
VX, BASE = 700, 1200         # V centre and baseline on the canvas
INK = {"light": (20, 22, 27), "dark": (240, 237, 230)}
SHADOW = {"light": 0.75, "dark": 0.55}


def vein(stills: Path) -> Image.Image:
    """f0 is colour over black, f6 is coverage: divide one by the other for straight alpha."""
    load = lambda name: np.asarray(Image.open(stills / name).convert("RGB")).astype(float) / 255
    colour, alpha = load("f0.png"), load("f6.png").max(2)
    alpha = np.clip(alpha / np.median(alpha[alpha > 0.5]), 0, 1)
    rgb = np.where(alpha[..., None] > 0.004, colour / np.maximum(alpha[..., None], 0.004), 0).clip(0, 1)
    return Image.fromarray((np.dstack([rgb, alpha]) * 255).round().astype("uint8"), "RGBA")


def lockup(mark: Image.Image, font: ImageFont.FreeTypeFont, mode: str) -> Image.Image:
    ink, out = INK[mode], Image.new("RGBA", SIZE, INK[mode] + (0,))
    at = lambda x, y: (VX + x * UNIT, BASE - (y + 1) * UNIT)
    origin = (int(VX - CENTER[0]), int(BASE - UNIT - CENTER[1]))
    left = VX - font.getlength("V") / 2

    # The real glyph minus its hairline, which the vein replaces.
    stroke = Image.new("L", SIZE, 0)
    draw = ImageDraw.Draw(stroke)
    draw.text((left, BASE), "V", font=font, fill=255, anchor="ls")
    draw.polygon([at(.194, -.564), at(.60, .70), at(.45, 1.1), at(1.1, 1.1), at(1.1, -.50), at(.25, -.50)], fill=0)
    out.paste(Image.new("RGBA", SIZE, ink + (255,)), (0, 0), stroke)

    # Contact shadow, only where the vein rests on the stroke.
    shadow = Image.new("L", SIZE, 0)
    shadow.paste(mark.getchannel("A"), (origin[0] + 10, origin[1] + 16))
    shadow = np.asarray(shadow.filter(ImageFilter.GaussianBlur(14))) / 255 * np.asarray(stroke) / 255 * SHADOW[mode]
    out.alpha_composite(Image.fromarray(np.dstack([np.zeros(shadow.shape + (3,)), shadow * 255]).astype("uint8"), "RGBA"))

    kerned = left + font.getlength("Ve") - font.getlength("e") + 0.10 * UNIT
    ImageDraw.Draw(out).text((kerned, BASE), "ein", font=font, fill=ink + (255,), anchor="ls")
    layer = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    layer.paste(mark, origin)
    out.alpha_composite(layer)
    out = out.crop(out.getchannel("A").getbbox())
    return out.resize((1200, round(1200 * out.height / out.width)), Image.LANCZOS)


if __name__ == "__main__":
    mark = vein(Path(sys.argv[1]))
    face = ImageFont.truetype(sys.argv[2], 2 * UNIT / 0.660)  # cap height is 0.660 em
    for mode in INK:
        lockup(mark, face, mode).save(Path(__file__).parent / f"vein-{mode}.png", optimize=True)
