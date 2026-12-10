#!/usr/bin/env python3
"""Make the inputs that build_profile.py turns into the card and headline.

    python scripts/make_assets.py                 # everything
    python scripts/make_assets.py portrait fonts  # only some of it

portrait    the braille dot portrait, in two polarities (scripts/data/portrait-*.txt), from
            scripts/data/portrait-source.png with scripts/portrait.py
fonts       DejaVu Sans Mono (regular and bold) cut down to the characters the SVGs use,
            as WOFF files in scripts/data/fonts/, plus the font licence
thumbnails  the project pictures in assets/projects/: each one is fetched from its own repo,
            cropped to 4:3 and saved at 800 x 600 without metadata

Needs Pillow and numpy (portrait, thumbnails) and fontTools (fonts). Run it again only when one
of these inputs should change; the daily workflow does not need it.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "scripts", "data")
FONTS = os.path.join(DATA, "fonts")
PROJECTS = os.path.join(ROOT, "assets", "projects")

# Portrait settings. Dark: bright parts of the face become dots (light dots on a dark card).
# Light: --invert, so dark parts become dots; a steeper tone curve keeps the face open.
PORTRAIT = {
    "dark": dict(cols=44, mode="braille", rim=0.6),
    "light": dict(cols=44, mode="braille", rim=0.6, invert=True, tone_gamma=1.8, floor=0.1),
}

# Every character the SVGs may draw: printable ASCII plus a few marks.
FONT_TEXT = "".join(chr(c) for c in range(0x20, 0x7F)) + "\u00b7\u2014\u2019\u2026\u2500\u2588"
FONT_FILES = {
    "DejaVuSansMono.ttf": "DejaVuSansMono-subset.woff",
    "DejaVuSansMono-Bold.ttf": "DejaVuSansMono-Bold-subset.woff",
}
FONT_DIRS = [
    "C:/Windows/Fonts",
    os.path.expanduser("~/AppData/Local/Microsoft/Windows/Fonts"),
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/TTF",
    "/Library/Fonts",
    os.path.expanduser("~/Library/Fonts"),
]

RAW = "https://raw.githubusercontent.com/Kushal-Sachdeva78"
# name -> (source picture in the project's own repo, colour to pad with, or None to centre-crop)
# Padding keeps a picture whole when cropping would cut into it: the EnerJee screenshot has
# near-black top and bottom edges, the RFID picture a pale margin.
THUMBNAILS = {
    "vvs-ballers-robocup.jpg": (
        f"{RAW}/VVS-Ballers-RoboCup/main/RoboCup%20Internationals%202025-26/Docs/Images/Robots/Both_Robots.jpg",
        None),
    "enerjee.jpg": (f"{RAW}/EnerJee/main/docs/screenshots/home.webp", (12, 13, 15)),
    "rfid.jpg": (f"{RAW}/RFID/main/hardware/photos/rfid-board.jpg", (244, 243, 239)),
    "kad-ballers-genius-olympiad.jpg": (
        f"{RAW}/K.A.D-Ballers-Genius-Olympiad/main/Photos/Robot%20Image%201.jpeg", None),
}
THUMB_SIZE = (800, 600)  # 4:3, about twice the size it is shown at


def make_portrait() -> None:
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import portrait  # scripts/portrait.py

    img = portrait.load_image(os.path.join(DATA, "portrait-source.png"))
    box = portrait.parse_box(None, img.size)
    for name, opts in PORTRAIT.items():
        lines = [l.rstrip() for l in portrait.build_portrait(img, box, **opts)]
        path = os.path.join(DATA, f"portrait-{name}.txt")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"wrote {os.path.relpath(path, ROOT)} ({max(map(len, lines))} x {len(lines)})")


def find_font(name: str) -> str:
    for d in FONT_DIRS:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    raise SystemExit(f"{name} not found; install DejaVu fonts or add their folder to FONT_DIRS")


def make_fonts() -> None:
    from fontTools import subset
    from fontTools.ttLib import TTFont

    os.makedirs(FONTS, exist_ok=True)
    licence = None
    for src, out in FONT_FILES.items():
        opts = subset.Options()
        opts.flavor = "woff"
        opts.hinting = False          # browsers rasterise it well without TrueType hints
        opts.name_IDs = ["*"]         # keep the copyright and licence records
        opts.name_languages = ["*"]
        opts.layout_features = []     # monospace: no kerning or ligatures needed
        opts.drop_tables += ["FFTM"]  # FontForge's build timestamp
        font = TTFont(find_font(src), recalcTimestamp=False)
        sub = subset.Subsetter(opts)
        sub.populate(text=FONT_TEXT)
        sub.subset(font)
        path = os.path.join(FONTS, out)
        subset.save_font(font, path, opts)
        print(f"wrote {os.path.relpath(path, ROOT)} ({os.path.getsize(path):,} bytes)")
        if licence is None:
            licence = font["name"].getDebugName(13)
    with open(os.path.join(FONTS, "LICENSE-DejaVu.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("The subset fonts in this folder are cut from DejaVu Sans Mono 2.37.\n"
                 "Their licence, as stored in the fonts themselves:\n\n")
        fh.write(licence.replace("\r\n", "\n").strip() + "\n")


def make_thumbnails() -> None:
    from PIL import Image

    os.makedirs(PROJECTS, exist_ok=True)
    tw, th = THUMB_SIZE
    for name, (url, pad) in THUMBNAILS.items():
        req = urllib.request.Request(url, headers={"User-Agent": "profile-assets"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        if pad:  # fit inside 4:3 and fill the rest
            k = min(tw / w, th / h)
            im = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
            canvas = Image.new("RGB", THUMB_SIZE, pad)
            canvas.paste(im, ((tw - im.width) // 2, (th - im.height) // 2))
            im = canvas
        else:  # centre-crop to 4:3
            if w / h > tw / th:
                nw = round(h * tw / th)
                im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
            else:
                nh = round(w * th / tw)
                im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
            im = im.resize(THUMB_SIZE, Image.LANCZOS)
        clean = Image.frombytes("RGB", im.size, im.tobytes())  # no EXIF, XMP or ICC data
        path = os.path.join(PROJECTS, name)
        clean.save(path, "JPEG", quality=84, optimize=True, progressive=True)
        print(f"wrote {os.path.relpath(path, ROOT)} ({os.path.getsize(path):,} bytes) from {url}")


def main(argv=None) -> int:
    steps = {"portrait": make_portrait, "fonts": make_fonts, "thumbnails": make_thumbnails}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="*", metavar="step", help="portrait, fonts or thumbnails (default: all)")
    args = ap.parse_args(argv)
    unknown = [s for s in args.steps if s not in steps]
    if unknown:
        ap.error(f"unknown step(s): {', '.join(unknown)}")
    for name in args.steps or steps:
        steps[name]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
