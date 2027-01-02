#!/usr/bin/env python3
"""Validate landing-logo gradient palette indices against the upstream math.

The upstream wordmark randomly stretches one letterform per process, so two
independent binaries cannot be compared cell-for-cell on the logo rows. This
oracle instead validates each side independently: derive the rendered CRUSH
cell count from the capture, reconstruct the go-colorful CIE L*a*b* ramp, and
compare every visible glyph's SGR foreground with x/ansi Convert256 output.
"""
import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from cell_sgr_compare import parse_cells

D65 = (0.3127 / 0.3290, 1.0, (1.0 - 0.3127 - 0.3290) / 0.3290)
EPSILON = 216.0 / 24389.0
KAPPA = 24389.0 / 27.0
ACHROMATIC_LCH = 0.0015 / 100.0


def srgb_linear(v):
    x = v / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def srgb_delinearize(v):
    return 12.92 * v if v <= 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055


def xyz(rgb):
    r, g, b = [srgb_linear(v) for v in rgb]
    return (
        0.41239079926595948 * r + 0.35758433938387796 * g + 0.18048078840183429 * b,
        0.21263900587151036 * r + 0.71516867876775593 * g + 0.072192315360733715 * b,
        0.019330818715591851 * r + 0.11919477979462599 * g + 0.95053215224966058 * b,
    )


def lab_f(t):
    return t ** (1.0 / 3.0) if t > EPSILON else t / (3.0 * (6.0 / 29.0) ** 2) + 4.0 / 29.0


def rgb_to_lab(rgb):
    x, y, z = xyz(rgb)
    fy = lab_f(y)
    return (1.16 * fy - 0.16, 5.0 * (lab_f(x / D65[0]) - fy), 2.0 * (fy - lab_f(z / D65[2])))


def lab_inv_f(t):
    return t ** 3 if t > 6.0 / 29.0 else 3.0 * (6.0 / 29.0) ** 2 * (t - 4.0 / 29.0)


def clamp01(v):
    return max(0.0, min(1.0, v))


def lab_to_rgb(lab):
    L, a, b = lab
    l2 = (L + 0.16) / 1.16
    x = D65[0] * lab_inv_f(l2 + a / 5.0)
    y = lab_inv_f(l2)
    z = D65[2] * lab_inv_f(l2 - b / 2.0)
    rr = 3.2409699419045214 * x - 1.5373831775700935 * y - 0.49861076029300328 * z
    gg = -0.96924363628087983 * x + 1.8759675015077207 * y + 0.041555057407175613 * z
    bb = 0.055630079696993609 * x - 0.20397695888897657 * y + 1.0569715142428786 * z
    # go-colorful's RGB255 conversion is uint8(v*255+0.5), not round-to-nearest.
    return tuple(int(clamp01(srgb_delinearize(v)) * 255.0 + 0.5) for v in (rr, gg, bb))


def xyz_to_uv(x, y, z):
    denom = x + 15.0 * y + 3.0 * z
    return (0.0, 0.0) if denom == 0.0 else (4.0 * x / denom, 9.0 * y / denom)


def hsluv_bound(l, y, un, vn, row, limit):
    m0, m1, m2 = row
    slope = (9.0 * m0 - 3.0 * m2) * y
    intercept = 13.0 * l * ((9.0 * un * m0 + 4.0 * vn * m1 + (12.0 - 3.0 * un - 20.0 * vn) * m2) * y - 4.0 * vn * limit)
    divisor = (20.0 * m2 - 4.0 * m1) * y + 4.0 * limit
    return slope / divisor, intercept / divisor


def max_chroma_for_lh(l, h):
    theta = h / 360.0 * math.pi * 2.0
    y0 = (l + 16.0) / 116.0
    y = l / KAPPA if y0 ** 3 <= EPSILON else y0 ** 3
    un, vn = xyz_to_uv(D65[0], 1.0, D65[2])
    rows = (
        (3.2409699419045214, -1.5373831775700935, -0.49861076029300328),
        (-0.96924363628087983, 1.8759675015077207, 0.041555057407175613),
        (0.055630079696993609, -0.20397695888897657, 1.0569715142428786),
    )
    best = math.inf
    for row in rows:
        for limit in (0.0, 1.0):
            slope, intercept = hsluv_bound(l, y, un, vn, row, limit)
            length = intercept / (math.sin(theta) - slope * math.cos(theta))
            if 0.0 < length < best:
                best = length
    return best


