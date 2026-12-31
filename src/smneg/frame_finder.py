# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Find the film frame in a live-view picture, to square and centre it before shooting.

On a copy stand the film is lit from behind through the holder's opening and everything around it is dark, so
the frame is the large bright rectangle of the picture. ``find`` gives that rectangle: its four corners, how far
it is turned (tilt), how far its centre is from the picture's centre and how much of the picture it fills.

Nothing is found (None) when the picture has no dark surround (the film fills it, or the light is off), when the
bright area is too small, or when it is not a rectangle.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

WORK_WIDTH = 480               # the search runs on a picture this wide
MIN_AREA = 0.08                # the frame fills at least this part of the picture ...
MIN_SURROUND = 0.03            # ... and the dark around it at least this part
MIN_CONTRAST = 2.5             # the lit film is this many times brighter than the surround
MIN_RECTANGLE = 0.85           # the bright area fills this part of its bounding rectangle
LEVEL_TILT = 0.3               # degrees: turned less than this counts as square
LEVEL_OFFSET = 0.01            # of the picture: closer to the centre than this counts as centred
SMOOTHING = 0.35               # weight of a new frame in the running average
JUMP = 0.04                    # the frame moved more than this: start again instead of averaging


@dataclass(frozen=True)
class Frame:
    corners: tuple             # four (x, y) in 0..1 of the picture, clockwise from the top left
    tilt: float                # degrees, clockwise positive, between -45 and 45
    fill: float                # part of the picture the frame covers

    @property
    def centre(self):
        return (sum(c[0] for c in self.corners) / 4, sum(c[1] for c in self.corners) / 4)

    @property
    def offset(self):
        """How far the frame's centre is right of and below the picture's centre (parts of the picture)."""
        x, y = self.centre
        return x - 0.5, y - 0.5

    @property
    def level(self) -> bool:
        return abs(self.tilt) < LEVEL_TILT and max(abs(v) for v in self.offset) < LEVEL_OFFSET

    def cut(self, margin: float = 0.004) -> bool:
        """The frame reaches the picture's edge: part of it is outside."""
        return any(v < margin or v > 1 - margin for corner in self.corners for v in corner)


def _ordered(points):
    """Four corners clockwise from the one nearest the top left."""
    centre = points.mean(axis=0)
    points = points[np.argsort(np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0]))]
    return np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)


def find(rgb: np.ndarray) -> Frame | None:
    """The film frame in an (h, w, 3) uint8 picture, or None."""
    import cv2
    h, w = rgb.shape[:2]
    scale = min(1.0, WORK_WIDTH / w)
    small = cv2.resize(rgb, (max(8, round(w * scale)), max(8, round(h * scale))), interpolation=cv2.INTER_AREA)
    grey = cv2.GaussianBlur(small.max(axis=2), (5, 5), 0)          # the brightest channel: orange film stays bright
    level, mask = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    lit = mask > 0
    if not MIN_AREA <= lit.mean() <= 1 - MIN_SURROUND:
        return None
    if grey[lit].mean() < MIN_CONTRAST * max(float(grey[~lit].mean()), 1.0):
        return None
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel), cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = cv2.convexHull(max(contours, key=cv2.contourArea))     # dark picture parts at the rim do not dent it
    area = cv2.contourArea(contour)
    sh, sw = mask.shape
    (cx, cy), (bw, bh), _angle = rect = cv2.minAreaRect(contour)
    if area < MIN_AREA * sw * sh or bw * bh <= 0 or area / (bw * bh) < MIN_RECTANGLE:
        return None
    corners = _ordered(cv2.boxPoints(rect).astype(np.float64))
    top = corners[1] - corners[0]
    tilt = float(np.degrees(np.arctan2(top[1], top[0])))
    tilt = (tilt + 45.0) % 90.0 - 45.0
    return Frame(tuple((float(x) / sw, float(y) / sh) for x, y in corners), tilt, float(area / (sw * sh)))


