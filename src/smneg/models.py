# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np


@dataclass
class FrameItem:
    index: int
    path: str
    base_positive: np.ndarray
    cyan: int = 0
    magenta: int = 0
    yellow: int = 0
    density: int = 0
    contrast: float = 1.0
    saturation: float = 1.0
    rotation: int = 0
    mirror: bool = False
    auto_crop: bool = False
    show_clipping: bool = False
    is_passed: bool = False
    manual_crop: tuple[float, float, float, float] | None = None
    sharpness: int = 0
    processed_date: str = field(default_factory=lambda: date.today().isoformat())
    straighten: float = 0.0
    tone_profile: str = "Natural"
    # last tone adjustments, on display values (tone_curve.py): shadows and highlights (-100 .. +100) and a free
    # curve through control points [[x, y], …] in 0..1 (None: none)
    shadows: int = 0
    highlights: int = 0
    curve: list | None = None
    # the colour of each tone range, nine printer-light values: shadows C M Y, midtones C M Y, highlights C M Y
    # (None: none), and how much skin keeps its colour through it (0 .. 100)
    balance: list | None = None
    skin: int = 0
    # the black point picked in the picture: its display values (red, green, blue, 0..1) become black, each
    # channel on its own, so the pick is also neutral (None: none). Scientific engine.
    black: list | None = None
    # the analysis area: (x0, y0, x1, y1), 0..1 of the scan. The frame's exposure and contrast are read from
    # that part of it alone, instead of its centre (None); the picture itself is not cropped. Scientific engine.
    analysis: list | None = None
    # Scientific engine: automatic print exposure and contrast (neutral, per frame); off = flat master
    auto_print: bool = True
    # film base picked by hand (linear RGB of the clear film), scientific engine; None = automatic
    base_pick: list | None = None
    # where the base was picked: (x0, y0, x1, y1), 0..1 of the scan; it is measured there again when the flat
    # field changes (the base must be read through the same flat field as the frame)
    base_pick_at: list | None = None
    # the roll of film this frame belongs to within the project (0, 1, 2 …): each roll has its own film base and
    # colour balance, so a project can hold several rolls scanned one after the other
    roll: int = 0
    # grey picks (linear scan RGB of areas that should be neutral); two or more at different tones also
    # correct the tilt between the dye layers (cast in the highlights or shadows)
    grey_picks: list | None = None
    # print settings pasted from another frame (scientific engine), so this frame is printed exactly like
    # it: {"anchor": density of mid grey, "bounds": Auto print's ends or None, "balance": grey balance or
    # None}. None = the frame's own metering.
    print_lock: dict | None = None
    # scientific engine: film-base / density statistics of the preview (not saved, recomputed on load)
    stats: object = field(default=None, repr=False, compare=False)

    @property
    def cropped(self) -> bool:
        """Only a part of the scan is shown: cropped by Auto Crop or by hand, or trimmed."""
        return self.manual_crop is not None or self.auto_crop
