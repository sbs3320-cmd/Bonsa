#!/usr/bin/env python3
"""ASCII Christmas tree reel: 1080x1920, 30 fps, 20 s, silent.

    python3 christmas_tree.py                  # render christmas_tree.mp4
    python3 christmas_tree.py --frame 8 a.png  # preview one moment
"""
import io
import keyword
import math
import subprocess
import sys
import tokenize
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H, FPS, DUR = 1080, 1920, 30, 20.0
SKY_H = 1152                      # top 60%: terminal, bottom 40%: editor
CW, CH = 12, 18                   # one terminal cell
COLS, ROWS = W // CW, SKY_H // CH
CX, Y0 = W / 2, 850               # screen position of the tree axis, h = 0
EL = 0.17                         # camera tilt (radians)
CE, SE = math.cos(EL), math.sin(EL)
TEXT = "MERRYCHRISTMASPORAETORAE"
MESSAGE = "MERRY CHRISTMAS 기획부"
HANDLE = "@porae_torae"
N_BULBS = 176
GROUND = -164

# (bottom h, top h, bottom radius, top radius) - three skirts, bottom first
TIERS = [(0, 300, 392, 112), (200, 480, 308, 74), (385, 640, 222, 0)]
APEX = TIERS[-1][1]

FONT_DIR = "/usr/share/fonts/truetype/"
MONO = FONT_DIR + "jetbrains-mono/JetBrainsMono-"
HANGUL = FONT_DIR + "wqy/wqy-zenhei.ttc"


# ---------------------------------------------------------------- helpers
@lru_cache(maxsize=None)
def font(size, weight="ExtraBold"):
    return ImageFont.truetype(MONO + weight + ".ttf", size)


@lru_cache(maxsize=None)
def hangul_font(size):
    return ImageFont.truetype(HANGUL, size)