# ------------------------------------------------------------------------------------------- precision level
# Is the camera square to the film? Its own level cannot say on a copy stand (a Nikon Z reads pitch only within
# 60 degrees of horizontal, and pointing down it reads nothing), and a spirit level on the camera says where
# gravity is, not where the film is. The picture says it: the holder's opening is a rectangle, and a camera
# that is not parallel to it sees a trapezoid. The side nearer the camera comes out longer.
LEVEL_EDGE = 0.05              # degrees: opposite edges closer to parallel than this count as level
LEVEL_SPAN = (0.12, 0.88)      # the part of each edge that is measured (the corners are left out: rounded, vignetted)
LEVEL_SAMPLES = 48             # places along each edge where it is located
LEVEL_SEARCH = 0.03            # how far from the rough edge the real one is looked for (part of the picture)


@dataclass(frozen=True)
class Level:
    """The opening as the camera sees it. The angles are between opposite edges, in degrees, 0 when the camera
    is parallel to the film: they are angles in the picture, not the camera's tilt in degrees (that depends on
    the lens and the distance). They are what to bring to zero."""
    corners: tuple             # the opening's four corners, clockwise from the top left, 0..1 of the picture
    aspect: float              # the picture's width over its height

    def _sides(self):
        c = np.asarray(self.corners, np.float64) * (self.aspect, 1.0)
        return c, [float(np.linalg.norm(c[(i + 1) % 4] - c[i])) for i in range(4)]     # top, right, bottom, left

    @property
    def across(self) -> float:
        """> 0: the left edge is longer than the right one, the left side is nearer the camera."""
        _c, (top, right, bottom, left) = self._sides()
        return float(np.degrees(np.arctan2(left - right, (top + bottom) / 2)))

    @property
    def along(self) -> float:
        """> 0: the top side is nearer the camera."""
        _c, (top, right, bottom, left) = self._sides()
        return float(np.degrees(np.arctan2(top - bottom, (left + right) / 2)))

    @property
    def turn(self) -> float:
        """Degrees the opening is turned in the picture, clockwise positive."""
        c, _sides = self._sides()
        edge = c[1] - c[0]
        return (float(np.degrees(np.arctan2(edge[1], edge[0]))) + 45.0) % 90.0 - 45.0

    @property
    def level(self) -> bool:
        return abs(self.across) < LEVEL_EDGE and abs(self.along) < LEVEL_EDGE

    def shown(self, flip: int, flip_point) -> "Level":
        """The level as a turned live view shows it (``flip``: LibRaw's code, ``flip_point`` the engine's)."""
        if not flip:
            return self
        points = _ordered(np.array([flip_point(x, y, flip) for x, y in self.corners], np.float64))
        return Level(tuple((float(x), float(y)) for x, y in points),
                     1.0 / self.aspect if flip in (5, 6) else self.aspect)


