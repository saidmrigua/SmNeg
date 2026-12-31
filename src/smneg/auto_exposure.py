# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Auto exposure for scanning film: the shutter speed that uses the sensor's range.

A negative is best scanned exposed to the right: the clearest film (its base, the brightest thing in the frame)
high in the sensor's range but not clipped, so every density of the film sits as far above the noise as it can.

The camera's own meter cannot do that (it aims at a mid grey), and the live view cannot be trusted for it (8 bits,
with the camera's tone curve). So a test RAW is taken and its sensor values are read: they are linear, twice the
time gives twice the value, and the shutter speed that puts the clearest film at ``TARGET`` follows at once.
Only the shutter speed is changed: ISO and aperture are choices of the person scanning.

A test shot that is clipped says nothing about how far it is over: the time is cut by two stops and the test is
repeated. One that is very dark is noisy: the result is checked with a second shot.
"""
from __future__ import annotations

import re

import numpy as np

TARGET = 0.70                  # where the clearest film is put, as a part of the sensor's range (half a stop under)
CLIPPED = 0.985                # a sensor value this high is clipped
CLIPPED_SHARE = 0.002          # this part of the frame clipped: the test shot is over
WINDOW = (0.15, 0.85)          # measured on the centre of the frame (the holder's gaps and bare light are outside)
CLEAREST = 99.5                # percentile of the sensor values taken as the clearest film
OVERSHOOT = 1.06               # a speed may put the film at most this much above the target (0.08 stop)
BACK_OFF = 0.25                # a clipped test: two stops less
CHECK_ABOVE = 8.0              # a change of more than three stops is checked with another shot
MAX_SHOTS = 4


def parse_shutter(text: str) -> float | None:
    """A shutter speed as the camera names it ("1/60", "1/2.5", "2", '1.3"', "0.0166s", "30 s") in seconds.
    None for what is not a time (Bulb, Time, flash sync "x 1/200")."""
    text = str(text).strip().lower().replace("sec", "").replace('"', "").replace("”", "").rstrip("s").strip()
    fraction = re.fullmatch(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", text)
    if fraction:
        bottom = float(fraction.group(2))
        return float(fraction.group(1)) / bottom if bottom else None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text) or None
    return None


def level_of(sensor: np.ndarray, black: float, white: float) -> tuple[float, float]:
    """(level of the clearest film, clipped part of the frame) of a RAW's sensor values, both as parts of the
    sensor's range (0 = black level, 1 = white level), on the centre of the frame."""
    h, w = sensor.shape[:2]
    inner = sensor[int(h * WINDOW[0]):max(int(h * WINDOW[1]), 1), int(w * WINDOW[0]):max(int(w * WINDOW[1]), 1)]
    if inner.size > 4_000_000:
        inner = inner[::3, ::3]                # every third site still takes all the colours of the mosaic
    values = (inner.astype(np.float32) - black) / max(white - black, 1.0)
    return float(np.percentile(values, CLEAREST)), float((values >= CLIPPED).mean())


def measure_raw(path: str) -> tuple[float, float]:
    """``level_of`` for a RAW file. ValueError when the file is not a RAW the decoder reads."""
    import rawpy
    try:
        with rawpy.imread(str(path)) as raw:
            black = float(np.mean(raw.black_level_per_channel))
            return level_of(raw.raw_image_visible, black, float(raw.white_level))
    except rawpy.LibRawError as error:
        raise ValueError(f"not a RAW file the decoder reads ({error}): set the camera's quality to RAW") from error


def region_level(sensor: np.ndarray, colours: np.ndarray, black, white: float, rect, channel: int,
                 percentile: float = 50.0, film_only: bool = False) -> tuple[float, float]:
    """(level, clipped part) of one colour of the sensor in ``rect`` (x0, y0, x1, y1, parts of the frame as the
    camera holds it): the median of that colour's photosites there, as a part of the sensor's range.

    For a place picked on the clear film: uniform, so its median is the film base itself, where the brightest
    values of the whole frame may be bare light (a sprocket hole, the holder's gap). ``film_only``: the level is
    taken of the photosites that are not clipped, so a sprocket hole in the place does not read as 100 %; the
    clipped part is still the whole place's."""
    h, w = sensor.shape[:2]
    x0, y0, x1, y1 = (min(max(float(v), 0.0), 1.0) for v in rect)
    rows = slice(int(min(y0, y1) * h), max(int(max(y0, y1) * h), int(min(y0, y1) * h) + 4))
    cols = slice(int(min(x0, x1) * w), max(int(max(x0, x1) * w), int(min(x0, x1) * w) + 4))
    kinds = colours[rows, cols]
    sites = kinds == channel
    if channel == 1:
        sites |= kinds == 3                    # the second green of a Bayer pattern
    values = sensor[rows, cols][sites].astype(np.float32)
    if values.size < 16:
        raise ValueError("the place picked is too small to measure")
    dark = float(np.asarray(black, np.float32).reshape(-1)[min(channel, np.size(black) - 1)])
    values = (values - dark) / max(white - dark, 1.0)
    over = values >= CLIPPED
    film = values[~over] if film_only and over.any() and (~over).sum() >= 16 else values
    return float(np.percentile(film, percentile)), float(over.mean())


def measure_raw_region(path: str, rect, channel: int, percentile: float = 50.0,
                       film_only: bool = False) -> tuple[float, float]:
    """``region_level`` for a RAW file. ValueError when the file is not a RAW the decoder reads."""
    import rawpy
    try:
        with rawpy.imread(str(path)) as raw:
            return region_level(raw.raw_image_visible, raw.raw_colors_visible, raw.black_level_per_channel,
                                float(raw.white_level), rect, channel, percentile, film_only)
    except rawpy.LibRawError as error:
        raise ValueError(f"not a RAW file the decoder reads ({error}): set the camera's quality to RAW") from error


def measure_raw_channels(path: str, rect) -> tuple[float, float, float]:
    """The level of the sensor's red, green and blue photosites in ``rect`` of a RAW (medians, parts of the
    sensor's range): what a light is made of, as this camera sees it."""
    import rawpy
    try:
        with rawpy.imread(str(path)) as raw:
            return tuple(region_level(raw.raw_image_visible, raw.raw_colors_visible, raw.black_level_per_channel,
                                      float(raw.white_level), rect, channel)[0] for channel in range(3))
    except rawpy.LibRawError as error:
        raise ValueError(f"not a RAW file the decoder reads ({error}): set the camera's quality to RAW") from error


def next_shutter(current: str, choices: list[str], level: float, clipped: float) -> tuple[str, bool]:
    """(the shutter speed to set, whether it must be checked with another shot) from a test shot taken at
    ``current``. The speed is the longest the camera offers that does not put the film above the target."""
    seconds = parse_shutter(current)
    over = clipped > CLIPPED_SHARE or level >= CLIPPED
    factor = BACK_OFF if over else TARGET / max(level, 1e-4)
    wanted = seconds * factor
    times = [(parse_shutter(choice), choice) for choice in choices]
    times = sorted((t, choice) for t, choice in times if t)
    if not times:
        return current, False
    fitting = [choice for t, choice in times if t <= wanted * OVERSHOOT]
    chosen = fitting[-1] if fitting else times[0][1]
    if over and parse_shutter(chosen) >= seconds:
        return current, False                  # already the shortest time: nothing shorter to try
    return chosen, over or factor > CHECK_ABOVE


def stops(before: str, after: str) -> float:
    a, b = parse_shutter(before), parse_shutter(after)
    return float(np.log2(b / a)) if a and b else 0.0
