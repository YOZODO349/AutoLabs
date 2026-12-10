"""Perception: find a small reference picture (a "template") inside a screenshot."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class Match:
    x: int          # centre of the found area, device pixels
    y: int
    score: float    # 0..1, how alike the shapes are
    brightness: float  # found area brightness / template brightness; well below 1 = screen is dimmed


def load(path: str | Path) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(path)
    return img


STROKE_K = 13


def strokes(img: np.ndarray) -> np.ndarray:
    """Keep only thin bright strokes (white lettering), drop whatever is behind them (white top-hat).
    For text that sits straight on artwork which changes: the title page's background is swapped every version."""
    return cv2.morphologyEx(img.min(axis=2), cv2.MORPH_TOPHAT,
                            cv2.getStructuringElement(cv2.MORPH_RECT, (STROKE_K, STROKE_K)))


def find(screen: np.ndarray, template: np.ndarray, roi: tuple[int, int, int, int] | None = None,
         threshold: float = 0.85, only_strokes: bool = False) -> Match | None:
    """Look for `template` in `screen` (optionally only inside roi = x, y, w, h).
    only_strokes: compare the bright lettering only, whatever the background is."""
    x0, y0 = 0, 0
    area = screen
    if roi:
        x0, y0, w, h = roi
        area = screen[y0:y0 + h, x0:x0 + w]
    if area.shape[0] < template.shape[0] or area.shape[1] < template.shape[1]:
        return None     # e.g. a portrait frame while the screen rotates: nothing to see yet
    raw_area, raw_tpl = area, template
    if only_strokes:
        area, template = strokes(area), strokes(template)
    res = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    if score < threshold:
        return None
    th, tw = template.shape[:2]
    if only_strokes:        # brightness of the lettering itself: the top-hat contrast depends on what is behind it
        ink = template > 0.5 * template.max()
        found = raw_area[my:my + th, mx:mx + tw]
        return Match(x0 + mx + tw // 2, y0 + my + th // 2, float(score),
                     float(found[ink].mean() / max(raw_tpl[ink].mean(), 1e-6)))
    found = area[my:my + th, mx:mx + tw]
    return Match(x0 + mx + tw // 2, y0 + my + th // 2, float(score),
                 float(found.mean() / max(template.mean(), 1e-6)))
