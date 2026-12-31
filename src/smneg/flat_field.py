# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
from __future__ import annotations

import cv2
import numpy as np


# camera RAW formats decoded by LibRaw (rawpy): Nikon, Fujifilm, Adobe DNG, Canon, Sony, Olympus/OM,
# Panasonic/Leica, Pentax, Samsung, Hasselblad, Phase One, Leica, Kodak, Mamiya, Sigma
RAW_EXTENSIONS = {
    ".nef", ".nrw", ".raf", ".dng", ".cr2", ".cr3", ".crw", ".arw", ".srf", ".sr2", ".orf", ".rw2", ".raw",
    ".rwl", ".pef", ".srw", ".3fr", ".fff", ".iiq", ".erf", ".kdc", ".dcr", ".mos", ".mef", ".x3f",
}


FLAT_FIELD_VERSION = 2       # 2: dust removed, gain 1 at the centre (1: blurred, divided by the median)
FLAT_SIZE = 512              # long side of the gain map (light fall-off and vignetting are smooth)
SMOOTH_SHARE = 0.01          # smoothing (Gaussian sigma), share of the long side
DUST_LOG = 0.012             # darker (or brighter) than its surroundings by this (log10, ~3 %): dust, a scratch
CENTRE_SHARE = 0.1           # the centre box whose level the gain keeps
HOLDER_SHARE = 0.1           # darker than this share of the centre's light: the film holder, not the light
WINDOW_FILL = 0.9            # the holder's window fills this share of the rectangle around it (rounded corners)


def build_flat_field(reference: np.ndarray) -> np.ndarray:
    """Gain map (h, w, 3) from a scan of the light source without film, taken like the frames (same lens,
    aperture, focus and stand). The empty film holder may stay in place: only its window is read then.

    Dust and scratches on the diffuser, and the holder's edge if it shows, are found (they stand out from the
    smooth light) and left out: the light there is rebuilt from the good pixels around them, so they are neither
    printed into every frame nor smeared over their neighbours. The gain is 1
    at the centre: the middle of every scan keeps its values, so a film base measured there is the same with or
    without the flat field, and the rest of the frame is brought to the centre's level and colour (vignetting,
    uneven light, colour fall-off)."""
    reference = np.asarray(reference, np.float32)
    height, width = reference.shape[:2]
    if np.any(np.mean(reference >= 0.999, axis=(0, 1)) > 0.01):
        raise ValueError("The reference RAW is overexposed in at least one channel.")
    scale = min(1.0, FLAT_SIZE / max(height, width))
    sampled = cv2.resize(reference, (max(1, round(width * scale)), max(1, round(height * scale))),
                         interpolation=cv2.INTER_AREA)
    log = np.log10(np.clip(sampled, 1e-5, None)).astype(np.float32)
    sigma = max(1.0, SMOOTH_SHARE * max(log.shape[:2]))
    # The light is smooth. Pixels that stand out from it (dust, a scratch, the holder's edge in the picture) are
    # left out, and the light there is rebuilt from the good pixels around them: they are neither printed into
    # the frames nor smeared over their neighbours. Found again a few times: a dark edge first pulls its
    # surroundings down, and the good pixels next to it come back once it is left out.
    # The light's overall shape (vignetting, fall-off towards the corners) is a smooth surface fitted over the
    # whole frame; what is left of the light's own unevenness is smoothed on top of it, from good pixels only.
    window = _light_window(sampled)
    valid = window
    for _ in range(4):
        model = _surface(log, valid)
        local = model + _masked_blur(log - model, valid, sigma * 3)
        valid = window & np.all(np.abs(log - local) < DUST_LOG, axis=-1)
    if valid.sum() < 0.6 * window.sum():
        raise ValueError("The reference is too uneven or partially obstructed (film or holder in the light?).")
    model = _surface(log, valid)
    field = (10 ** (model + _masked_blur(log - model, valid, sigma))).astype(np.float32)
    field = np.clip(field, field[window].min(0), field[window].max(0))    # on the holder: no more than in its window
    level = _centre_level(field)
    if np.any(level < 0.01) or np.any(field < level * 0.1):
        raise ValueError("The reference is too dark or partially obstructed.")
    return (level / field).astype(np.float32)


