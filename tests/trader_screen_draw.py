"""Draws a synthetic, Traders-screen-like screenshot for tests (no game assets)."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ORDER = ["prapor", "therapist", "fence", "skier", "peacekeeper",
         "mechanic", "ragman", "jaeger", "ref", "lightkeeper"]

DEFAULT_CARDS = {
    # trader: (name text, badge text, standing text)
    "prapor": ("PRAPOR", "3", "0.45"),
    "therapist": ("THERAPIST", "II", "0.20"),
    "fence": ("FENCE", "1", "-0.05"),
    "skier": ("SKIER", "4", "1.12"),
    "peacekeeper": ("PEACEKEEPER", "IV", "0.62"),
    "mechanic": ("MECHANIC", "2", "0.33"),
    "ragman": ("RAGMAN", "3", "0.51"),
    "jaeger": ("JAEGER", "LOCKED", ""),
    "ref": ("REF", "1", "0.00"),
    "lightkeeper": ("LIGHTKEEPER", "LOCKED", ""),
}


def _font(size: int, bold: bool = False):
    for name in (("arialbd.ttf" if bold else "arial.ttf"), "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_traders_screen(cards=None, level_text="LEVEL 23",
                        money=("₽ 1 234 567", "$ 1,250", "€ 300"),
                        size=(1920, 1080)) -> np.ndarray:
    """Returns an RGB uint8 array. Cards: 5 columns x 2 rows, 360 px wide."""
    cards = {**DEFAULT_CARDS, **(cards or {})}
    img = Image.new("RGB", size, (24, 24, 26))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, size[0], 80], fill=(40, 40, 44))
    if level_text:
        d.text((40, 20), level_text, font=_font(32), fill=(230, 230, 230))
    x = size[0] - 900
    for m in money:
        d.text((x, 20), m, font=_font(32), fill=(230, 230, 230))
        x += 290
    for i, t in enumerate(ORDER):
        if t not in cards or cards[t] is None:
            continue
        name, badge, standing = cards[t]
        cx = 60 + (i % 5) * 370
        cy = 160 + (i // 5) * 440
        d.rectangle([cx, cy, cx + 340, cy + 400], outline=(90, 90, 90), width=2)
        d.rectangle([cx + 20, cy + 120, cx + 320, cy + 380], fill=(55, 55, 60))  # portrait
        d.text((cx + 20, cy + 15), name, font=_font(34, True), fill=(235, 235, 235))
        if badge:
            d.text((cx + 20, cy + 70), badge, font=_font(34, True), fill=(240, 200, 90))
        if standing:
            d.text((cx + 150, cy + 70), standing, font=_font(34), fill=(200, 220, 200))
    return np.asarray(img)
