#!/usr/bin/env python3
"""Build the profile's headline and terminal card.

    python scripts/build_profile.py           # use the figures saved in scripts/data/stats.json
    python scripts/build_profile.py --fetch   # ask the GitHub GraphQL API for today's figures first
                                              # (needs GITHUB_TOKEN; the daily workflow does this)

Writes assets/headline-dark.svg, assets/headline-light.svg, assets/dark_mode.svg and
assets/light_mode.svg. Only the standard library is needed. The inputs in scripts/data (the
braille portraits and the font subsets) come from scripts/make_assets.py. The output depends on
nothing but those inputs, so a run with unchanged figures writes byte-identical files and the
workflow has nothing to commit.

Everything the card says is in the tables below; each line has to fit in CARD_COLS characters.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "scripts", "data")
ASSETS = os.path.join(ROOT, "assets")
STATS = os.path.join(DATA, "stats.json")

USER, HOST = "kushal", "sachdeva"

ABOUT = [
    ("Location", "New Delhi, India"),
    ("Builds", "robots, energy software, research prototypes"),
    ("Team", "VVS Ballers, RoboCupJunior Soccer"),
    ("Role", "team leader: electronics, firmware, CAD"),
    ("RoboCup 2026", "9th (top 10), Incheon, South Korea"),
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
# label, key in stats.json
FIGURES = [
    ("Public repos", "repos"),
    ("Commits", "commits"),
    ("Pull requests", "pull_requests"),
]

# The headline types these out one after another, then starts again.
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

# Card geometry (px).
CARD_FONT = 15
CARD_COLS = 56            # characters per line on the right
LINE_H = 19
CELL_W = 8.0              # portrait cell; a cell is twice as tall as it is wide (2 x 4 dots)
PAD = 24
GAP = 36
BAR_H = 30
TOP = 20                  # space between the title bar and the content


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


def fmt(v) -> str:
    return f"{v:,}" if isinstance(v, int) else str(v)


def card_svg(theme: str, stats: dict, css_fonts: str) -> str:
    t = THEMES[theme]
    adv = ADVANCE * CARD_FONT
    portrait = read_portrait(theme)
    cols, rows = max(map(len, portrait)), len(portrait)
    pw, ph = cols * CELL_W, rows * 2 * CELL_W
    px, py = PAD, BAR_H + TOP
    tx = px + pw + GAP
    text_w = CARD_COLS * adv
    width = round(tx + text_w + PAD)

    # The right-hand column, as (kind, payload) entries, one per line.
    entries: list[tuple[str, object]] = [("header", None)]
    entries += [("kv", kv(k, v, CARD_COLS)) for k, v in ABOUT]
    entries.append(("blank", None))
    entries += [("kv", kv(k, v, CARD_COLS)) for k, v in TOOLS]
    entries.append(("rule", "contact"))
    entries += [("kv", kv(k, v, CARD_COLS)) for k, v in CONTACT]
    entries.append(("rule", "github"))
    entries += [("kv", kv(label, fmt(stats[key]), CARD_COLS)) for label, key in FIGURES]
    entries.append(("blank", None))
    entries.append(("prompt", None))

    text_h = (len(entries) - 1) * LINE_H + CARD_FONT
    content_h = max(ph, text_h)
    height = round(BAR_H + TOP + content_h + TOP)
    base0 = py + round(CARD_FONT * 0.93)   # first baseline: cap height below the content top

    out: list[str] = []
    w = out.append
    w(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
      f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d" xml:space="preserve">')
    w(f"<title id=\"t\">{USER}@{HOST}</title>")
    alt = ("A terminal-style card. On the left, a portrait of Kushal Sachdeva drawn in braille dots. "
           "On the right: " + "; ".join(f"{k}: {v}" for k, v in ABOUT + TOOLS + CONTACT) + "; "
           + "; ".join(f"{label}: {fmt(stats[key])}" for label, key in FIGURES) + ".")
    w(f"<desc id=\"d\">{escape(alt)}</desc>")
    w("<style>")
    w(css_fonts)
    w(f"text{{font-family:{FONT_STACK};font-size:{CARD_FONT}px;white-space:pre;fill:{t['text']}}}"
      f".k{{fill:{t['key']}}}.v{{fill:{t['value']}}}.l{{fill:{t['leader']}}}.m{{fill:{t['dim']}}}"
      f".u{{fill:{t['user']};font-weight:700}}.h{{fill:{t['host']};font-weight:700}}"
      f".p{{fill:none;stroke:{t['portrait']};stroke-width:{n(CELL_W * 0.36)};stroke-linecap:round}}")
    # Boot sequence: the portrait prints row by row, the lines follow, then the cursor blinks.
    # It plays once per page view and is switched off for anyone who asks for reduced motion.
    w("@keyframes in{from{opacity:0}}@keyframes blink{50%{opacity:0}}"
      ".a{animation:in .45s ease-out backwards}.c{animation:blink 1.1s step-end infinite}"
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
      f'style="font-size:13px">{USER}@{HOST}: ~</text>')

    # Portrait, vertically centred against the text column.
    py_c = py + (content_h - ph) / 2
    for r, d in enumerate(portrait_rows(portrait, px, py_c, CELL_W)):
        if d:
            w(f'<path class="p a" style="animation-delay:{n(0.03 * r)}s" d="{d}"/>')

    y = base0 + (content_h - text_h) / 2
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
              f'<rect class="c" x="{n(tx + (len(prompt) + 1) * adv)}" y="{n(y - CARD_FONT * 0.8)}" '
              f'width="{n(adv)}" height="{n(CARD_FONT * 1.05)}" fill="{t["text"]}"/></g>')
        y += LINE_H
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

    # One shared cycle: type a line, hold it, delete it, pause, then the next line.
    type_s, hold_s, delete_s, pause_s = 0.055, 1.8, 0.022, 0.35
    spans, clock = [], 0.0
    for line in TAGLINES:
        spans.append(clock)
        clock += len(line) * type_s + hold_s + len(line) * delete_s + pause_s
    total = clock

    def steps(line: str, start: float) -> list[tuple[float, int]]:
        """(time, characters showing) for one line: typed one by one, held, deleted."""
        out = [(start + k * type_s, k) for k in range(1, len(line) + 1)]
        gone = start + len(line) * type_s + hold_s
        out += [(gone + (len(line) - k) * delete_s, k) for k in range(len(line) - 1, -1, -1)]
        return out

    def smil(points: list[tuple[float, str]]) -> str:
        """Discrete SMIL timing over the whole cycle; times must rise strictly."""
        pts = sorted(dict(points).items())
        return (f'dur="{n(total)}s" repeatCount="indefinite" calcMode="discrete" '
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
    for i, (line, start) in enumerate(zip(TAGLINES, spans)):
        x0 = start_x(line) + 2 * adv
        pts = [(0.0, "0")] + [(tm, n(k * adv)) for tm, k in steps(line, start)]
        w(f'<clipPath id="c{i}"><rect x="{n(x0)}" y="{base_y - size}" height="{size + 10}" width="0">'
          f'<animate attributeName="width" {smil(pts)}/></rect></clipPath>')
    w("</defs>")

    first = start_x(TAGLINES[0])
    w('<g class="moving">')
    # The prompt jumps to where each line starts.
    prompt = [(start, f"{n(start_x(line) - first)} 0") for line, start in zip(TAGLINES, spans)]
    w(f'<text class="s g" x="{n(first)}" y="{base_y}">$'
      f'<animateTransform attributeName="transform" type="translate" {smil(prompt)}/></text>')
    for i, line in enumerate(TAGLINES):
        w(f'<text class="s" x="{n(start_x(line) + 2 * adv)}" y="{base_y}" clip-path="url(#c{i})">'
          f"{escape(line)}</text>")
    # The cursor sits just after the last character showing, and blinks.
    cur = [(0.0, "0 0")]
    for line, start in zip(TAGLINES, spans):
        dx = start_x(line) - first
        cur.append((start, f"{n(dx)} 0"))
        cur += [(tm, f"{n(dx + k * adv)} 0") for tm, k in steps(line, start)]
    w(f'<rect x="{n(first + 2 * adv + 2)}" y="{n(base_y - size * 0.8)}" width="{n(adv * 0.55)}" '
      f'height="{n(size * 1.02)}" fill="{t["value"]}">'
      f'<animateTransform attributeName="transform" type="translate" {smil(cur)}/>'
      f'<animate attributeName="opacity" values="1;0" dur="1s" calcMode="discrete" repeatCount="indefinite"/>'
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="refresh scripts/data/stats.json from the GitHub API")
    args = ap.parse_args(argv)

    if args.fetch:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import github_stats
        stats = github_stats.fetch(github_stats.LOGIN, github_stats.token_from_env())
        write(STATS, json.dumps(stats, indent=2) + "\n")
    with open(STATS, encoding="utf-8") as fh:
        stats = json.load(fh)

    css = font_css()
    os.makedirs(ASSETS, exist_ok=True)
    outputs = {
        "dark_mode.svg": card_svg("dark", stats, css),
        "light_mode.svg": card_svg("light", stats, css),
        "headline-dark.svg": headline_svg("dark", css),
        "headline-light.svg": headline_svg("light", css),
    }
    for name, svg in outputs.items():
        changed = write(os.path.join(ASSETS, name), svg)
        print(f"{'wrote' if changed else 'unchanged'} assets/{name} ({len(svg.encode()):,} bytes)")
    print("figures:", ", ".join(f"{k} {fmt(v)}" for k, v in stats.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
