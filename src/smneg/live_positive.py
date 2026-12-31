# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The live view as a positive: the negative in the camera's live view, inverted in real time.

A preview for framing and focusing, not the conversion: it follows the Classic engine's formula (film base = the
clearest film in the centre of the frame, density above base, each channel stretched between its own ends, then
the 1/1.4 tone) on the camera's live-view JPEG, which is sRGB-encoded and white-balanced by the camera, so it is
first taken back to linear light.

Every step depends on one channel's 8-bit value only, so a frame is measured from three 256-bin histograms and
inverted through three 256-entry tables: about a millisecond for the Z 8's 640 x 424 live view.

The measurements (base and the two ends per channel) are smoothed from frame to frame so the picture does not
pump while the holder or the focus moves, and can be frozen: while the camera magnifies its live view, a small
region would otherwise re-measure the whole picture.

A film base picked on the live view (the clear film between frames, or the leader) replaces the estimate: the
base then prints black, as on an enlarger, and only the white end of each channel follows the frame.

**As the editor shows it.** The camera's live view is not the RAW: it has the camera's white balance, Picture
Control and sRGB colours. Each time a shot comes in, the live frame it was taken from is compared with the RAW
(``fit_live_to_raw``): a straight-line relation between the two in log values, three channels with their
mixing. Through it (``to_raw``) a live frame becomes what the RAW of that frame would hold, and the editor's own
engine can then draw it (``LivePositive.look``, given by the main window): the roll's film base and colour, the
film profile, Auto print and the tone profile, exactly as for the frames of the roll. Until the first shot of a
camera, and whenever the relation does not fit, the tables above are used.
"""
from __future__ import annotations

import cv2
import numpy as np

WINDOW = (0.2, 0.8)          # statistics from the centre of the frame (rebate, holes and holder are at the edges)
ENDS = (0.005, 0.995)        # share of the darkest / clearest film left outside the stretch (the Classic 0.5 %)
SMOOTHING = 0.3              # share of a new frame's measurement in the running one (1 = no smoothing)
PRINT_POWER = 1.4            # the Classic engine's display tone
MIN_TRANSMITTANCE = 1e-4     # densest film the preview tells apart (density 4)

_codes = np.arange(256) / 255.0
LINEAR = np.where(_codes <= 0.04045, _codes / 12.92, ((_codes + 0.055) / 1.055) ** 2.4)   # sRGB code -> linear
_LINEAR_LUT = LINEAR.astype(np.float32).reshape(1, 256)
_fine = np.arange(4096) / 4095.0
ENCODE = np.round(255 * np.where(_fine <= 0.0031308, 12.92 * _fine, 1.055 * _fine ** (1 / 2.4) - 0.055)).astype(np.uint8)


def _density(linear, base):
    return -np.log10(np.clip(linear / base, MIN_TRANSMITTANCE, 1.0))


def measure(rgb8: np.ndarray, base: np.ndarray | None = None) -> np.ndarray:
    """(3, 3): per channel the film base (linear) and the density ends (low, high) that become black and white.
    With a picked ``base`` the base is black (low = 0) and only the white end is measured."""
    h, w = rgb8.shape[:2]
    inner = rgb8[int(h * WINDOW[0]):max(int(h * WINDOW[1]), 1), int(w * WINDOW[0]):max(int(w * WINDOW[1]), 1), :3]
    if inner.size == 0:
        inner = rgb8[:, :, :3]
    out = np.empty((3, 3))
    for c in range(3):
        counts = np.cumsum(np.bincount(inner[:, :, c].ravel(), minlength=256))
        clearest, densest = np.searchsorted(counts, [ENDS[1] * counts[-1], ENDS[0] * counts[-1]])
        if base is None:
            film_base = max(LINEAR[clearest], 1e-6)
            low = _density(LINEAR[clearest], film_base)
        else:
            film_base, low = max(float(base[c]), 1e-6), 0.0
        high = _density(LINEAR[densest], film_base)
        out[c] = (film_base, low, max(high, low + 1e-3))
    return out


def live_base(rgb8: np.ndarray, rect) -> np.ndarray:
    """The film base (linear, per channel) in a region (x0, y0, x1, y1) of a live-view frame: its clearest film."""
    from .scientific import measure_base_region
    base, _share, _orange = measure_base_region(LINEAR[rgb8[:, :, :3]], rect)
    return base


FIT_BLOCKS = (32, 48)          # the two pictures are compared on this many averaged blocks (rows, columns)
FIT_MARGIN = 0.1               # ... leaving this much of each edge out (holder, rebate)
FIT_CLIP = (0.004, 0.97)       # live-view values outside this (linear) are clipped by the camera: left out
FIT_MIN = 150                  # blocks needed
FIT_ERROR = 0.05               # log10: a relation that misses the RAW by more than this is not used
FIT_SPREAD = 0.06              # log10: the picture must have at least this much tone in it (not a blank frame)
FIT_EXPLAINED = 0.3            # ... and the relation must leave less than this share of the RAW's tone unexplained


def _blocks(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    inner = image[int(h * FIT_MARGIN):int(h * (1 - FIT_MARGIN)), int(w * FIT_MARGIN):int(w * (1 - FIT_MARGIN)), :3]
    return cv2.resize(np.ascontiguousarray(inner, np.float32), FIT_BLOCKS[::-1],
                      interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(np.float64)


def fit_live_to_raw(live_rgb8: np.ndarray, raw: np.ndarray) -> dict | None:
    """The relation between a live-view frame (uint8, as the camera shows it) and the RAW of the same picture
    (linear values, any size, any quarter turn): {"matrix": 3x3, "offset": 3, "error": rms} with
    log10(raw) = matrix @ log10(live linear) + offset, or None when the two do not agree."""
    live = _blocks(LINEAR[live_rgb8[:, :, :3]])
    usable = np.all((live > FIT_CLIP[0]) & (live < FIT_CLIP[1]), axis=1)
    lh, lw = live_rgb8.shape[:2]
    best = None
    for turn in range(4):
        turned = np.rot90(raw, turn)
        th, tw = turned.shape[:2]
        if (tw > th) != (lw > lh):
            continue
        target = _blocks(turned)
        keep = usable & np.all(target > 1e-4, axis=1)
        if keep.sum() < FIT_MIN or np.log10(live[keep]).std(axis=0).min() < FIT_SPREAD:
            continue                # too little to compare, or no picture: any line fits a blank frame
        x = np.hstack([np.log10(live[keep]), np.ones((int(keep.sum()), 1))])
        y = np.log10(target[keep])
        solution, *_ = np.linalg.lstsq(x, y, rcond=None)
        error = float(np.sqrt(np.mean((x @ solution - y) ** 2)))
        if y.std(axis=0).min() < FIT_SPREAD or error > FIT_EXPLAINED * float(y.std(axis=0).min()):
            continue                # not the same picture: the RAW does not follow the live view
        if best is None or error < best["error"]:
            best = {"matrix": solution[:3].T.tolist(), "offset": solution[3].tolist(), "error": error}
    return best if best is not None and best["error"] <= FIT_ERROR else None


def to_raw(rgb8: np.ndarray, relation: dict) -> np.ndarray:
    """A live-view frame as the linear values its RAW would hold (float32)."""
    logs = np.log10(np.maximum(LINEAR, 10 ** -3.5)).astype(np.float32)[rgb8[:, :, :3]]
    out = logs @ np.asarray(relation["matrix"], np.float32).T
    out += np.asarray(relation["offset"], np.float32)
    return np.power(10.0, out, out=out)


def tables(stats: np.ndarray) -> np.ndarray:
    """(3, 256) uint8: each channel's code in the negative -> code in the positive."""
    out = np.empty((3, 256), np.uint8)
    for c in range(3):
        base, low, high = stats[c]
        level = np.clip((_density(LINEAR, base) - low) / (high - low), 0.0, 1.0) ** (1.0 / PRINT_POWER)
        out[c] = np.floor(level * 255.0 + 0.5)
    return out


