#!/usr/bin/env python3
"""Build the profile's headline and terminal cards.

    python scripts/build_profile.py

Writes assets/headline-dark.svg and assets/headline-light.svg, the wide cards
assets/dark_mode.svg and assets/light_mode.svg, and the stacked cards for narrow screens,
assets/dark_mode-narrow.svg and assets/light_mode-narrow.svg. Only the standard library is needed.
The inputs in scripts/data (the braille portraits and the font subsets) come from
scripts/make_assets.py. The output depends on nothing but those inputs and the tables below, so
running it again without changes writes byte-identical files.

Everything the cards say is in the tables below; each line has to fit in its card's columns.
"""
from __future__ import annotations

import base64
import os
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "scripts", "data")
ASSETS = os.path.join(ROOT, "assets")

USER, HOST = "kushal", "sachdeva"

ABOUT = [
    ("Location", "New Delhi, India"),
    ("Builds", "robots, energy software, research prototypes"),
    ("Team", "VVS Ballers, RoboCupJunior Soccer"),
    ("Role", "team leader; electronics, firmware, CAD"),
    ("RoboCup 2026", "9th, Incheon, South Korea"),
    ("Hackathon", "won ShriTeq 2025 with EnerJee"),
    ("Paper", "IEEE Access, 2026, sole author"),
]
TOOLS = [
    ("Languages", "C++, Python, TypeScript, Solidity, Circom"),
    ("Boards", "Teensy 4.1, ESP32, Arduino, OpenMV H7"),
    ("CAD and PCB", "Fusion 360, KiCad"),
    ("Software", "FastAPI, React, HiGHS (WebAssembly)"),
]
CONTACT = [
    ("Email", "kushal.sach78@gmail.com"),
    ("LinkedIn", "in/kushal-sachdeva-2a7609356"),
]
# The stacked card for phones keeps the essentials, in lines short enough for its narrower column.
ABOUT_NARROW = [
    ("Location", "New Delhi, India"),
    ("Team", "VVS Ballers, RoboCupJunior Soccer"),
    ("Role", "leader; electronics, firmware, CAD"),
    ("RoboCup 2026", "9th, Incheon, South Korea"),
    ("Hackathon", "won ShriTeq 2025 with EnerJee"),
    ("Paper", "IEEE Access, 2026, sole author"),
]

# The headline types these out and deletes them one after another, once, then types the first
# line again and stops on it.
TAGLINES = [
    "I build robots that play football.",
    "I design PCBs and write their firmware.",
    "I built a planner for solar, wind and storage.",
    "I wrote an IEEE Access paper on digital ID.",
    "I prototyped the RFID system my school uses.",
]

THEMES = {
    "dark": dict(
        bg="#161b22", bar="#21262d", border="#30363d", rule="#30363d",
        text="#e6edf3", dim="#8b949e", leader="#768390", key="#ffa657", value="#a5d6ff",
        user="#7ee787", host="#79c0ff", portrait="#c9d1d9", buttons=("#ff5f57", "#febc2e", "#28c840"),
    ),
    "light": dict(
        bg="#f6f8fa", bar="#eaeef2", border="#d0d7de", rule="#d0d7de",
        text="#1f2328", dim="#59636e", leader="#6e7781", key="#953800", value="#0a3069",
        user="#116329", host="#0550ae", portrait="#1f2328", buttons=("#ff5f57", "#febc2e", "#28c840"),
    ),
}

# DejaVu Sans Mono: every glyph is 1233/2048 em wide.
ADVANCE = 1233 / 2048
FONT_STACK = "'Card Mono','DejaVu Sans Mono',Menlo,Consolas,'Liberation Mono',monospace"

# Card geometry (px). The wide card puts the portrait beside the text; the narrow one, shown on
# phones, puts it above the text. A portrait cell is twice as tall as it is wide (2 x 4 dots).
# `lines` is what follows the user@host header; None is a blank line.
CARDS = {
    "wide": dict(font=15, cols=56, line_h=21, cell_w=8.0, gap=36, lines=ABOUT + [None] + TOOLS),
    "narrow": dict(font=16, cols=43, line_h=21, cell_w=7.0, gap=22, lines=ABOUT_NARROW),
}
PAD = 24                  # left and right margin
BAR_H = 30
TOP = 20                  # space between the title bar and the content, and below the content