def hsluv(rgb):
    x, y, z = xyz(rgb)
    l = y * KAPPA / 100.0 if y <= EPSILON else 1.16 * (y ** (1.0 / 3.0)) - 0.16
    ubis, vbis = xyz_to_uv(x, y, z)
    un, vn = xyz_to_uv(D65[0], 1.0, D65[2])
    u = 13.0 * l * (ubis - un)
    v = 13.0 * l * (vbis - vn)
    chroma = math.sqrt(u * u + v * v)
    hue0 = math.degrees(math.atan2(v, u)) + 360.0 if chroma > 1e-12 else 0.0
    hue = hue0 - 360.0 if hue0 >= 360.0 else hue0
    if chroma <= ACHROMATIC_LCH:
        return 0.0, 0.0, clamp01(l)
    c100 = chroma * 100.0
    l100 = l * 100.0
    saturation = 0.0 if l100 > 99.9999999 or l100 < 0.00000001 else c100 / max_chroma_for_lh(l100, hue)
    return hue, clamp01(saturation), clamp01(l)


def hsluv_distance(a, b):
    h1, s1, l1 = hsluv(a)
    h2, s2, l2 = hsluv(b)
    dh = min(abs(h1 - h2), 360.0 - abs(h1 - h2)) / 100.0
    return math.sqrt(min(s1 * s2, 1.0) * dh * dh + (s1 - s2) ** 2 + (l1 - l2) ** 2)


def cube_level(v):
    if v < 48:
        return 0
    if v < 115:
        return 1
    return int((v - 35) / 40)


def cube_value(i):
    return 0 if i == 0 else 55 + 40 * i


def convert256(rgb):
    r, g, b = rgb
    qr, qg, qb = cube_level(r), cube_level(g), cube_level(b)
    cr, cg, cb = cube_value(qr), cube_value(qg), cube_value(qb)
    cube = 16 + 36 * qr + 6 * qg + qb
    if (cr, cg, cb) == rgb:
        return cube
    grey_avg = (r + g + b) // 3
    grey_index = 23 if grey_avg > 238 else int((grey_avg - 3) / 10)
    grey = 8 + 10 * grey_index
    color_dist = hsluv_distance(rgb, (cr, cg, cb))
    grey_dist = hsluv_distance(rgb, (grey, grey, grey))
    return cube if color_dist <= grey_dist else 232 + grey_index


DOLLY = rgb_to_lab((255, 96, 255))
CHARPLE = rgb_to_lab((107, 80, 255))


def expected_index(count, index):
    t = index / (count - 1) if count > 1 else 0.0
    lab = tuple(DOLLY[i] + t * (CHARPLE[i] - DOLLY[i]) for i in range(3))
    rgb = lab_to_rgb(lab)
    return rgb, convert256(rgb)


def validate_side(path):
    rows = path.read_text().splitlines()
    top = parse_cells(rows[2])
    right = next(i for i, (ch, _st) in enumerate(top) if ch == "╱" and i > 10)
    count = right - 1 - 9
    bad = []
    visible = 0
    for row_index in (2, 3, 4):
        cells = parse_cells(rows[row_index])
        for x in range(count):
            ch, st = cells[9 + x]
            if ch == " ":
                continue
            visible += 1
            rgb, expected = expected_index(count, x)
            if st["fg"] != expected:
                bad.append({"row": row_index, "x": x, "glyph": ch, "actual": st["fg"], "expected": expected, "rgb": rgb})
    return {"capture": str(path), "gradient_cells": count, "visible_glyphs": visible, "bad_count": len(bad), "bad": bad[:20]}


def main():
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/visuallogo6")
    width = int(sys.argv[2]) if len(sys.argv) > 2 else 80
    height = int(sys.argv[3]) if len(sys.argv) > 3 else 24
    sides = {}
    for side in ("upstream", "blood"):
        sides[side] = validate_side(root / f"{side}-initial-{width}x{height}.sgr.txt")
    report = {
        "suite": "visual_logo_gradient_oracle",
        "width": width,
        "height": height,
        "sides": sides,
        "passed": all(v["bad_count"] == 0 and v["visible_glyphs"] > 0 for v in sides.values()),
        "scope": "independent exact go-colorful Lab ramp plus x/ansi Convert256 validation; avoids cross-process random letterform shape comparison",
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
