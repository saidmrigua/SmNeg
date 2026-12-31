# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""What the main window changes on a frame: colour, density, turn, mirror, crop, Pass, Hold, copy and paste."""
from __future__ import annotations

import copy
import dataclasses
import numpy as np

from PySide6.QtWidgets import QMessageBox

from . import auto_crop, orientation
from .crop import from_source_bounds, reorient


class FrameEditPart:
    """What the main window changes on a frame: colour, density, turn, mirror, crop, Pass, Hold, copy and paste."""

    def adjust_color(self, chan: str, delta: int):
        item = self.current_item()
        if not item:
            return
        self.begin_edit("color")
        if chan == "C":
            item.cyan = max(-50, min(50, item.cyan + delta))
        elif chan == "M":
            item.magenta = max(-50, min(50, item.magenta + delta))
        elif chan == "Y":
            item.yellow = max(-50, min(50, item.yellow + delta))
        self.refresh_current_view()

    def clear_color(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            item.cyan = 0
            item.magenta = 0
            item.yellow = 0
            self.refresh_current_view()

    def adjust_density(self, delta: int):
        item = self.current_item()
        if item:
            self.begin_edit("density")
            item.density = max(-50, min(50, item.density + delta))
            self.refresh_current_view()

    def clear_density(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            item.density = 0
            self.refresh_current_view()

    def adjust_contrast(self, delta: float):
        item = self.current_item()
        if item:
            self.begin_edit("contrast")
            item.contrast = max(0.5, min(2.0, round(item.contrast + delta, 2)))
            self.refresh_current_view()

    def adjust_saturation(self, delta: float):
        item = self.current_item()
        if item:
            self.begin_edit("saturation")
            item.saturation = max(0.0, min(2.0, round(item.saturation + delta, 2)))
            self.refresh_current_view()

    @staticmethod
    def set_orientation(item, rotation, mirror):
        """Change rotation / mirror and move the manual crop and the straighten angle with the picture content,
        so the crop keeps framing the same part of the scene."""
        rotation %= 360
        item.manual_crop, item.straighten = reorient(
            item.manual_crop, item.straighten, (item.rotation, item.mirror), (rotation, mirror))
        item.rotation, item.mirror = rotation, mirror

    def upright_turn(self, item):
        """(degrees clockwise that put this frame upright, whether that is sure), judged on the picture as it is
        inverted now, before any rotation."""
        plain = dataclasses.replace(item, rotation=0, auto_crop=False, manual_crop=None, straighten=0.0, sharpness=0)
        try:
            picture = self.render_frame(plain, item.base_positive)
        except Exception:                 # a frame that cannot be drawn is not turned
            return 0, False
        if picture is None or picture.dtype != np.uint8:
            return 0, False
        return orientation.upright_turn(picture)

    def auto_rotate_new(self, item):
        """A frame that just came in: upright, when Auto rotate is on and the picture says which way is up."""
        if not self.chk_auto_rotate.isChecked() or item.rotation or item.base_positive is None:
            return
        turn, sure = self.upright_turn(item)
        if sure and turn:
            item.rotation = turn

    def picture_crop(self, item):
        """The crop of a frame to its picture, as the frame is shown (turned, mirrored), or None when the picture
        is not found for sure. Scientific engine: the scan's own values are needed. A frame whose picture cannot
        be told by itself (a dark one, a part left unexposed) takes the box of the frames beside it."""
        if self.engine != "scientific" or item.base_positive is None:
            return None
        box = self.found_picture(item) or self.usual_picture(item)
        return None if box is None else list(from_source_bounds(box, item.rotation, item.mirror))

    def found_picture(self, item):
        """The picture found in a frame's own scan (parts of the scan as it was taken), or None. Kept: the scan
        does not change."""
        if item.base_positive is None:
            return None
        known = self.__dict__.setdefault("found_boxes", {})
        key = (id(item), item.base_positive.shape)
        if key not in known:
            stats = self.ensure_stats(item)
            known[key] = None if stats is None else auto_crop.find_picture(item.base_positive, stats.base)
        return known[key]

    USUAL_NEAR = 8          # frames each side looked at for the usual box
    USUAL_TAKEN = 3         # ... the nearest of them that are used (the film does not sit the same all along a roll)

    def usual_picture(self, item):
        """The picture placed by the frames nearest to this one in the roll: by their size where a part of its own
        edges is seen, else the box they share, when it can be this frame's too."""
        items = list(getattr(self, "items", ()))
        at = next((index for index, other in enumerate(items) if other is item), None)
        if at is None:
            return None
        first = max(0, at - self.USUAL_NEAR)
        near = sorted((index for index in range(first, min(len(items), at + self.USUAL_NEAR + 1))
                       if index != at and items[index].base_positive is not None
                       and items[index].base_positive.shape == item.base_positive.shape
                       and getattr(items[index], "roll", None) == getattr(item, "roll", None)),
                      key=lambda index: abs(index - at))
        near = [items[index] for index in near]
        boxes = [box for box in map(self.found_picture, near) if box is not None][:self.USUAL_TAKEN]
        size, box = auto_crop.usual_size(boxes), auto_crop.usual_box(boxes)
        stats = self.ensure_stats(item) if size is not None or box is not None else None
        if stats is None:
            return None
        if size is not None:                    # a side or two of its own are seen: the film may have moved along
            placed = auto_crop.find_picture(item.base_positive, stats.base, size)
            if placed is not None:
                return placed
        return box if box is not None and auto_crop.box_fits(item.base_positive, stats.base, box) else None

    def auto_crop_new(self, item):
        """A frame that just came in: cropped to its picture, when Crop on import is on and the picture is found
        for sure. A frame already cropped by hand is left alone."""
        if not self.chk_auto_crop.isChecked() or item.manual_crop is not None:
            return
        crop = self.picture_crop(item)
        if crop is not None:
            item.manual_crop = crop

    def auto_crop_frames(self):
        """AUTO CROP: every frame of the project that has no crop yet is cropped to its picture, where it is
        found for sure. One undo step."""
        if self.engine != "scientific":
            self.statusBar().showMessage("Auto crop needs the Scientific engine (ENGINE menu).", 8000)
            return
        entries, cropped, whole, mine = [], 0, 0, 0
        for item in self.items:
            if item.manual_crop is not None:
                mine += 1
                continue
            if item.base_positive is None:
                continue
            crop = self.picture_crop(item)
            if crop is None:
                whole += 1
                continue
            entries.append((item, self.snapshot(item)))
            item.manual_crop = crop
            cropped += 1
        if entries:
            self.push_undo_group(entries)
            self.zoom_cache = None
            self.refresh_current_view()
            self.session_timer.start()
        self.statusBar().showMessage(
            f"Auto crop: {cropped} frame{'s' if cropped != 1 else ''} cropped to the picture"
            + (f", {whole} left whole (the picture is not told for sure: Manual Crop, K)" if whole else "")
            + (f", {mine} already cropped" if mine else "") + ".", 10000)

    def auto_rotate_frames(self):
        """AUTO ROTATE: every frame of the project that has not been turned by hand is put upright where the
        picture says which way is up. One undo step."""
        entries, turned, unsure = [], 0, 0
        for item in self.items:
            if item.rotation or item.base_positive is None:
                continue
            turn, sure = self.upright_turn(item)
            if not sure:
                unsure += 1
            elif turn:
                entries.append((item, self.snapshot(item)))
                self.set_orientation(item, turn, item.mirror)
                turned += 1
        if entries:
            self.push_undo_group(entries)
            self.zoom_cache = None
            self.refresh_current_view()
            self.session_timer.start()
        self.statusBar().showMessage(
            f"Auto rotate: {turned} frame{'s' if turned != 1 else ''} turned upright"
            + (f", {unsure} left as they are (no clear sky to go by: use ← / →)" if unsure else "") + ".", 9000)

    def rotate_cw(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            self.set_orientation(item, item.rotation + 90, item.mirror)
            self.refresh_current_view()

    def rotate_ccw(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            self.set_orientation(item, item.rotation - 90, item.mirror)
            self.refresh_current_view()

    def toggle_mirror(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            # the mirror is stored on the unrotated frame: on a frame turned 90 or 270 degrees it would flip
            # top to bottom, so half a turn is added and the picture always flips left to right as seen
            turn = 180 if item.rotation % 180 else 0
            self.set_orientation(item, item.rotation + turn, not item.mirror)
            self.refresh_current_view()

    SAME_CROP = 0.01        # a crop this near to the one Auto Crop gives (part of the scan) is Auto Crop's own

    def toggle_auto_crop(self):
        """C: this frame cropped to its picture, and the whole scan again when it is. The Classic engine knows no
        film base to find the picture by: it trims the same part off every side."""
        item = self.current_item()
        if item is None:
            return
        crop = self.picture_crop(item) if not item.auto_crop else None
        if item.manual_crop is not None and (
                crop is None or max(abs(a - b) for a, b in zip(crop, item.manual_crop)) > self.SAME_CROP):
            self.statusBar().showMessage(          # never discard a crop the user drew
                "This frame has a manual crop: auto-crop is not applied. Press K to change or remove it.", 6000)
            return
        if self.engine == "scientific" and not item.auto_crop and crop is None:
            self.statusBar().showMessage(
                "Auto crop: this frame is left whole (the picture is not told for sure: Manual Crop, K).", 8000)
            return
        self.begin_edit()
        if self.engine != "scientific" or item.auto_crop:
            item.auto_crop = not item.auto_crop
        else:
            item.manual_crop = crop if item.manual_crop is None else None
        self.zoom_cache = None
        self.refresh_current_view()

    def toggle_clipping(self):
        item = self.current_item()
        if item:
            item.show_clipping = not item.show_clipping
            self.refresh_current_view()

    def toggle_pass(self):
        item = self.current_item()
        if item:
            self.begin_edit()
            item.is_passed = not item.is_passed
            self.refresh_current_view()

    def toggle_hold(self):
        item = self.current_item()
        if not item:
            return
        if self.held_settings is None:
            self.held_settings = {
                "cyan": item.cyan,
                "magenta": item.magenta,
                "yellow": item.yellow,
                "density": item.density,
                "contrast": item.contrast,
                "saturation": item.saturation,
                "sharpness": item.sharpness,
                "tone_profile": item.tone_profile,
                "auto_print": item.auto_print,
                "rotation": item.rotation,
                "mirror": item.mirror,
                "auto_crop": item.auto_crop
            }
            changed = self.apply_held_settings(range(self.current_idx + 1, len(self.items)))
            self.statusBar().showMessage(
                f"HOLD on · settings of frame #{item.index + 1:02d} applied to {changed} following frame(s)"
                + (" (undo restores them)" if changed else ""), 5000)
        else:
            self.held_settings = None
        self.update_info_bar()

    def apply_held_settings(self, indices) -> int:
        """Copy the held settings to the given frames as one undo step. Returns the number of frames changed."""
        if not self.held_settings:
            return 0
        frames = [self.items[idx] for idx in indices]
        snapshots = [(f, self.snapshot(f)) for f in frames]
        for f in frames:
            f.cyan = self.held_settings["cyan"]
            f.magenta = self.held_settings["magenta"]
            f.yellow = self.held_settings["yellow"]
            f.density = self.held_settings["density"]
            f.contrast = self.held_settings["contrast"]
            f.saturation = self.held_settings["saturation"]
            f.sharpness = self.held_settings["sharpness"]
            f.tone_profile = self.held_settings["tone_profile"]
            f.auto_print = self.held_settings["auto_print"]
            self.set_orientation(f, self.held_settings["rotation"], self.held_settings["mirror"])
            f.auto_crop = self.held_settings["auto_crop"]
        changed = [(f, saved) for f, saved in snapshots if self.snapshot(f) != saved]
        self.last_edit = None
        self.push_undo_group(changed)
        self.refresh_current_view()
        return len(changed)

    def copy_settings(self):
        item = self.current_item()
        if item:
            self.copied_settings = {
                "cyan": item.cyan,
                "magenta": item.magenta,
                "yellow": item.yellow,
                "density": item.density,
                "contrast": item.contrast,
                "saturation": item.saturation,
                "sharpness": item.sharpness,
                "tone_profile": item.tone_profile,
                "auto_print": item.auto_print,
                "rotation": item.rotation,
                "mirror": item.mirror,
                "auto_crop": item.auto_crop,
                "shadows": item.shadows,
                "highlights": item.highlights,
                "curve": [list(p) for p in item.curve] if item.curve else None,
                "balance": list(item.balance) if item.balance else None,
                "skin": item.skin,
                "black": list(item.black) if item.black else None,
                # Scientific engine: exposure, contrast and balance are measured on each frame, so the keys
                # alone would not give the same picture; the measured print settings travel with them
                "print_lock": self.print_settings(item),
                "source": item.index,
            }
            QMessageBox.information(self, "Copied", f"Settings for frame #{item.index + 1:02d} copied.")

    def paste_settings(self):
        item = self.current_item()
        if item and self.copied_settings:
            self.begin_edit()
            item.cyan = self.copied_settings["cyan"]
            item.magenta = self.copied_settings["magenta"]
            item.yellow = self.copied_settings["yellow"]
            item.density = self.copied_settings["density"]
            item.contrast = self.copied_settings["contrast"]
            item.saturation = self.copied_settings["saturation"]
            item.sharpness = self.copied_settings["sharpness"]
            item.tone_profile = self.copied_settings["tone_profile"]
            item.auto_print = self.copied_settings["auto_print"]
            self.set_orientation(item, self.copied_settings["rotation"], self.copied_settings["mirror"])
            item.auto_crop = self.copied_settings["auto_crop"]
            item.shadows = self.copied_settings.get("shadows", 0)
            item.highlights = self.copied_settings.get("highlights", 0)
            item.curve = self.copied_settings.get("curve")
            item.balance = self.copied_settings.get("balance")
            item.skin = self.copied_settings.get("skin", 0)
            item.black = self.copied_settings.get("black")
            lock = self.copied_settings.get("print_lock")
            if lock is not None and self.engine == "scientific":
                item.print_lock = copy.deepcopy(lock)
                item.grey_picks = None          # the copied balance replaces this frame's own grey picks
                self.statusBar().showMessage(
                    f"Pasted: printed like frame #{self.copied_settings['source'] + 1:02d} (same exposure, contrast "
                    "and colour)  ·  ⇧⌘V meters the frame on its own again", 8000)
            self.refresh_current_view()