def _centre_level(values: np.ndarray) -> np.ndarray:
    h, w = values.shape[:2]
    ch, cw = max(1, int(h * CENTRE_SHARE / 2)), max(1, int(w * CENTRE_SHARE / 2))
    return np.median(values[h // 2 - ch:h // 2 + ch + 1, w // 2 - cw:w // 2 + cw + 1].reshape(-1, 3), axis=0)


def _light_window(values: np.ndarray) -> np.ndarray:
    """Where the light is seen: the whole frame, or the window of a film holder left in place, which is the lit
    rectangle around the centre. A lit part of another shape is not a holder's window (a hand or a card lies
    across the light): the whole frame is given then, and the reference is refused as uneven."""
    everything = np.ones(values.shape[:2], bool)
    lit = np.all(values > HOLDER_SHARE * _centre_level(values), axis=-1)
    if lit.all():
        return everything
    _, parts = cv2.connectedComponents(lit.astype(np.uint8), connectivity=4)
    middle = parts[parts.shape[0] // 2, parts.shape[1] // 2]
    if middle == 0:
        return everything
    outline, _ = cv2.findContours((parts == middle).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    window = cv2.drawContours(np.zeros(lit.shape, np.uint8), outline, -1, 1, cv2.FILLED).astype(bool)
    (_, (width, height), _) = cv2.minAreaRect(outline[0])
    return window if window.sum() >= WINDOW_FILL * (width + 1) * (height + 1) else everything


SURFACE_DEGREE = 4           # the light's overall shape: a polynomial of this degree in x and y (log values)


def _surface(log: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Least-squares polynomial surface (per channel) through the ``valid`` pixels: the light's smooth shape,
    which follows vignetting into the corners where a blur cannot."""
    h, w = log.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = (xs - (w - 1) / 2) / max((w - 1) / 2, 1), (ys - (h - 1) / 2) / max((h - 1) / 2, 1)
    terms = np.stack([u ** i * v ** j for i in range(SURFACE_DEGREE + 1) for j in range(SURFACE_DEGREE + 1 - i)], -1)
    step = max(1, int(np.sqrt(h * w / 20000)))              # about 20 000 pixels are plenty for the fit
    pick = valid[::step, ::step]
    coefficients, *_ = np.linalg.lstsq(terms[::step, ::step][pick].astype(np.float64),
                                       log[::step, ::step][pick].astype(np.float64), rcond=None)
    return (terms.reshape(-1, terms.shape[-1]) @ coefficients).reshape(h, w, -1).astype(np.float32)


def _masked_blur(values: np.ndarray, valid: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur of ``values`` from the ``valid`` pixels only (normalised convolution): what is left out does
    not pull its neighbourhood, and is filled from it (0 where no good pixel is near)."""
    weight = cv2.GaussianBlur(valid.astype(np.float32), (0, 0), sigmaX=sigma)
    total = cv2.GaussianBlur(np.where(valid[..., None], values, 0).astype(np.float32), (0, 0), sigmaX=sigma)
    return np.where(weight[..., None] > 1e-3, total / np.maximum(weight, 1e-3)[..., None], 0).astype(np.float32)


def flat_field_report(gain: np.ndarray) -> tuple[float, float]:
    """(lift, colour): how much the flat field brightens the darkest corner, and the largest colour change it
    makes anywhere (both as a share, 0.25 = 25 %)."""
    logs = np.log10(np.clip(gain, 1e-6, None))
    lift = float(10 ** logs.mean(-1).max() - 1)
    colour = float(10 ** np.abs(logs - logs[..., 1:2]).max() - 1)
    return lift, colour


def orient_gain(gain: np.ndarray | None, flip: int) -> np.ndarray | None:
    """The gain map (kept in the sensor's orientation) for a scan LibRaw turned upright with ``flip``
    (3 = 180 degrees, 5 = 90 counter-clockwise, 6 = 90 clockwise; see engine.flip_point)."""
    if gain is None or flip not in (3, 5, 6):
        return gain
    if flip == 3:
        return np.ascontiguousarray(gain[::-1, ::-1])
    return np.ascontiguousarray(np.rot90(gain, k=-1 if flip == 6 else 1))


def sensor_gain(gain: np.ndarray, flip: int) -> np.ndarray:
    """The inverse of orient_gain: a gain map built on a scan turned with ``flip``, in the sensor's orientation."""
    return orient_gain(gain, {5: 6, 6: 5}.get(flip, flip))


def apply_flat_field(values: np.ndarray, gain: np.ndarray) -> np.ndarray:
    height, width = values.shape[:2]
    gain_height, gain_width = gain.shape[:2]
    if abs((width / height) / (gain_width / gain_height) - 1) > 0.02:
        raise ValueError("The RAW framing does not match the flat-field reference.")
    corrected = cv2.resize(gain, (width, height), interpolation=cv2.INTER_LINEAR)
    np.multiply(corrected, values, out=corrected)
    return corrected