def _edge_line(grey, start, end, inward, search):
    """The line of one edge of the opening, to a fraction of a pixel: (point, direction), or None.

    At places along the rough edge the brightness is read across it, from the dark holder to the lit film, and
    the edge is where it crosses half way between the two."""
    import cv2
    along = np.linspace(LEVEL_SPAN[0], LEVEL_SPAN[1], LEVEL_SAMPLES)
    base = start[None, :] + along[:, None] * (end - start)[None, :]
    steps = np.arange(-search, search + 0.25, 0.5, dtype=np.float32)          # outside (dark) to inside (lit)
    xs = (base[:, 0:1] + steps[None, :] * inward[0]).astype(np.float32)
    ys = (base[:, 1:2] + steps[None, :] * inward[1]).astype(np.float32)
    profile = cv2.remap(grey, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    ends = max(2, len(steps) // 6)
    dark, lit = profile[:, :ends].mean(axis=1), profile[:, -ends:].mean(axis=1)
    points = []
    for row, low, high, origin in zip(profile, dark, lit, base):
        if high - low < 12:
            continue                          # no clear edge here (a notch, a reflection)
        half = (low + high) / 2
        above = np.nonzero(row >= half)[0]
        if not len(above) or above[0] == 0:
            continue
        i = above[0]
        step = steps[i - 1] + 0.5 * (half - row[i - 1]) / max(row[i] - row[i - 1], 1e-6)
        points.append(origin + step * inward)
    if len(points) < LEVEL_SAMPLES // 2:
        return None
    points = np.asarray(points, np.float32)
    vx, vy, x0, y0 = cv2.fitLine(points, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    return np.array([x0, y0], np.float64), np.array([vx, vy], np.float64)


def _meet(a, b):
    """Where two lines (point, direction) cross."""
    (p, d), (q, e) = a, b
    t = np.linalg.solve(np.array([d, -e]).T, q - p)[0]
    return p + t * d


def measure_level(rgb: np.ndarray, frame: Frame) -> Level | None:
    """How square the camera is to the opening ``frame`` found in ``rgb`` (the whole picture, not reduced): the
    opening's four edges located to a fraction of a pixel, and the corners where they meet."""
    import cv2
    h, w = rgb.shape[:2]
    grey = cv2.GaussianBlur(rgb.max(axis=2), (5, 5), 0).astype(np.float32)
    rough = np.array([(x * w, y * h) for x, y in frame.corners], np.float64)
    centre = rough.mean(axis=0)
    search = max(6.0, LEVEL_SEARCH * max(w, h))
    lines = []
    for index in range(4):
        start, end = rough[index], rough[(index + 1) % 4]
        normal = np.array([-(end - start)[1], (end - start)[0]])
        normal /= max(np.linalg.norm(normal), 1e-9)
        if np.dot(centre - (start + end) / 2, normal) < 0:
            normal = -normal
        line = _edge_line(grey, start, end, normal, search)
        if line is None:
            return None
        lines.append(line)
    try:
        corners = np.array([_meet(lines[index - 1], lines[index]) for index in range(4)])
    except np.linalg.LinAlgError:
        return None
    if min(np.linalg.norm(corners[(i + 1) % 4] - corners[i]) for i in range(4)) <= 0:
        return None
    return Level(tuple((float(x) / w, float(y) / h) for x, y in corners), w / h)


def describe_level(level: Level) -> str:
    """What to correct, in words."""
    parts = []
    for value, near, far in ((level.across, "left", "right"), (level.along, "top", "bottom")):
        if abs(value) < LEVEL_EDGE:
            continue
        parts.append(f"{near if value > 0 else far} side nearer {abs(value):.2f}°")
    return "square to the film" if not parts else "   ".join(parts)


class SteadyLevel:
    """The level over the last few live-view frames: a single frame's noise is a few hundredths of a degree."""

    def __init__(self, frames: int = 8):
        self.frames = frames
        self.seen = []

    def reset(self):
        self.seen = []

    def __call__(self, level: Level | None) -> Level | None:
        if level is None:
            self.seen = []
            return None
        self.seen = (self.seen + [level])[-self.frames:]
        corners = np.mean([one.corners for one in self.seen], axis=0)
        return Level(tuple((float(x), float(y)) for x, y in corners), level.aspect)


class Steady:
    """A running average of the frames found, so the box does not shimmer with the live view's noise."""

    def __init__(self):
        self.frame: Frame | None = None

    def reset(self):
        self.frame = None

    def __call__(self, found: Frame | None) -> Frame | None:
        last = self.frame
        if found is None or last is None or max(abs(a - b) for p, q in zip(found.corners, last.corners)
                                                 for a, b in zip(p, q)) > JUMP:
            self.frame = found
            return found
        mix = lambda a, b: b + SMOOTHING * (a - b)                 # noqa: E731
        self.frame = Frame(tuple((mix(p[0], q[0]), mix(p[1], q[1])) for p, q in zip(found.corners, last.corners)),
                           mix(found.tilt, last.tilt), mix(found.fill, last.fill))
        return self.frame


def describe(frame: Frame, tilt: float | None = None, offset=None) -> str:
    """What to correct, in words: the tilt and where the frame sits."""
    tilt = frame.tilt if tilt is None else tilt
    dx, dy = frame.offset if offset is None else offset
    parts = [f"tilt {tilt:+.1f}°"]
    if abs(dx) >= LEVEL_OFFSET / 2:
        parts.append(f"{abs(dx) * 100:.1f} % {'right' if dx > 0 else 'left'}")
    if abs(dy) >= LEVEL_OFFSET / 2:
        parts.append(f"{abs(dy) * 100:.1f} % {'low' if dy > 0 else 'high'}")
    parts.append(f"fills {frame.fill * 100:.0f} %")
    return "   ".join(parts)