def n(v: float) -> str:
    """Compact number for SVG attributes."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def font_css() -> str:
    def face(fname: str, weight: int) -> str:
        with open(os.path.join(DATA, "fonts", fname), "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode()
        return (f"@font-face{{font-family:'Card Mono';font-weight:{weight};"
                f"src:url(data:font/woff;base64,{b64}) format('woff')}}")
    return (face("DejaVuSansMono-subset.woff", 400) + "\n"
            + face("DejaVuSansMono-Bold-subset.woff", 700))


def read_portrait(theme: str) -> list[str]:
    with open(os.path.join(DATA, f"portrait-{theme}.txt"), encoding="utf-8") as fh:
        return fh.read().rstrip("\n").split("\n")


def portrait_rows(lines: list[str], x0: float, y0: float, cell_w: float) -> list[str]:
    """One path per text row. Each braille dot is a zero-length, round-capped stroke."""
    cell_h = 2 * cell_w
    bits = [(0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08),
            (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80)]
    rows = []
    for r, line in enumerate(lines):
        d = []
        for c, ch in enumerate(line):
            code = ord(ch) - 0x2800
            if not 0 < code <= 0xFF:
                continue
            for dx, dy, bit in bits:
                if code & bit:
                    d.append(f"M{n(x0 + (c + (dx + 0.5) / 2) * cell_w)} {n(y0 + r * cell_h + (dy + 0.5) * cell_h / 4)}h0")
        rows.append("".join(d))
    return rows


def kv(key: str, value: str, width: int) -> tuple[str, str, str]:
    """'Key:', the dot leader and the value, so that the whole line is `width` characters."""
    dots = width - len(key) - 1 - len(value) - 2
    if dots < 2:
        raise SystemExit(f"card line too long: {key}: {value}")
    return key + ":", " " + "." * dots + " ", value


def card_svg(theme: str, layout: str, css_fonts: str) -> str:
    t = THEMES[theme]
    g = CARDS[layout]
    font, cols, line_h, cell_w, gap = g["font"], g["cols"], g["line_h"], g["cell_w"], g["gap"]
    adv = ADVANCE * font
    portrait = read_portrait(theme)
    pw, ph = max(map(len, portrait)) * cell_w, len(portrait) * 2 * cell_w
    text_w = cols * adv

    # The text column, as (kind, payload) entries, one per line.
    entries: list[tuple[str, object]] = [("header", None)]
    entries += [("blank", None) if item is None else ("kv", kv(*item, cols)) for item in g["lines"]]
    entries.append(("rule", "contact"))
    entries += [("kv", kv(k, v, cols)) for k, v in CONTACT]
    entries.append(("blank", None))
    entries.append(("prompt", None))
    text_h = (len(entries) - 1) * line_h + font

    if layout == "wide":     # portrait on the left, text on the right, centred against each other
        tx = PAD + pw + gap
        width = round(tx + text_w + PAD)
        content_h = max(ph, text_h)
        height = round(BAR_H + TOP + content_h + TOP)
        px, py = PAD, BAR_H + TOP + (content_h - ph) / 2
        text_top = BAR_H + TOP + (content_h - text_h) / 2
        where = "On the left, an ASCII-art portrait of Kushal Sachdeva, drawn in dots. On the right: "
    else:                    # portrait on top, centred, text below it
        tx = PAD
        width = round(PAD + text_w + PAD)
        px, py = (width - pw) / 2, BAR_H + TOP
        text_top = py + ph + gap
        height = round(text_top + text_h + TOP)
        where = "At the top, an ASCII-art portrait of Kushal Sachdeva, drawn in dots. Below it: "
    base0 = text_top + round(font * 0.93)   # first baseline: cap height below the top of the text

    out: list[str] = []
    w = out.append
    w(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
      f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d" xml:space="preserve">')
    w(f"<title id=\"t\">{USER}@{HOST}</title>")
    said = [item for item in g["lines"] if item is not None] + CONTACT
    alt = "A terminal-style card. " + where + "; ".join(f"{k}: {v}" for k, v in said) + "."
    w(f"<desc id=\"d\">{escape(alt)}</desc>")
    w("<style>")
    w(css_fonts)
    w(f"text{{font-family:{FONT_STACK};font-size:{font}px;white-space:pre;fill:{t['text']}}}"
      f".k{{fill:{t['key']}}}.v{{fill:{t['value']}}}.l{{fill:{t['leader']}}}.m{{fill:{t['dim']}}}"
      f".u{{fill:{t['user']};font-weight:700}}.h{{fill:{t['host']};font-weight:700}}"
      f".p{{fill:none;stroke:{t['portrait']};stroke-width:{n(cell_w * 0.36)};stroke-linecap:round}}")
    # Boot sequence: the portrait prints row by row and the lines follow, once per page view; the
    # cursor blinks five times and then stays on. Anyone who asks for reduced motion gets the
    # finished card at once.
    w("@keyframes in{from{opacity:0}}@keyframes blink{50%{opacity:0}}"
      ".a{animation:in .45s ease-out backwards}.c{animation:blink 1.1s step-end 5}"
      "@media (prefers-reduced-motion:reduce){.a,.c{animation:none}}")
    w("</style>")

    w(f'<clipPath id="win"><rect width="{width}" height="{height}" rx="12"/></clipPath>')
    w('<g clip-path="url(#win)">')
    w(f'<rect width="{width}" height="{height}" fill="{t["bg"]}"/>')
    w(f'<rect width="{width}" height="{BAR_H}" fill="{t["bar"]}"/>')
    w(f'<path d="M0 {BAR_H - 0.5}h{width}" stroke="{t["border"]}"/>')
    w("</g>")
    w(f'<rect x=".5" y=".5" width="{width - 1}" height="{height - 1}" rx="11.5" fill="none" stroke="{t["border"]}"/>')
    for i, colour in enumerate(t["buttons"]):
        w(f'<circle cx="{20 + 18 * i}" cy="{BAR_H / 2}" r="5.5" fill="{colour}"/>')
    w(f'<text x="{n(width / 2)}" y="{n(BAR_H / 2 + 4.5)}" text-anchor="middle" class="m" '
      f'style="font-size:{round(font * 13 / 15)}px">{USER}@{HOST}: ~</text>')

    for r, d in enumerate(portrait_rows(portrait, px, py, cell_w)):
        if d:
            w(f'<path class="p a" style="animation-delay:{n(0.03 * r)}s" d="{d}"/>')

    y = base0
    for i, (kind, payload) in enumerate(entries):
        delay = f'style="animation-delay:{n(0.25 + 0.07 * i)}s"'
        if kind == "header":
            label = f"{USER}@{HOST}"
            w(f'<g class="a" {delay}><text x="{n(tx)}" y="{n(y)}"><tspan class="u">{USER}</tspan>'
              f'@<tspan class="h">{HOST}</tspan></text>'
              f'<path d="M{n(tx + (len(label) + 1) * adv)} {n(y - 4.5)}H{n(tx + text_w)}" stroke="{t["rule"]}"/></g>')
        elif kind == "kv":
            k, dots, v = payload
            w(f'<text x="{n(tx)}" y="{n(y)}" textLength="{n(text_w)}" lengthAdjust="spacing" class="a" {delay}>'
              f'<tspan class="k">{escape(k)}</tspan><tspan class="l">{dots}</tspan>'
              f'<tspan class="v">{escape(v)}</tspan></text>')
        elif kind == "rule":
            name_start = tx + 2 * adv
            name_end = name_start + len(payload) * adv
            w(f'<g class="a" {delay}><path d="M{n(tx)} {n(y - 4.5)}H{n(name_start - 0.5 * adv)}'
              f'M{n(name_end + 0.5 * adv)} {n(y - 4.5)}H{n(tx + text_w)}" stroke="{t["rule"]}"/>'
              f'<text x="{n(name_start)}" y="{n(y)}" class="m">{payload}</text></g>')
        elif kind == "prompt":
            prompt = f"{USER}@{HOST}:~$"
            w(f'<g class="a" {delay}><text x="{n(tx)}" y="{n(y)}"><tspan class="u">{USER}@{HOST}</tspan>'
              f':<tspan class="h">~</tspan>$</text>'
              f'<rect class="c" x="{n(tx + (len(prompt) + 1) * adv)}" y="{n(y - font * 0.8)}" '
              f'width="{n(adv)}" height="{n(font * 1.05)}" fill="{t["text"]}"/></g>')
        y += line_h
    w("</svg>")
    return "\n".join(out) + "\n"


def headline_svg(theme: str, css_fonts: str) -> str:
    t = THEMES[theme]
    width, height = 760, 124
    name, name_size, name_y = "Kushal Sachdeva", 44, 54
    size, base_y = 24, 104
    adv = ADVANCE * size

    # Each tagline is centred under the name, with "$ " in front of it.
    def start_x(line: str) -> float:
        return (width - (len(line) + 2) * adv) / 2

    # Type a line, hold it, delete it, pause, then the next line. After the last one the first line
    # is typed once more and kept, so the animation ends where the reduced-motion version starts.
    type_s, hold_s, delete_s, pause_s, tail_s = 0.055, 2.5, 0.022, 0.35, 0.5
    sequence = [(i, True) for i in range(len(TAGLINES))] + [(0, False)]   # (line, deleted after?)
    starts, clock = [], 0.0
    for i, deleted in sequence:
        starts.append(clock)
        clock += len(TAGLINES[i]) * type_s
        if deleted:
            clock += hold_s + len(TAGLINES[i]) * delete_s + pause_s
    total = clock + tail_s

    def steps(line: str, start: float, deleted: bool) -> list[tuple[float, int]]:
        """(time, characters showing) for one appearance of a line: typed one by one, then
        held and deleted unless it is the last."""
        out = [(start + k * type_s, k) for k in range(1, len(line) + 1)]
        if deleted:
            gone = start + len(line) * type_s + hold_s
            out += [(gone + (len(line) - k) * delete_s, k) for k in range(len(line) - 1, -1, -1)]
        return out

    def smil(points: list[tuple[float, str]]) -> str:
        """Discrete SMIL timing that plays once and holds its last value; times must rise strictly."""
        pts = sorted(dict(points).items())
        return (f'dur="{n(total)}s" fill="freeze" calcMode="discrete" '
                f'values="{";".join(v for _, v in pts)}" '
                f'keyTimes="{";".join(f"{x / total:.5f}" for x, _ in pts)}"')

    out: list[str] = []
    w = out.append
    w(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
      f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d" xml:space="preserve">')
    w(f"<title id=\"t\">{name}</title>")
    w(f"<desc id=\"d\">{escape(' '.join(TAGLINES))}</desc>")
    w("<style>")
    w(css_fonts)
    w(f"text{{font-family:{FONT_STACK};white-space:pre}}"
      f".n{{font-size:{name_size}px;font-weight:700;fill:{t['text']}}}"
      f".s{{font-size:{size}px;fill:{t['value']}}}.g{{fill:{t['user']};font-weight:700}}"
      ".still{display:none}"
      "@media (prefers-reduced-motion:reduce){.moving{display:none}.still{display:inline}}")
    w("</style>")
    w(f'<text class="n" x="{width / 2:g}" y="{name_y}" text-anchor="middle">{name}</text>')

    # Typing is SMIL (it runs inside an <img>); each line is revealed by a clip that widens
    # one character at a time and narrows again.
    w("<defs>")
    for i, line in enumerate(TAGLINES):
        x0 = start_x(line) + 2 * adv
        pts = [(0.0, "0")]
        for (j, deleted), start in zip(sequence, starts):
            if j == i:
                pts += [(tm, n(k * adv)) for tm, k in steps(line, start, deleted)]
        w(f'<clipPath id="c{i}"><rect x="{n(x0)}" y="{base_y - size}" height="{size + 10}" width="0">'
          f'<animate attributeName="width" {smil(pts)}/></rect></clipPath>')
    w("</defs>")

    first = start_x(TAGLINES[0])
    w('<g class="moving">')
    # The prompt jumps to where each line starts.
    prompt = [(start, f"{n(start_x(TAGLINES[j]) - first)} 0") for (j, _), start in zip(sequence, starts)]
    w(f'<text class="s g" x="{n(first)}" y="{base_y}">$'
      f'<animateTransform attributeName="transform" type="translate" {smil(prompt)}/></text>')
    for i, line in enumerate(TAGLINES):
        w(f'<text class="s" x="{n(start_x(line) + 2 * adv)}" y="{base_y}" clip-path="url(#c{i})">'
          f"{escape(line)}</text>")
    # The cursor sits just after the last character showing. It blinks for the first five seconds
    # and then stays on.
    cur = [(0.0, "0 0")]
    for (j, deleted), start in zip(sequence, starts):
        dx = start_x(TAGLINES[j]) - first
        cur.append((start, f"{n(dx)} 0"))
        cur += [(tm, f"{n(dx + k * adv)} 0") for tm, k in steps(TAGLINES[j], start, deleted)]
    w(f'<rect x="{n(first + 2 * adv + 2)}" y="{n(base_y - size * 0.8)}" width="{n(adv * 0.55)}" '
      f'height="{n(size * 1.02)}" fill="{t["value"]}">'
      f'<animateTransform attributeName="transform" type="translate" {smil(cur)}/>'
      f'<animate attributeName="opacity" values="1;0" dur="1s" calcMode="discrete" repeatCount="5"/>'
      f"</rect>")
    w("</g>")
    # Reduced motion: the first line, typed out, and no cursor.
    w(f'<g class="still"><text class="s g" x="{n(first)}" y="{base_y}">$</text>'
      f'<text class="s" x="{n(first + 2 * adv)}" y="{base_y}">{escape(TAGLINES[0])}</text></g>')
    w("</svg>")
    return "\n".join(out) + "\n"


def write(path: str, text: str) -> bool:
    old = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    if old == text:
        return False
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return True


def main() -> int:
    css = font_css()
    os.makedirs(ASSETS, exist_ok=True)
    outputs = {
        "dark_mode.svg": card_svg("dark", "wide", css),
        "light_mode.svg": card_svg("light", "wide", css),
        "dark_mode-narrow.svg": card_svg("dark", "narrow", css),
        "light_mode-narrow.svg": card_svg("light", "narrow", css),
        "headline-dark.svg": headline_svg("dark", css),
        "headline-light.svg": headline_svg("light", css),
    }
    for name, svg in outputs.items():
        changed = write(os.path.join(ASSETS, name), svg)
        print(f"{'wrote' if changed else 'unchanged'} assets/{name} ({len(svg.encode()):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