@lru_cache(maxsize=None)
def glyph(ch, size, weight="ExtraBold"):
    """Cached alpha mask of one character, anchored at the cell centre."""
    pad = size * 2
    mask = Image.new("L", (pad, pad), 0)
    d = ImageDraw.Draw(mask)
    if "\uac00" <= ch <= "\ud7a3":
        d.text((pad / 2, pad / 2), ch, font=hangul_font(size), fill=255,
               anchor="mm", stroke_width=max(1, size // 40), stroke_fill=255)
    else:
        d.text((pad / 2, pad / 2), ch, font=font(size, weight), fill=255,
               anchor="mm")
    return mask


def put(img, x, y, ch, color, size=18, weight="ExtraBold", alpha=1.0):
    if ch == " " or alpha <= 0.02:
        return
    m = glyph(ch, size, weight)
    if alpha < 0.999:
        m = m.point(lambda v: int(v * alpha))
    img.paste(tuple(int(c) for c in color),
              (int(x - m.width / 2), int(y - m.height / 2)), m)


def cell(img, c, r, ch, color, alpha=1.0, dy=0.0, size=18):
    put(img, c * CW + CW / 2, r * CH + CH / 2 + dy, ch, color, size,
        alpha=alpha)


def fill(img, c, r, color, alpha=1.0):
    """Paint the background of one terminal cell."""
    if alpha > 0.02:
        img.paste(tuple(int(v) for v in color), (c * CW, r * CH),
                  Image.new("L", (CW - 1, CH - 1), int(255 * alpha)))


def clamp(v, a=0.0, b=1.0):
    return max(a, min(b, v))


def ease(v):
    v = clamp(v)
    return v * v * (3 - 2 * v)


def mix(a, b, k):
    return tuple(a[i] + (b[i] - a[i]) * k for i in range(3))


def rnd(*key):
    """Deterministic pseudo random number in [0, 1)."""
    n = 2166136261
    for k in key:
        n = ((n ^ (int(k) & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
    n ^= n >> 13
    n = (n * 1274126177) & 0xFFFFFFFF
    return (n ^ (n >> 16)) / 4294967296.0


def rotation(t):
    return 2 * math.pi * t / DUR          # one full turn per loop


def fade_out(t):
    """1 while the scene is alive, 0 once it has dissolved (19.4 s ->)."""
    return 1.0 - ease((t - 19.4) / 0.45)


def project(r, phi, h):
    """Cylindrical tree coordinates -> screen x, y and depth z."""
    x, z = r * math.sin(phi), r * math.cos(phi)
    return CX + x, Y0 - h * CE + z * SE, z


def tier_radius(k, h):
    h0, h1, r0, r1 = TIERS[k]
    u = np.clip((h - h0) / (h1 - h0), 0, 1)
    return r1 + (r0 - r1) * (1 - u) ** 1.35      # flares out at the bottom


def tree_radius(h):
    return max((float(tier_radius(k, h)) for k, t in enumerate(TIERS)
                if t[0] <= h <= t[1]), default=0.0)


# ---------------------------------------------------------------- gifts
# (angle, distance, half width, height, box colour, ribbon colour, born)
GIFTS = [
    (-0.72, 372, 64, 108, (226, 40, 52), (255, 214, 90), 10.6),
    (0.80, 368, 56, 96, (46, 112, 240), (240, 246, 255), 11.1),
    (2.35, 362, 60, 104, (232, 238, 248), (222, 36, 52), 11.6),
    (-2.30, 366, 54, 112, (226, 40, 52), (240, 246, 255), 12.1),
]


# ---------------------------------------------------------------- ray caster
ZS = np.arange(400, -401, -4.0)                       # front to back
SX = (np.arange(COLS) + 0.5) * CW - CX
SY = (np.arange(ROWS) + 0.5) * CH


def raycast(t):
    """For every cell find the front-most solid: material id, z, h, phi.

    ids: 0-2 tree tiers, 3 trunk, 4-7 gift boxes, -1 empty.
    """
    rot = rotation(t)
    z = ZS[:, None, None]
    x = SX[None, None, :]
    h = (Y0 - SY[None, :, None] + z * SE) / CE
    h = np.broadcast_to(h, (len(ZS), ROWS, COLS))
    r = np.sqrt(x * x + z * z) * np.ones_like(h)
    phi = np.arctan2(x, z) - rot
    phi = np.broadcast_to(phi, h.shape)
    ids = np.full(h.shape, -1, np.int8)

    grow = APEX * clamp((t - 1.2) / 4.5) * 1.02
    for k, (h0, h1, _, _) in enumerate(TIERS):
        rim = h0 + 9 * np.cos(11 * phi) * (h < h0 + 30)   # scalloped hem
        rad = tier_radius(k, h) * (1 + 0.045 * np.cos(13 * phi + h * 0.045))
        inside = (h >= rim) & (h <= h1) & (r <= rad + 3) & (h <= grow)
        ids[inside & (ids < 0)] = k

    top = GROUND + (60 - GROUND) * ease((t - 0.6) / 0.6)
    if t >= 0.6:
        ids[(r <= 40) & (h >= GROUND) & (h <= top) & (ids < 0)] = 3

    ox = x * math.cos(rot) - z * math.sin(rot)
    oz = x * math.sin(rot) + z * math.cos(rot)
    for i, (ang, dist, s, ht, _, _, born) in enumerate(GIFTS):
        if t < born:
            continue
        p = ease((t - born) / 0.45)
        pop = p + 0.18 * math.sin(math.pi * p)
        gx, gz = dist * math.sin(ang), dist * math.cos(ang)
        ca, sa = math.cos(ang), math.sin(ang)
        lx = (ox - gx) * ca - (oz - gz) * sa
        lz = (ox - gx) * sa + (oz - gz) * ca
        lx, lz = np.broadcast_to(lx, h.shape), np.broadcast_to(lz, h.shape)
        inside = ((np.abs(lx) <= s * pop) & (np.abs(lz) <= s * pop)
                  & (h >= GROUND) & (h <= GROUND + ht * pop))
        ids[inside] = np.where(ids[inside] < 0, 4 + i, ids[inside])

    solid = ids >= 0
    first = solid.argmax(axis=0)
    rr, cc = np.indices((ROWS, COLS))
    hit = ids[first, rr, cc]
    depth = np.where(hit < 0, -1000.0, ZS[first])    # empty cells hide nothing
    return hit, depth, h[first, rr, cc], phi[first, rr, cc]


# ---------------------------------------------------------------- tree
LIGHT = np.array([-0.68, 0.55, 0.48]) / np.linalg.norm([-0.68, 0.55, 0.48])
GREENS = [(4, 38, 24), (10, 82, 42), (28, 138, 58), (92, 196, 66),
          (190, 250, 110)]


def green(v):
    v = clamp(v) * (len(GREENS) - 1)
    i = min(int(v), len(GREENS) - 2)
    return mix(GREENS[i], GREENS[i + 1], v - i)


def draw_tree(layer, t, hit, depth, hs, phis):
    rot, alive, count = rotation(t), fade_out(t), 0
    for r, c in zip(*np.nonzero((hit >= 0) & (hit <= 3))):
        k, h, phi = int(hit[r, c]), float(hs[r, c]), float(phis[r, c])
        world = phi + rot
        if k == 3:
            v = 0.62 - 0.42 * math.sin(world)
            col = mix((60, 30, 14), (184, 120, 62), clamp(v))
            cell(layer, c, r, "|H#I"[int(rnd(r, int(phi * 6)) * 4)], col, alive)
            count += 1
            continue
        h0, h1 = TIERS[k][0], TIERS[k][1]
        # letters read left to right and slide along as the tree turns
        radius = float(tier_radius(k, h))
        idx = int(c) - int(round(rot * radius / CW)) + int(r) * 7
        born = 1.2 + 4.3 * clamp(h / APEX) + 0.35 * rnd(r, idx)
        age = t - born
        if age < 0:
            continue
        ch = TEXT[idx % len(TEXT)]

        slope = (tier_radius(k, h - 6) - tier_radius(k, h + 6)) / 12
        n = np.array([math.sin(world), slope * 0.8, math.cos(world)])
        lam = float(np.dot(n / np.linalg.norm(n), LIGHT))
        tuft = math.cos(13 * phi + h * 0.045)
        u = (h - h0) / (h1 - h0)
        v = 0.31 + 0.66 * max(lam, 0) + 0.13 * tuft - 0.16 * u
        v += 0.14 * (rnd(r, idx, 3) - 0.5)
        col = green(v)

        # screen-space layering: shadow under the skirt above, snow on hems
        above = hit[max(r - 3, 0):r, c]
        below = hit[r + 1, c] if r + 1 < ROWS else -1
        if k < 2 and np.any((above > k) & (above <= 2)):
            col = mix((8, 58, 40), (24, 100, 56), clamp(v))
        snow = below != k and h < h0 + 34
        if snow:
            col = mix((176, 204, 232), (255, 255, 255), clamp(v + 0.25))

        rise = 34 * (1 - ease(age / 0.4))
        col = mix((255, 255, 255), col, ease((age - 0.16) / 0.45))
        drop = (1 - alive) * (20 + 70 * rnd(r, c, 5))
        cell(layer, c, r, ch, col, clamp(age / 0.12) * alive, rise + drop)
        count += 1
    return count


# ---------------------------------------------------------------- decorations
def visible(depth, sx, sy, z, slack=30):
    c, r = int(sx // CW), int(sy // CH)
    if not (0 <= c < COLS and 0 <= r < ROWS):
        return None
    return (c, r) if z >= depth[r, c] - slack else None


def bulb_position(i):
    u = i / (N_BULBS - 1)
    h = 14 + u * (APEX - 70)
    phi = u * 2 * math.pi * 7.5
    return h, phi, tree_radius(h) + 6


def draw_bulbs(layer, t, depth):
    rot, alive = rotation(t), fade_out(t)
    lit = int(N_BULBS * clamp((t - 6.0) / 3.8))
    for i in range(lit):
        h, phi, rad = bulb_position(i)
        if i + 1 < lit:                                    # the wire
            h2, phi2, rad2 = bulb_position(i + 1)
            sx, sy, z = project((rad + rad2) / 2, (phi + phi2) / 2 + rot,
                                (h + h2) / 2)
            at = visible(depth, sx, sy, z)
            if at:
                cell(layer, *at, "·", (196, 150, 50), alive)
        sx, sy, z = project(rad, phi + rot, h)
        at = visible(depth, sx, sy, z)
        if not at:
            continue
        tw = 0.5 + 0.5 * math.sin(2 * math.pi * (t * 1.5 + rnd(i, 1)))
        col = mix((196, 136, 24), (255, 240, 150), tw)
        born = 6.0 + 3.8 * i / N_BULBS
        col = mix((255, 255, 255), col, ease((t - born) / 0.3))
        cell(layer, *at, "●" if tw > 0.35 else "o", col, alive)
    return lit


ORNAMENTS = []
for _i in range(30):
    _h = 30 + (_i + rnd(_i, 2)) / 30 * (APEX - 150)
    ORNAMENTS.append((_h, _i * 2.39996, (232, 34, 48) if _i % 2 else
                      (255, 188, 36), 6.4 + 3.4 * rnd(_i, 4)))


def draw_ornaments(layer, t, depth):
    rot, alive = rotation(t), fade_out(t)
    for h, phi, base, born in ORNAMENTS:
        if t < born:
            continue
        sx, sy, z = project(tree_radius(h) + 4, phi + rot, h)
        at = visible(depth, sx, sy, z, 40)
        if not at:
            continue
        c, r = at
        flash = 1 - ease((t - born) / 0.4)
        col = mix(base, (255, 255, 255), flash)
        x, y = c * CW + CW / 2, r * CH + CH / 2
        put(layer, x, y, "●", mix(col, (30, 0, 0), 0.45), 46, alpha=alive)
        put(layer, x - 2, y - 2, "●", col, 36, alpha=alive)
        put(layer, x - 5, y - 6, "•", mix(col, (255, 255, 255), 0.8), 20,
            alpha=alive)
        put(layer, x, y - 14, "╿", (222, 196, 120), 14, alpha=alive)


def draw_gifts(layer, t, hit, depth, hs, phis):
    rot, alive, count = rotation(t), fade_out(t), 0
    for r, c in zip(*np.nonzero(hit >= 4)):
        i = int(hit[r, c]) - 4
        ang, dist, s, ht, box, ribbon, born = GIFTS[i]
        z, h = float(depth[r, c]), float(hs[r, c])
        x = SX[c]
        ox = x * math.cos(rot) - z * math.sin(rot)
        oz = x * math.sin(rot) + z * math.cos(rot)
        gx, gz = dist * math.sin(ang), dist * math.cos(ang)
        lx = (ox - gx) * math.cos(ang) - (oz - gz) * math.sin(ang)
        lz = (ox - gx) * math.sin(ang) + (oz - gz) * math.cos(ang)
        top = h >= GROUND + ht - 10
        if top:
            shade, ch = 1.15, "="
        else:
            face_x = abs(lx) > abs(lz)
            normal = ang + rot + ((math.pi / 2 if lx > 0 else -math.pi / 2)
                                  if face_x else (0 if lz > 0 else math.pi))
            shade = 0.50 + 0.58 * max(0.0, math.cos(normal + 0.75))
            ch = ":" if face_x else "+"
        col = box
        if abs(lx) < s * 0.19 or abs(lz) < s * 0.19:
            col, ch = ribbon, "|"
        col = tuple(min(255, v * shade) for v in col)
        col = mix((255, 255, 255), col, ease((t - born) / 0.35))
        fill(layer, c, r, col, alive)
        cell(layer, c, r, ch, mix(col, (0, 0, 0), 0.32), alive)
        count += 1
    for i, gift in enumerate(GIFTS):              # bow knots
        ang, dist, ribbon, born = gift[0], gift[1], gift[5], gift[6]
        behind = dist * math.cos(ang + rotation(t)) < -150
        rows, cols = np.nonzero(hit == 4 + i)
        if behind or t < born + 0.3 or len(rows) < 8:
            continue
        r, c = int(rows.min()), int(round(cols[rows <= rows.min() + 1].mean()))
        knot = [(-2, -2, "("), (-1, -2, "@"), (1, -2, "@"), (2, -2, ")"),
                (-2, -1, "("), (-1, -1, "\\"), (0, -1, "@"), (1, -1, "/"),
                (2, -1, ")"), (-1, 0, "/"), (1, 0, "\\")]
        for dc, dr, ch in knot:
            if 0 <= c + dc < COLS and 0 <= r + dr < ROWS:
                if ch == "@":
                    fill(layer, c + dc, r + dr, ribbon, alive)
                cell(layer, c + dc, r + dr, ch,
                     mix(ribbon, (255, 255, 255), 0.2) if ch != "@"
                     else mix(ribbon, (0, 0, 0), 0.35), alive)
    return count


def draw_star(layer, t):
    if t < 10.2:
        return
    alive = fade_out(t)
    grow = ease((t - 10.2) / 0.5)
    sx, sy = CX, Y0 - APEX * CE - 30
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rad = (50 if i % 2 == 0 else 22) * (grow + 0.25 * math.sin(math.pi * grow))
        pts.append((sx + rad * math.cos(a), sy + rad * math.sin(a)))
    mask = Image.new("L", (W, SKY_H), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * t)

    for j in range(12):                                     # light rays
        a = j * math.pi / 6 + (t - 10.2) * 0.25
        length = (86 + 40 * (j % 2 == 0) + 12 * pulse) * ease((t - 10.2) / 0.9)
        ch = "-\\|/"[int((a % math.pi) / math.pi * 4 + 0.5) % 4]
        d = 58.0
        while d < length:
            x, y = sx + d * math.cos(a), sy + d * math.sin(a)
            cell(layer, int(x // CW), int(y // CH), ch, (255, 226, 120),
                 alive * (1 - d / length) * 1.2)
            d += 17
    for r in range(int((sy - 70) // CH), int((sy + 70) // CH)):
        for c in range(int((sx - 70) // CW), int((sx + 70) // CW)):
            x, y = c * CW + CW / 2, r * CH + CH / 2
            if mask.getpixel((int(x), int(y))):
                core = math.hypot(x - sx, y - sy) < 20
                cell(layer, c, r, "@" if core else "*",
                     (255, 252, 214) if core else (255, 208, 56), alive)


# ---------------------------------------------------------------- background
def background():
    y = np.linspace(0, 1, SKY_H)[:, None]
    top, bottom = np.array([3, 5, 14]), np.array([9, 18, 42])
    row = (top + (bottom - top) * y)[:, None, :]
    return Image.fromarray(np.repeat(row, W, axis=1).astype(np.uint8))


def draw_stars_sky(img, t):
    for i in range(70):
        x, y = rnd(i, 11) * W, rnd(i, 12) * 700
        tw = 0.5 + 0.5 * math.sin(2 * math.pi * (t * (4 + i % 7) / 20 + rnd(i, 13)))
        put(img, x, y, "·", (120, 140, 190), 16, alpha=0.2 + 0.5 * tw)


def draw_floor(img, t):
    k = ease(t / 1.4) * fade_out(t)
    if k <= 0:
        return
    horizon = 890
    for r in range(horizon // CH + 1, ROWS):
        y = r * CH + CH / 2
        d = 3000.0 / (y - horizon + 8)                   # distance
        near = clamp((y - horizon) / (SKY_H - horizon))
        for c in range(COLS):
            wx = (c * CW + CW / 2 - CX) * d / 230
            line_x = abs(wx / 9 - round(wx / 9)) * 9 < d / 46
            line_z = abs(d / 14 - round(d / 14)) < 0.09
            if line_x or line_z:
                ch = "+" if line_x and line_z else ("|" if line_x else "-")
                col, a = (70, 140, 255), 0.06 + 0.8 * near
            elif rnd(r, c, 21) < 0.5:
                ch = TEXT[(c + r * 5) % len(TEXT)]
                col, a = (44, 92, 196), 0.04 + 0.44 * near
            else:
                continue
            wave = 0.85 + 0.15 * math.sin(2 * math.pi * (t / 4 + d / 30))
            cell(img, c, r, ch, col, a * k * wave)


# count, font size, brightness, screens fallen per loop, sway
SNOW = [(170, 12, 0.40, 1, 8), (80, 19, 0.70, 2, 18), (30, 34, 0.95, 4, 34)]


def draw_snow(img, t, layer):
    n, size, bright, falls, sway = SNOW[layer]
    span = SKY_H + 60
    for i in range(n):
        y = (rnd(layer, i, 1) * span + falls * span * t / DUR) % span - 30
        x = rnd(layer, i, 2) * W + sway * math.sin(
            2 * math.pi * (t * (2 + i % 4) / DUR + rnd(layer, i, 3)))
        tw = 1.0
        if layer == 2:
            tw = 0.62 + 0.38 * math.sin(2 * math.pi * (t * 1.3 + rnd(i, 4)))
        ch = "·" if layer == 0 else ("*" if rnd(layer, i, 5) < 0.6 else "+")
        col = mix((110, 140, 200), (245, 250, 255), bright)
        put(img, x, y, ch, col, size, alpha=bright * tw)


# ---------------------------------------------------------------- overlay
def draw_message(img, t):
    if t < 12.6:
        return
    size = 58
    step = [size * (1.0 if "\uac00" <= ch <= "\ud7a3" else 0.62)
            for ch in MESSAGE]
    x = CX - sum(step) / 2
    typed = min(len(MESSAGE), int((t - 12.6) / 3.0 * len(MESSAGE)) + 1)
    alive = fade_out(t)
    for i, ch in enumerate(MESSAGE[:typed]):
        put(img, x + step[i] / 2, 92, ch, (255, 214, 64), size, alpha=alive)
        x += step[i]
    if int(t * 3) % 2 == 0 or typed < len(MESSAGE):
        put(img, x + 18, 92, "▌", (255, 214, 64), size, alpha=alive)


def draw_hud(img, t, bulbs, chars):
    put_string(img, W - 36, 40, f"t {t:05.2f}s", (255, 214, 64), 28, "right")
    deg = math.degrees(rotation(t)) % 360
    lines = [(HANDLE, (235, 242, 255), 30),
             (f"angle {deg:05.1f}°", (130, 170, 230), 22),
             (f"bulbs {bulbs:3d}/{N_BULBS}", (255, 204, 90), 22),
             (f"chars {chars:5d}", (130, 220, 140), 22)]
    plate = Image.new("L", img.size, 0)
    ImageDraw.Draw(plate).rectangle([14, 1028, 258, 1150], fill=190)
    img.paste((3, 6, 16), (0, 0), plate.filter(ImageFilter.GaussianBlur(9)))
    y = 1048
    for text, col, size in lines:
        put_string(img, 32, y, text, col, size)
        y += size + 5


def put_string(img, x, y, text, color, size, align="left", weight="Bold"):
    adv = font(size, weight).getlength("M")
    if align == "right":
        x -= adv * len(text)
    for i, ch in enumerate(text):
        put(img, x + adv * (i + 0.5), y, ch, color, size, weight)


def add_bloom(img, layer):
    black = Image.new("RGB", layer.size)
    black.paste(layer, (0, 0), layer)
    small = black.resize((W // 4, SKY_H // 4), Image.BILINEAR)
    for radius, gain in [(2, 0.55), (7, 0.55)]:
        glow = small.filter(ImageFilter.GaussianBlur(radius))
        glow = glow.point(lambda v: int(v * gain)).resize((W, SKY_H),
                                                          Image.BILINEAR)
        img = ImageChops.screen(img, glow)
    return img


class Layer:
    """Transparent RGBA canvas that accepts the same paste calls as RGB."""

    def __init__(self):
        self.image = Image.new("RGBA", (W, SKY_H), (0, 0, 0, 0))

    def paste(self, color, xy, mask):
        tile = Image.new("RGBA", mask.size, color + (0,))
        tile.putalpha(mask)
        x, y = xy
        if x >= 0 and y >= 0:
            self.image.alpha_composite(tile, (x, y))


def render_sky(t):
    img = background()
    draw_stars_sky(img, t)
    draw_snow(img, t, 0)
    draw_floor(img, t)
    layer = Layer()
    bulbs = chars = 0
    if fade_out(t) > 0:
        hit, depth, hs, phis = raycast(t)
        chars = draw_tree(layer, t, hit, depth, hs, phis)
        chars += draw_gifts(layer, t, hit, depth, hs, phis)
        bulbs = draw_bulbs(layer, t, depth)
        draw_ornaments(layer, t, depth)
        draw_star(layer, t)
        img = add_bloom(img, layer.image)
        img.paste(layer.image, (0, 0), layer.image)
    draw_snow(img, t, 1)
    draw_snow(img, t, 2)
    draw_message(img, t)
    if t >= 19.85:
        bulbs = chars = 0
    draw_hud(img, t, bulbs, chars)
    return img


# ---------------------------------------------------------------- code editor
LINE_H, CODE_SIZE = 30, 20
SYNTAX = {"kw": (198, 120, 221), "str": (152, 195, 121), "num": (209, 154, 102),
          "com": (106, 118, 138), "fn": (97, 175, 239), "op": (86, 182, 194),
          "name": (200, 208, 222)}


@lru_cache(maxsize=None)
def source_lines():
    """This very file, as a list of [(character, colour), ...] per line."""
    src = Path(__file__).read_text(encoding="utf-8")
    lines = src.splitlines()
    colors = [[SYNTAX["name"]] * len(s) for s in lines]
    previous = ""
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        kind = None
        if tok.type == tokenize.COMMENT:
            kind = "com"
        elif tok.type == tokenize.STRING:
            kind = "str"
        elif tok.type == tokenize.NUMBER:
            kind = "num"
        elif tok.type == tokenize.OP:
            kind = "op"
        elif tok.type == tokenize.NAME:
            if keyword.iskeyword(tok.string):
                kind = "kw"
            elif previous in ("def", "class") or tok.line[tok.end[1]:][:1] == "(":
                kind = "fn"
        previous = tok.string
        if not kind:
            continue
        (r0, c0), (r1, c1) = tok.start, tok.end
        for r in range(r0 - 1, r1):
            a = c0 if r == r0 - 1 else 0
            b = c1 if r == r1 - 1 else len(lines[r])
            colors[r][a:b] = [SYNTAX[kind]] * (b - a)
    return [list(zip(s, c)) for s, c in zip(lines, colors)]


def render_editor(t):
    eh = H - SKY_H
    img = Image.new("RGB", (W, eh), (21, 24, 33))
    d = ImageDraw.Draw(img)
    lines = source_lines()
    # slow scroll, then a quick rewind so the loop closes
    scroll = 34 * LINE_H * min(t, 19.4) / 19.4
    if t > 19.4:
        scroll *= 1 - ease((t - 19.4) / (DUR - 19.4 - 1 / FPS))
    adv = font(CODE_SIZE, "Medium").getlength("M")
    top = 68
    first = int(scroll // LINE_H)
    for i in range(first, min(len(lines), first + (eh - top) // LINE_H + 2)):
        y = top + i * LINE_H - scroll + LINE_H / 2
        put_string(img, 18, y, f"{i + 1:3d}", (80, 90, 112), CODE_SIZE,
                   weight="Medium")
        x = 80
        for ch, col in lines[i][:84]:
            put(img, x + adv / 2, y, ch, col, CODE_SIZE, "Medium")
            x += adv * (1.6 if "\uac00" <= ch <= "\ud7a3" else 1)
    d.rectangle([0, 0, W, 58], fill=(13, 15, 22))
    d.rectangle([0, 0, 330, 58], fill=(21, 24, 33))
    d.rectangle([0, 0, 330, 3], fill=(97, 175, 239))
    put_string(img, 28, 31, "christmas_tree.py", (226, 232, 244), 22)
    status = "running · 30 fps"
    put_string(img, W - 28, 31, status, (150, 164, 188), 20, "right")
    dot_x = W - 28 - font(20, "Bold").getlength("M") * len(status) - 22
    on = (t % 1.0) < 0.6
    d.ellipse([dot_x - 8, 23, dot_x + 8, 39],
              fill=(70, 232, 110) if on else (28, 88, 50))
    d.line([0, 0, W, 0], fill=(52, 62, 86), width=2)
    return img


# ---------------------------------------------------------------- main
def render_frame(t):
    img = Image.new("RGB", (W, H))
    img.paste(render_sky(t), (0, 0))
    img.paste(render_editor(t), (0, SKY_H))
    return img


def frame_bytes(i):
    return render_frame(i / FPS).tobytes()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--frame":
        render_frame(float(sys.argv[2])).save(sys.argv[3])
        return
    out = sys.argv[1] if len(sys.argv) > 1 else "christmas_tree.mp4"
    total = int(DUR * FPS)
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt",
         "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an",
         "-c:v", "libx264", "-preset", "slow", "-crf", "19", "-pix_fmt",
         "yuv420p", "-movflags", "+faststart", out], stdin=subprocess.PIPE)
    with Pool() as pool:
        for i, data in enumerate(pool.imap(frame_bytes, range(total), 2)):
            ffmpeg.stdin.write(data)
            if i % 60 == 0:
                print(f"frame {i}/{total}", flush=True)
    ffmpeg.stdin.close()
    if ffmpeg.wait():
        sys.exit("ffmpeg failed")
    print("saved", out)


if __name__ == "__main__":
    main()