class LivePositive:
    def __init__(self):
        self.stats: np.ndarray | None = None
        self.frozen = False
        self.base: np.ndarray | None = None      # a film base picked on the live view (linear), or None: estimated
        self.gain: np.ndarray | None = None      # the project's flat field (sensor orientation), or None
        self._gain_frame: np.ndarray | None = None
        self._tables: np.ndarray | None = None
        self.relation: dict | None = None        # live view -> RAW (fit_live_to_raw), or None: not known yet
        self.look = None                         # the editor's rendering: look(raw-like values, frozen) -> uint8 | None
        self.matched = False                     # the last frame was drawn by the editor's engine

    def set_gain(self, gain):
        """The flat field (flat_field.build_flat_field, in the sensor's orientation like live view), or None."""
        self.gain = gain
        self._gain_frame = None
        self.reset()

    def flatten(self, rgb8: np.ndarray) -> np.ndarray:
        """The live-view frame through the flat field, as the RAW frames are: even light, so a film base picked
        near an edge reads like the one in the RAW. A frame of another shape than the flat field is left as it is."""
        if self.gain is None:
            return rgb8
        h, w = rgb8.shape[:2]
        gh, gw = self.gain.shape[:2]
        if abs((w / h) / (gw / gh) - 1) > 0.02:
            return rgb8
        if self._gain_frame is None or self._gain_frame.shape[:2] != (h, w):
            self._gain_frame = cv2.resize(self.gain, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
        linear = cv2.LUT(np.ascontiguousarray(rgb8[:, :, :3]), _LINEAR_LUT)
        np.multiply(linear, self._gain_frame, out=linear)
        index = np.clip(linear * 4095.0 + 0.5, 0, 4095).astype(np.uint16)
        return np.take(ENCODE, index)

    def reset(self):
        """Measure afresh (live view restarted). A picked base stays: it belongs to the roll."""
        self.stats = None
        self.frozen = False
        self._tables = None

    def set_base(self, base):
        self.base = None if base is None else np.asarray(base, np.float64)
        self.reset()

    def __call__(self, rgb8: np.ndarray) -> np.ndarray:
        """(h, w, 3) uint8 negative (as the camera shows it) -> (h, w, 3) uint8 positive."""
        rgb8 = self.flatten(rgb8[:, :, :3])
        self.matched = False
        if self.look is not None and self.relation is not None:
            picture = self.look(to_raw(rgb8, self.relation), self.frozen)
            if picture is not None:
                self.matched = True
                return picture
        if not self.frozen or self.stats is None:
            current = measure(rgb8, self.base)
            if self.stats is None:
                self.stats = current
            else:
                # densities are logarithms: smoothing them (and the base in log) is smoothing exposure steps
                old_base, new_base = np.log10(self.stats[:, 0]), np.log10(current[:, 0])
                blended = self.stats + SMOOTHING * (current - self.stats)
                blended[:, 0] = 10 ** (old_base + SMOOTHING * (new_base - old_base))
                self.stats = blended
            # cv2.LUT takes a (1, 256, 3) table for a 3-channel image: one lookup per channel
            self._tables = np.ascontiguousarray(tables(self.stats).T.reshape(1, 256, 3))
        return cv2.LUT(np.ascontiguousarray(rgb8), self._tables)
