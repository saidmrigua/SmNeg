# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's click tools: grey, black, analysis area and film base, picked on the picture."""
from __future__ import annotations

import numpy as np

from PySide6.QtWidgets import QMessageBox

from . import scientific as sc, tone_curve as tone_adjust
from .crop import apply_crop, straighten_image


class PickersPart:
    """The main window's click tools: grey, black, analysis area and film base, picked on the picture."""

    def start_pick(self, kind):
        item = self.current_item()
        if item is None:
            return
        if self.engine != "scientific":
            QMessageBox.information(self, "Pickers", "The grey and film-base pickers need the Scientific engine "
                                                     "(ENGINE menu).")
            return
        if self.stack.currentIndex() == 0:
            self.switch_to_large_view(self.current_idx)
        self.pick_kind = kind
        self.chart_points = []
        self.large_preview.canvas.set_pick_mode(True)
        if kind == "chart":
            self.statusBar().showMessage(
                "Click the centres of the 4 corner patches of the chart (dark skin, bluish green, white, black), "
                "in any order  ·  1/4  ·  Esc cancels")
            return
        if kind == "area":
            self.statusBar().showMessage("Analysis area: click one corner of the part of the picture that should "
                                         "set the exposure and contrast  ·  1/2  ·  Esc cancels")
            return
        what = {"grey": "a neutral grey or white (not clipped, not deep shadow)",
                "black": "the darkest thing in the picture, which should be black"}.get(
                    kind, "the clear film between the frames (rebate), not the bare light")
        self.statusBar().showMessage(f"Click {what}  ·  Esc cancels")

    def cancel_pick(self):
        self.pick_kind = None
        self.large_preview.canvas.set_pick_mode(False)
        self.statusBar().showMessage("Pick cancelled", 2000)

    def source_point(self, item, u, v):
        """Point (u, v, 0..1) of the displayed frame -> (x, y) pixel of the scan (item.base_positive).

        A grid of source coordinates goes through exactly the geometry of the rendering
        (mirror, rotation, auto-crop, straighten, manual crop), so the mapping cannot drift from it."""
        h, w = item.base_positive.shape[:2]
        ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
        grid = np.dstack([xs, ys, np.zeros_like(xs)])
        if item.mirror:
            grid = np.fliplr(grid)
        steps = (item.rotation % 360) // 90
        if steps:
            grid = np.rot90(grid, -steps)
        if item.auto_crop and item.manual_crop is None:
            gh, gw = grid.shape[:2]
            grid = grid[int(gh * 0.05):int(gh * 0.95), int(gw * 0.05):int(gw * 0.95)]
        grid = apply_crop(straighten_image(np.ascontiguousarray(grid), item.straighten), item.manual_crop)
        gh, gw = grid.shape[:2]
        x, y = grid[min(gh - 1, int(v * gh)), min(gw - 1, int(u * gw)), :2]
        return int(np.clip(round(float(x)), 0, w - 1)), int(np.clip(round(float(y)), 0, h - 1))

    def pick_region(self, item, x, y):
        h, w = item.base_positive.shape[:2]
        r = max(2, round(self.PICK_RADIUS * max(h, w)))
        return slice(max(0, y - r), min(h, y + r + 1)), slice(max(0, x - r), min(w, x + r + 1))

    def on_point_picked(self, u, v):
        kind, self.pick_kind = self.pick_kind, None
        item = self.current_item()
        if kind is None or item is None or self.engine != "scientific":
            return
        x, y = self.source_point(item, u, v)
        if kind == "chart":
            self.chart_points.append((x, y))
            if len(self.chart_points) < 4:
                self.pick_kind = "chart"
                self.large_preview.canvas.set_pick_mode(True)
                self.statusBar().showMessage(
                    f"Corner patch {len(self.chart_points) + 1}/4 of the chart  ·  Esc cancels")
                return
            points, self.chart_points = self.chart_points, []
            self.calibrate_film_from_chart(item, points)
            return
        if kind == "area":
            self.chart_points.append((x, y))
            if len(self.chart_points) < 2:
                self.pick_kind = "area"
                self.large_preview.canvas.set_pick_mode(True)
                self.statusBar().showMessage("Analysis area: now the opposite corner  ·  2/2  ·  Esc cancels")
                return
            points, self.chart_points = self.chart_points, []
            self.apply_area_pick(item, points)
            return
        region = self.pick_region(item, x, y)
        if kind == "grey":
            self.apply_grey_pick(item, region)
        elif kind == "black":
            self.apply_black_pick(item, region)
        else:
            self.apply_base_pick(item, region)

    def apply_grey_pick(self, item, region):
        values = item.base_positive[region]
        params = self.frame_params(item)
        level = sc.region_log_exposure(item.base_positive, params, region)
        if values.max() >= sc.SATURATED or level[1] < -1.6 or level[1] > 1.2:
            self.statusBar().showMessage("Pick a mid-tone grey: this point is clipped, too dark or too bright.", 6000)
            return
        picked = [float(v) for v in np.median(values.reshape(-1, 3), axis=0)]
        picks = ((item.grey_picks or []) + [picked])[-self.MAX_GREY_PICKS:]
        self.begin_edit()
        if len(picks) == 1:      # one grey: an offset, shown on the C and Y keys
            cyan, magenta, yellow = sc.neutral_points(item.base_positive, params, region, item.magenta)
            clipped = any(abs(value) > 50 for value in (cyan, yellow))
            item.cyan, item.yellow = max(-50, min(50, cyan)), max(-50, min(50, yellow))
            item.grey_picks = picks
            self.refresh_current_view()
            message = (f"Grey set: C{item.cyan:+d} M{item.magenta:+d} Y{item.yellow:+d}"
                       + ("  (limited to ±50)" if clipped else "")
                       + "  ·  N on a lighter or darker grey also corrects highlights and shadows")
        else:                    # several greys: offset and tilt of the red and blue layers (not on the keys)
            if len(item.grey_picks or []) < 2:      # the first pick sat on the C and Y keys: now in the balance
                item.cyan = item.yellow = item.magenta
            item.grey_picks = picks                 # later picks keep the keys: trims made by hand since
            balance = self.frame_params(item).balance
            self.refresh_current_view()
            tilted = balance is not None and (abs(balance[0] - 1) > 1e-6 or abs(balance[2] - 1) > 1e-6)
            message = (f"{len(picks)} greys: balance and tilt set (R ×{balance[0]:.3f}, B ×{balance[2]:.3f})" if tilted
                       else f"{len(picks)} greys of similar brightness: balance set; pick a much lighter or darker "
                            "grey to correct the tilt")
            message += "  ·  ⇧N clears the grey picks"
        self.statusBar().showMessage(message, 8000)

    MAX_GREY_PICKS = 5

    def apply_black_pick(self, item, region):
        """The black point from a click: what the frame shows there before its tone adjustments (shadows,
        highlights, curve, colour by range) becomes black, each channel from its own value."""
        params = self.frame_params(item)
        shown = sc.render(np.ascontiguousarray(item.base_positive[region]), params, cyan=item.cyan,
                          magenta=item.magenta, yellow=item.yellow, density=item.density, contrast=item.contrast,
                          saturation=item.saturation, profile=item.tone_profile, camera_matrix=self._camera_matrix,
                          output_float=True, denoise=False)
        picked = np.median(shown.reshape(-1, 3), axis=0)
        if picked.max() > tone_adjust.BLACK_LIMIT:
            self.statusBar().showMessage("Pick something dark: this point is too bright to be the picture's black.", 6000)
            return
        if picked.max() < 1 / 255:
            self.statusBar().showMessage("This point is black already.", 5000)
            return
        self.begin_edit()
        item.black = [round(float(v), 4) for v in picked]
        self.refresh_current_view()
        levels = " ".join(f"{name}{round(float(v) * 255)}" for name, v in zip("RGB", picked))
        self.statusBar().showMessage(f"Black set from {levels} (of 255)  ·  ⌘G gives it to the whole roll  ·  "
                                     "⇧G removes it", 9000)

    def apply_area_pick(self, item, points):
        """The analysis area from two clicks (opposite corners, on the scan): the frame's exposure and contrast
        are read from that part of the picture alone. Nothing is cropped."""
        h, w = item.base_positive.shape[:2]
        (xa, ya), (xb, yb) = points
        area = [round(min(xa, xb) / w, 4), round(min(ya, yb) / h, 4),
                round(min(1.0, (max(xa, xb) + 1) / w), 4), round(min(1.0, (max(ya, yb) + 1) / h), 4)]
        if area[2] - area[0] < sc.MIN_AREA or area[3] - area[1] < sc.MIN_AREA:
            self.statusBar().showMessage("That area is too small to read the picture from: click two corners "
                                         "further apart.", 7000)
            return
        self.begin_edit()
        item.analysis = area
        self.refresh_current_view()
        part = round(100 * (area[2] - area[0]) * (area[3] - area[1]))
        self.statusBar().showMessage(f"Analysis area set: exposure and contrast are read from {part} % of the "
                                     "scan (the picture is not cropped)  ·  ⇧I removes it", 9000)

    def clear_area_pick(self):
        item = self.current_item()
        if item is None or not item.analysis:
            return
        self.begin_edit()
        item.analysis = None
        self.refresh_current_view()
        self.statusBar().showMessage("Analysis area removed: the frame is read from its centre again", 5000)

    def black_to_roll(self):
        """⌘G: this frame's black point for every frame of its roll (the same film, shot and lit the same way:
        the same black). Without one on this frame, the roll's are removed. One undo step."""
        item = self.current_item()
        if item is None:
            return
        black = list(item.black) if item.black else None
        entries = []
        for other in self.items:
            if other is item or other.roll != item.roll or (other.black or None) == black:
                continue
            entries.append((other, self.snapshot(other)))
            other.black = list(black) if black else None
        if entries:
            self.push_undo_group(entries)
            self.zoom_cache = None
            self.refresh_current_view()
            self.session_timer.start()
        count = len(entries)
        self.statusBar().showMessage(
            (f"Black point of this frame given to {count} other frame{'s' if count != 1 else ''} of roll "
             f"{item.roll + 1}." if black else
             f"Black point removed from {count} frame{'s' if count != 1 else ''} of roll {item.roll + 1}.")
            if count else "The frames of this roll already have this frame's black point.", 9000)

    def clear_black_pick(self):
        item = self.current_item()
        if item is None or not item.black:
            return
        self.begin_edit()
        item.black = None
        self.refresh_current_view()
        self.statusBar().showMessage("Black pick removed", 4000)

    def clear_grey_picks(self):
        item = self.current_item()
        if item is None or not item.grey_picks:
            return
        self.begin_edit()
        item.grey_picks = None
        item.cyan = item.yellow = item.magenta
        self.refresh_current_view()
        self.statusBar().showMessage("Grey picks cleared", 4000)

    def release_print_lock(self):
        """Back to the frame's own metering after settings were pasted on it."""
        item = self.current_item()
        if item is None or not item.print_lock:
            return
        self.begin_edit()
        item.print_lock = None
        self.refresh_current_view()
        self.statusBar().showMessage("Pasted print settings released: the frame is metered on its own again", 5000)

    def apply_base_pick(self, item, region):
        values = item.base_positive[region].reshape(-1, 3)
        if values.max() >= sc.SATURATED:
            self.statusBar().showMessage("This point is clipped (bare light?). Pick the clear film instead.", 6000)
            return
        base = np.median(values, axis=0)
        orange = np.log10(base[2]) - np.log10(base[0])
        stats = self.ensure_stats(item)
        mono = stats is not None and stats.mono
        frame = np.log10(np.clip(item.base_positive.reshape(-1, 3), 1e-5, None))
        film = frame[frame.max(-1) < np.log10(sc.SATURATED)]
        if not mono:   # compare with film only: bare light (no orange mask) is always clearer
            film = film[np.abs((film[:, 2] - film[:, 0]) - orange) < 0.35]
        clearer = np.mean(np.all(film > np.log10(base) + 0.03, axis=-1)) if len(film) else 0.0
        if clearer > 0.01 or (not mono and orange > -0.15):
            reason = ("Parts of the film are clearer than this point" if clearer > 0.01
                      else "This point has no orange mask (bare light?)")
            if QMessageBox.question(self, "Film base", f"{reason}. Use it as the film base anyway?") \
                    != QMessageBox.StandardButton.Yes:
                return
        self.begin_edit()
        item.base_pick = [float(v) for v in base]
        h, w = item.base_positive.shape[:2]
        rows, cols = region
        item.base_pick_at = [cols.start / w, rows.start / h, cols.stop / w, rows.stop / h]
        self.refresh_current_view()
        self.statusBar().showMessage(
            "Film base set from this frame: used here and for the frames of the roll without a visible rebate "
            "(⇧B = automatic).", 8000)
