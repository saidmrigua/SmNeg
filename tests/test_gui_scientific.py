"""Scientific engine through the real window: pickers, Auto print, profiles, HOLD, import (offscreen Qt)."""
import os
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from smneg import session, window
from smneg.export import save_image
from smneg.models import FrameItem


@pytest.fixture
def gui(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    private = lambda: QSettings(str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat)
    monkeypatch.setattr(window, 'app_settings', private)
    monkeypatch.setattr(session, 'app_settings', private)
    monkeypatch.setattr(window.SMnegWindow, 'restore_startup', lambda self: None)
    widget = window.SMnegWindow()
    widget.show()
    app.processEvents()
    yield app, widget
    widget.session_timer.stop()
    widget.hot_timer.stop()
    widget.close()
    app.processEvents()


def _roll(tmp_path, count=4):
    base = np.random.default_rng(5).random((30, 40, 3), dtype=np.float32)
    return [FrameItem(i, str(tmp_path / f'f{i}.nef'), base) for i in range(count)]


def test_hold_keeps_edits_on_the_current_frame(gui, tmp_path):
    _, widget = gui
    widget.items = _roll(tmp_path)
    widget.adjust_color('C', 3)
    widget.toggle_hold()
    widget.adjust_color('C', 1)
    widget.adjust_density(5)
    assert widget.items[0].cyan == 4
    assert widget.items[0].density == 5


def test_hold_copies_settings_forward_as_one_undo_step(gui, tmp_path):
    _, widget = gui
    widget.items = _roll(tmp_path)
    widget.items[3].magenta = -2                       # an individual correction on a later frame
    widget.current_idx = 1
    widget.adjust_color('Y', 2)
    widget.rotate_cw()
    widget.toggle_hold()
    assert [f.yellow for f in widget.items] == [0, 2, 2, 2]
    assert [f.rotation for f in widget.items] == [0, 90, 90, 90]
    assert widget.items[3].magenta == 0
    widget.undo()                                      # restores frames 2 and 3 together
    assert [f.yellow for f in widget.items] == [0, 2, 0, 0]
    assert widget.items[3].magenta == -2 and widget.items[2].rotation == 0
    widget.redo()
    assert [f.yellow for f in widget.items] == [0, 2, 2, 2]


def test_hold_off_does_not_touch_other_frames(gui, tmp_path):
    _, widget = gui
    widget.items = _roll(tmp_path)
    widget.toggle_hold()
    widget.toggle_hold()
    assert widget.held_settings is None
    widget.adjust_color('M', 1)
    assert [f.magenta for f in widget.items] == [1, 0, 0, 0]


def _synthetic_negatives(folder, count=3):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, scene
    tifffile = pytest.importorskip('tifffile')
    paths = []
    for i in range(count):
        refl, _, rebate = scene(('balanced', 'warm', 'cool')[i], np.random.default_rng(i), 240, 360, small_wedge=True)
        raw = expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['D65'])
        path = folder / f'neg{i}.tif'
        tifffile.imwrite(path, np.rint(raw * 65535).astype(np.uint16), photometric='rgb')
        paths.append(path)
    return paths


def test_scientific_engine_import_render_and_tagged_export(gui, tmp_path):
    from PIL import Image
    tifffile = pytest.importorskip('tifffile')
    _, widget = gui
    assert widget.engine == 'scientific'
    for path in _synthetic_negatives(tmp_path):
        assert widget.import_frame(str(path))
    widget.refresh_current_view()
    item = widget.items[0]
    assert item.stats.source == 'rebate'
    assert 'Base: rebate' in widget.lbl_info.text() and 'C+0 M+0 Y+0 D+0' in widget.lbl_info.text()
    preview = widget.render_item(item)
    assert preview.dtype == np.uint8 and preview.shape == (240, 360, 3)
    pixels = widget.render_frame(item, item.base_positive, output_16bit=True)
    assert pixels.dtype == np.uint16
    tiff, jpeg = tmp_path / 'out.tif', tmp_path / 'out.jpg'
    save_image(tiff, pixels, None, file_format='tiff')
    save_image(jpeg, preview, None)
    with tifffile.TiffFile(tiff) as image:
        assert 34675 in image.pages[0].tags                 # ICC profile tag
    with Image.open(jpeg) as image:
        assert image.info.get('icc_profile')


def test_sessions_remember_the_engine(gui, tmp_path):
    _, widget = gui
    widget.apply_session_engine({'frames': [{'path': 'x.nef'}]})   # saved before the engine existed
    assert widget.engine == 'classic' and widget.engine_box.currentData() == 'classic'
    widget.apply_session_engine({'engine': 'scientific', 'frames': [{'path': 'x.nef'}]})
    assert widget.engine == 'scientific'
    session.write_project(tmp_path, [], 0, 0, {}, '', {}, 'scientific')
    assert session.read_project(tmp_path)['engine'] == 'scientific'
    with pytest.raises(ValueError):
        session.validate_session({'engine': 'magic'})


@pytest.mark.parametrize('rotation, mirror, auto_crop, crop, straighten', [
    (0, False, False, None, 0.0),
    (90, False, False, None, 0.0),
    (180, True, False, None, 0.0),
    (270, False, True, None, 0.0),
    (90, True, False, (0.1, 0.2, 0.8, 0.9), 0.0),
    (0, False, False, (0.05, 0.1, 0.9, 0.95), 3.0),
])
def test_click_maps_to_the_right_scan_pixel(gui, rotation, mirror, auto_crop, crop, straighten):
    _, widget = gui
    values = np.full((120, 180, 3), 0.05, np.float32)
    values[:6] = values[-6:] = (0.6, 0.35, 0.15)              # rebate
    marker = (70, 50)                                          # x, y of a clear marker in the scan
    values[marker[1] - 3:marker[1] + 4, marker[0] - 3:marker[0] + 4] = (0.004, 0.002, 0.001)
    item = FrameItem(0, 'synthetic.tif', values, rotation=rotation, mirror=mirror, auto_crop=auto_crop,
                     manual_crop=crop, straighten=straighten)
    widget.items = [item]
    shown = widget.render_item(item).astype(int).sum(-1)
    ys, xs = np.nonzero(shown >= shown.max() - 30)            # densest spot -> brightest in the positive
    u, v = (xs.mean() + 0.5) / shown.shape[1], (ys.mean() + 0.5) / shown.shape[0]
    x, y = widget.source_point(item, u, v)
    assert abs(x - marker[0]) <= 2 and abs(y - marker[1]) <= 2


def test_grey_pick_neutralizes_the_clicked_patch(gui, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, scene, srgb_to_lab
    _, widget = gui
    refl, boxes, rebate = scene('cool', np.random.default_rng(2), 300, 450, small_wedge=True)
    raw = expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['LED'])
    item = FrameItem(0, 'cool.tif', raw, cyan=7, yellow=-6)        # a visible cast to remove
    widget.items = [item]
    widget.switch_to_large_view(0)
    a, b, c, d = boxes[10]
    before = srgb_to_lab(widget.render_item(item)[a:b, c:d].reshape(-1, 3).mean(0) / 255)
    widget.pick_kind = 'grey'
    widget.on_point_picked((c + d) / 2 / 450, (a + b) / 2 / 300)
    after = srgb_to_lab(widget.render_item(item)[a:b, c:d].reshape(-1, 3).mean(0) / 255)
    assert np.hypot(after[1], after[2]) < 2.0 < np.hypot(before[1], before[2])   # keys are whole points
    widget.undo()
    assert (item.cyan, item.yellow) == (7, -6)


def test_base_pick_is_used_saved_and_undoable(gui, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, scene
    _, widget = gui
    refl, _, rebate = scene('balanced', np.random.default_rng(5), 300, 450, small_wedge=True)
    raw = expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['D65'])
    other = raw.copy()
    other[rebate] = raw[~rebate].max(0) * 0.98                 # second frame: rebate hidden
    first, second = FrameItem(0, 'a.tif', raw), FrameItem(1, 'b.tif', other)
    widget.items = [first, second]
    widget.session_folder = tmp_path
    widget.switch_to_large_view(0)
    widget.pick_kind = 'base'
    widget.on_point_picked(0.5, 4 / 300)                       # top rebate strip
    true_base = np.median(raw[rebate], axis=0)
    assert np.allclose(first.base_pick, true_base, rtol=0.01)
    assert 'Base: picked' in widget.lbl_info.text()
    assert np.allclose(widget.roll().base, true_base, rtol=0.01)  # the roll uses the picked base
    assert widget.persist_project()
    assert np.allclose(session.read_project(tmp_path)['frames'][0]['base_pick'], true_base, rtol=0.01)
    widget.undo()
    assert first.base_pick is None
    with pytest.raises(ValueError):
        session.validate_session({'frames': [{'path': 'x', 'base_pick': [0.5, -1, 0.2]}]})


def test_camera_profile_is_used_and_saved_with_the_session(gui, tmp_path):
    import json
    _, widget = gui
    profile = tmp_path / 'z8.json'
    profile.write_text(json.dumps({'camera_rgb_to_xyz_d50': [[2.15, 0.33, 0.09], [0.87, 1.37, -0.33],
                                                             [0.03, -0.24, 1.87]]}))
    paths = _synthetic_negatives(tmp_path, 1)
    assert widget.import_frame(str(paths[0]))
    widget.session_folder = tmp_path
    before = widget.render_item(widget.items[0]).copy()
    assert widget.set_camera_profile(str(profile))
    widget.refresh_current_view()
    assert 'Profile: z8' in widget.lbl_info.text() and widget.btn_profile.text() == 'z8'
    assert not np.array_equal(before, widget.render_item(widget.items[0]))
    assert session.read_project(tmp_path)['camera_profile'] == str(profile)
    widget.set_camera_profile('')
    np.testing.assert_array_equal(before, widget.render_item(widget.items[0]))
    widget.apply_session_engine({'engine': 'scientific', 'camera_profile': str(tmp_path / 'missing.json')})
    assert widget.camera_profile is None                                  # missing file: warned, not fatal


def test_film_calibration_from_a_colorchecker(gui, tmp_path, monkeypatch):
    from film_chart import chart_negative
    from smneg import film_profile as fp
    _, widget = gui
    raw, centres, _, _ = chart_negative('Portra-like', 'LED')
    item = FrameItem(0, str(tmp_path / 'chart.nef'), raw.astype(np.float32))
    widget.items = [item]
    widget.session_folder = tmp_path
    monkeypatch.setattr(window.SMnegWindow, 'film_profile_dir', staticmethod(lambda: tmp_path / 'profiles'))
    monkeypatch.setattr(window.QInputDialog, 'getText', staticmethod(lambda *a, **k: ('Portra test', True)))
    before = widget.render_item(item).copy()
    widget.start_pick('chart')
    h, w = raw.shape[:2]
    for index in (23, 0, 18, 5):                       # corner patches, any order
        x, y = centres[index]
        widget.on_point_picked((x + 0.5) / w, (y + 0.5) / h)
    assert widget.film_profile is not None and widget.film_profile.name == 'Portra test'
    saved = tmp_path / 'profiles' / 'Portra test.json'
    assert saved.is_file() and fp.load_film_profile(saved).delta_e_after < fp.load_film_profile(saved).delta_e_before
    widget.refresh_current_view()
    assert 'Film: Portra test' in widget.lbl_info.text() and widget.btn_film.text() == 'Portra test'
    assert not np.array_equal(before, widget.render_item(item))
    assert session.read_project(tmp_path)['film_profile'] == str(saved)
    widget.set_film_profile('')
    np.testing.assert_array_equal(before, widget.render_item(item))


def test_film_calibration_from_a_spyder_checkr(gui, tmp_path, monkeypatch):
    """The same four clicks on Datacolor's chart: it is told from a ColorChecker and held against its own colours."""
    from film_chart import chart_negative
    from smneg import film_profile as fp
    _, widget = gui
    raw, centres, _, _ = chart_negative('Portra-like', 'LED', chart=fp.SPYDER_CHECKR)
    widget.items = [FrameItem(0, str(tmp_path / 'chart.nef'), raw.astype(np.float32))]
    widget.session_folder = tmp_path
    shown = []
    monkeypatch.setattr(window.SMnegWindow, 'film_profile_dir', staticmethod(lambda: tmp_path / 'profiles'))
    monkeypatch.setattr(window.QInputDialog, 'getText',
                        staticmethod(lambda parent, title, label, **k: (shown.append(label), ('Spyder test', True))[1]))
    monkeypatch.setattr(window.QMessageBox, 'question',
                        staticmethod(lambda *a, **k: pytest.fail('a chart that is read asks nothing')))
    widget.start_pick('chart')
    assert 'corner patches of the chart' in widget.statusBar().currentMessage()
    h, w = raw.shape[:2]
    for index in (18, 5, 0, 23):
        x, y = centres[index]
        widget.on_point_picked((x + 0.5) / w, (y + 0.5) / h)
    assert shown and shown[0].startswith('Chart read: Spyder Checkr 24')
    assert widget.film_profile.chart == 'Spyder Checkr 24' and fp.read_well(widget.film_profile)
    assert 'Spyder Checkr 24' in widget.btn_film.toolTip()


def test_a_chart_that_was_not_read_makes_no_profile_unless_asked_to(gui, tmp_path, monkeypatch):
    from film_chart import chart_negative
    from smneg import film_profile as fp
    _, widget = gui
    answers, asked, warned = [window.QMessageBox.StandardButton.No, window.QMessageBox.StandardButton.Yes], [], []
    monkeypatch.setattr(window.SMnegWindow, 'film_profile_dir', staticmethod(lambda: tmp_path / 'profiles'))
    monkeypatch.setattr(window.QInputDialog, 'getText', staticmethod(lambda *a, **k: ('Kept anyway', True)))
    monkeypatch.setattr(window.QMessageBox, 'question',
                        staticmethod(lambda parent, title, text, *a, **k: (asked.append(text), answers.pop(0))[1]))
    monkeypatch.setattr(window.QMessageBox, 'warning',
                        staticmethod(lambda parent, title, text, *a, **k: warned.append(text)))

    def click(raw, centres, patches):
        widget.items = [FrameItem(0, str(tmp_path / 'chart.nef'), raw.astype(np.float32))]
        widget.session_folder = tmp_path
        widget.start_pick('chart')
        h, w = raw.shape[:2]
        for index in patches:
            x, y = centres[index]
            widget.on_point_picked((x + 0.5) / w, (y + 0.5) / h)

    # four inner patches instead of the corners: the fit ends on values no profile can hold, nothing is offered
    raw, centres, _, _ = chart_negative('Portra-like', 'LED')
    click(raw, centres, (7, 10, 16, 13))
    assert len(warned) == 1 and 'was not read' in warned[0] and 'No film profile was made' in warned[0]
    assert 'Spyder Checkr 24' in warned[0] and not asked
    assert widget.film_profile is None and not (tmp_path / 'profiles').exists()
    assert 'not read' in widget.statusBar().currentMessage() and widget.btn_film.text() == 'Auto'

    # a chart SMneg does not know (here: Datacolor's, with only the ColorChecker to read it as): a question, No first
    whole = fp.best_layout
    monkeypatch.setattr(fp, 'best_layout', lambda *a, **k: whole(*a, charts=(fp.COLORCHECKER,), **k))
    raw, centres, _, _ = chart_negative('Portra-like', 'LED', chart=fp.SPYDER_CHECKR)
    click(raw, centres, (0, 5, 23, 18))
    assert len(asked) == 1 and 'Keep it anyway?' in asked[0] and len(warned) == 1
    assert widget.film_profile is None and not (tmp_path / 'profiles').exists()
    click(raw, centres, (0, 5, 23, 18))                 # the same clicks, and this time a yes
    assert len(asked) == 2 and widget.film_profile is not None
    assert (tmp_path / 'profiles' / 'Kept anyway.json').is_file() and not fp.read_well(widget.film_profile)


def test_auto_print_switch(gui, tmp_path):
    _, widget = gui
    paths = _synthetic_negatives(tmp_path, 2)
    for path in paths:
        assert widget.import_frame(str(path))
    widget.refresh_current_view()
    item = widget.items[0]
    assert item.auto_print and 'Auto print' in widget.lbl_info.text()
    printed = widget.render_item(item).copy()
    widget.toggle_auto_print()
    assert not item.auto_print and 'Flat master' in widget.lbl_info.text()
    assert widget.btn_auto_print.text() == 'Auto Print' and not widget.btn_auto_print.isChecked()
    assert not np.array_equal(printed, widget.render_item(item))
    widget.undo()
    assert item.auto_print
    np.testing.assert_array_equal(printed, widget.render_item(item))


def test_folder_import_reads_in_parallel_and_reports_bad_files(gui, tmp_path, monkeypatch):
    _, widget = gui
    folder = tmp_path / 'roll'
    folder.mkdir()
    for path in _synthetic_negatives(folder, 3):
        assert path.exists()
    (folder / 'broken.tif').write_bytes(b'not a tiff')
    warnings = []
    monkeypatch.setattr(window.QFileDialog, 'getExistingDirectory', staticmethod(lambda *a, **k: str(folder)))
    monkeypatch.setattr(window.QMessageBox, 'warning', staticmethod(lambda *a, **k: warnings.append(a[2])))
    widget.select_roll_folder()
    assert [Path(item.path).name for item in widget.items] == ['neg0.tif', 'neg1.tif', 'neg2.tif']
    assert all(item.stats is not None for item in widget.items)
    assert warnings and 'broken.tif' in warnings[0]


def test_film_base_reference_is_used_saved_and_cleared(gui, tmp_path):
    import tifffile
    _, widget = gui
    paths = _synthetic_negatives(tmp_path, 2)
    for path in paths:
        assert widget.import_frame(str(path))
    leader_value = np.array([0.80, 0.36, 0.18], np.float32)
    leader = tmp_path / 'leader.tif'
    tifffile.imwrite(leader, np.rint(np.tile(leader_value, (80, 120, 1)) * 65535).astype(np.uint16), photometric='rgb')
    widget.session_folder = tmp_path
    assert widget.set_base_reference([str(leader)])
    np.testing.assert_allclose(widget.roll().base, leader_value, rtol=0.01)
    saved = session.read_project(tmp_path)['film_base_reference']
    assert saved['files'] == [str(leader)] and np.allclose(saved['base'], leader_value, rtol=0.01)
    widget.set_base_reference(None)
    assert widget.base_reference is None and 'film_base_reference' not in session.read_project(tmp_path)
    widget.apply_session_engine({'engine': 'scientific', 'film_base_reference': saved})     # reopening the session
    np.testing.assert_allclose(widget.base_reference, leader_value, rtol=0.01)
    with pytest.raises(ValueError):
        session.validate_session({'film_base_reference': {'files': [], 'base': [0.5, 'x', 0.2]}})


def test_meter_choice_changes_auto_print_and_is_saved(gui, tmp_path):
    _, widget = gui
    for path in _synthetic_negatives(tmp_path, 3):
        assert widget.import_frame(str(path))
    widget.session_folder = tmp_path
    assert widget.meter == 'frame'
    balanced = widget.render_item(widget.items[1]).copy()
    widget.set_meter('roll')
    assert not np.array_equal(balanced, widget.render_item(widget.items[1]))
    assert session.read_project(tmp_path)['meter'] == 'roll' and widget.meter_box.currentData() == 'roll'
    widget.apply_session_engine({'engine': 'scientific', 'meter': 'frame'})
    assert widget.meter == 'frame'
    with pytest.raises(ValueError):
        session.validate_session({'meter': 'magic'})


def test_roll_balance_is_saved_and_helps_a_single_frame(gui, tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, patch_lab, scene
    from smneg import film_profile as fp
    from smneg import scientific as sc
    _, widget = gui
    stock, light = STOCKS['Portra-like'], LIGHTS['D65']

    def frame(content, ev, seed):
        refl, boxes, rebate = scene(content, np.random.default_rng(seed), 240, 360, small_wedge=True)
        return expose(refl, rebate, stock, light, ev), boxes

    messages = []
    monkeypatch.setattr(window.QMessageBox, 'information', staticmethod(lambda *a, **k: messages.append(a[2])))
    monkeypatch.setattr(window.SMnegWindow, 'film_profile_dir', staticmethod(lambda: tmp_path / 'profiles'))
    monkeypatch.setattr(window.QInputDialog, 'getText', staticmethod(lambda *a, **k: ('Portra balance', True)))
    widget.items = [FrameItem(0, 'a.nef', frame('balanced', 0, 1)[0])]
    widget.save_roll_balance()
    assert messages and 'at least 6' in messages[0]                     # one frame is not a roll
    widget.items = [FrameItem(i, f'{i}.nef', frame(c, ev, 11)[0]) for i, (c, ev) in enumerate(
        (c, ev) for c in ('balanced', 'warm', 'cool', 'low-key', 'high-key') for ev in (-1, 1))]
    widget.save_roll_balance()
    saved = fp.load_film_profile(tmp_path / 'profiles' / 'Portra balance.json')
    assert np.allclose(saved.matrix, np.eye(3)) and saved.chart.startswith('roll balance')

    raw, boxes = frame('cool', 0, 22)                                   # a new frame, on its own
    stats = sc.frame_stats(raw)
    chroma = []
    for film in (None, saved):
        params = sc.frame_params(stats, sc.roll_model([stats], film), film)
        lab = patch_lab(sc.render(raw, params, output_float=True).astype(np.float64), boxes)
        chroma.append(np.hypot(lab[:, 1], lab[:, 2]).mean())
    assert chroma[1] < 2.5                                # the saved balance keeps a lone frame neutral


def test_two_grey_picks_remove_the_cast_from_highlights_to_shadows(gui, tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, patch_lab, scene
    _, widget = gui
    refl, boxes, rebate = scene('cool', np.random.default_rng(22), 300, 450, small_wedge=True)
    raw = expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['D65'])
    item = FrameItem(0, 'cool.tif', raw, auto_print=False)
    widget.items = [item]
    widget.session_folder = tmp_path
    widget.switch_to_large_view(0)

    def chroma():
        lab = patch_lab(widget.render_frame(item, raw, output_16bit=True).astype(np.float64) / 65535, boxes)
        return np.hypot(lab[:, 1], lab[:, 2])

    def click(patch):
        a, b, c, d = boxes[patch]
        widget.pick_kind = 'grey'
        widget.on_point_picked((c + d) / 2 / 450, (a + b) / 2 / 300)

    before = chroma()
    click(4)                                             # a light grey: offset only
    one = chroma()
    assert len(item.grey_picks) == 1 and one.mean() <= before.mean() + 0.05
    click(14)                                            # a dark grey: tilt as well
    two = chroma()
    assert len(item.grey_picks) == 2 and 'Grey picks: 2' in widget.lbl_info.text()
    assert two.mean() < 1.0 and two[:8].mean() < one[:8].mean() + 0.2 and two.mean() <= one.mean() + 0.05
    assert widget.persist_project() and len(session.read_project(tmp_path)['frames'][0]['grey_picks']) == 2
    widget.undo()
    assert len(item.grey_picks) == 1
    widget.redo()
    widget.adjust_color('C', 3)                          # a trim by hand after the picks...
    click(9)
    assert len(item.grey_picks) == 3 and item.cyan == item.magenta + 3     # ...is kept by the next pick
    widget.clear_grey_picks()
    assert item.grey_picks is None and (item.cyan, item.yellow) == (item.magenta, item.magenta)
    with pytest.raises(ValueError):
        session.validate_session({'frames': [{'path': 'x', 'grey_picks': [[0.2, 0.3]]}]})


def test_paste_prints_the_frame_like_the_copied_one(gui, tmp_path, monkeypatch):
    _, widget = gui
    monkeypatch.setattr(window.QMessageBox, 'information', lambda *args, **kwargs: None)
    for path in _synthetic_negatives(tmp_path, 3):
        assert widget.import_frame(str(path))
    widget.session_folder = tmp_path
    source, target = widget.items[0], widget.items[2]
    widget.switch_to_large_view(0)
    widget.adjust_color('C', 2)
    widget.adjust_density(3)
    own = widget.frame_params(target)
    wanted = widget.frame_params(source)
    assert not np.allclose(own.bounds, wanted.bounds)                  # each frame is metered on its own
    widget.copy_settings()
    widget.current_idx = 2
    before = widget.render_item(target).copy()
    widget.paste_settings()
    pasted = widget.frame_params(target)
    np.testing.assert_allclose(pasted.bounds, wanted.bounds)           # same print: exposure, contrast, colour
    assert pasted.anchor == wanted.anchor and (target.cyan, target.density) == (2, 3)
    assert 'Matched' in widget.lbl_info.text() and not np.array_equal(before, widget.render_item(target))
    assert widget.persist_project()
    assert session.read_project(tmp_path)['frames'][2]['print_lock']['bounds'] == target.print_lock['bounds']
    widget.release_print_lock()
    np.testing.assert_allclose(widget.frame_params(target).bounds, own.bounds)
    widget.undo()
    assert target.print_lock is not None
    widget.undo()                                                      # the paste itself
    assert target.print_lock is None and target.cyan == 0
    np.testing.assert_array_equal(before, widget.render_item(target))
    with pytest.raises(ValueError):
        session.validate_session({'frames': [{'path': 'x', 'print_lock': {'anchor': 'a'}}]})


def test_a_film_profile_whose_chart_was_not_read_is_asked_about(gui, tmp_path, monkeypatch):
    """A profile kept from a chart that was not read (error 22 on its own chart) loaded without a word, and took
    the colour out of the roll."""
    from smneg import film_profile as fp
    app, widget = gui
    widget.items = _roll(tmp_path)
    widget.engine = 'scientific'
    values = dict(matrix=np.eye(3).tolist(), slopes=[1.0, 1.0, 1.0], gamma=0.55)
    bad = fp.FilmProfile(name='Unread chart', delta_e_after=22.466, **values).save(tmp_path / 'bad.json')
    good = fp.FilmProfile(name='Read chart', delta_e_after=3.9, **values).save(tmp_path / 'good.json')
    balance = fp.FilmProfile(name='Roll balance', chart='roll balance', **values).save(tmp_path / 'balance.json')
    asked = []
    answer = [window.QMessageBox.StandardButton.No]
    monkeypatch.setattr(window.QMessageBox, 'question',
                        staticmethod(lambda parent, title, text, *rest: (asked.append(text), answer[0])[1]))
    assert widget.set_film_profile(str(good)) and widget.set_film_profile(str(balance)) and not asked
    assert widget.set_film_profile(str(bad)) is False                # No: the profile in use stays
    assert widget.film_profile.name == 'Roll balance'
    assert len(asked) == 1 and 'was not read' in asked[0] and '22.5' in asked[0]
    answer[0] = window.QMessageBox.StandardButton.Yes
    assert widget.set_film_profile(str(bad)) and widget.film_profile.name == 'Unread chart' and len(asked) == 2
    widget.set_film_profile('')


def test_a_reopened_project_says_that_its_film_profile_chart_was_not_read(gui, tmp_path, monkeypatch):
    from smneg import film_profile as fp
    app, widget = gui
    widget.items = _roll(tmp_path)
    widget.engine = 'scientific'
    bad = fp.FilmProfile(name='Unread chart', matrix=np.eye(3).tolist(), slopes=[1.0, 1.0, 1.0], gamma=0.55,
                         delta_e_after=22.466).save(tmp_path / 'bad.json')
    monkeypatch.setattr(window.QMessageBox, 'question', staticmethod(lambda *a, **k: pytest.fail('asked nothing')))
    assert widget.set_film_profile(str(bad), quiet=True) and widget.film_profile is not None    # as a project is opened
    widget.roll(0)
    app.processEvents()
    assert 'Unread chart' in widget.statusBar().currentMessage()
    assert 'was not read' in widget.statusBar().currentMessage()
    widget.set_film_profile('', quiet=True)


def test_a_new_project_does_not_take_the_film_profile_of_the_one_before(gui, tmp_path, monkeypatch):
    from smneg import film_profile as fp
    _, widget = gui
    saved = fp.FilmProfile(name='Portra chart', matrix=np.eye(3).tolist(), slopes=[1.1, 1.0, 0.9], gamma=0.55).save(tmp_path / 'portra.json')
    assert widget.set_film_profile(str(saved)) and widget.film_profile is not None
    monkeypatch.setattr(window.SessionInfoDialog, 'exec',
                        lambda self: (self.edits['shoot_title'].setText('Another film'), True)[1])
    parent = tmp_path / 'projects'
    parent.mkdir()
    monkeypatch.setattr(window.QFileDialog, 'getExistingDirectory', staticmethod(lambda *a, **k: str(parent)))
    widget.new_session()
    assert widget.session_folder is not None and widget.session_folder.parent == parent.resolve()
    assert widget.film_profile is None and widget.btn_film.text() == 'Auto'
    assert session.read_project(widget.session_folder)['film_profile'] == ''


def test_the_lut_field_is_faint_on_a_frame_that_is_not_cineon(gui, tmp_path):
    """The LUT belongs to the Cineon profile; shown like a live setting beside Print, it read as applied."""
    from smneg import cineon
    _, widget = gui
    widget.items = _roll(tmp_path)
    widget.current_idx = 0
    widget.sync_tone_profile()
    assert '#6B757B' in widget.btn_lut.styleSheet() and 'Not in use on this frame' in widget.btn_lut.toolTip()
    widget.items[0].tone_profile = cineon.NAME
    widget.sync_tone_profile()
    assert '#6B757B' not in widget.btn_lut.styleSheet() and 'Not in use' not in widget.btn_lut.toolTip()
    assert widget.btn_lut.isEnabled()                       # it can still be chosen ahead of the profile


def test_an_engine_change_reads_the_frames_on_the_worker_threads(gui, tmp_path, monkeypatch):
    import threading
    _, widget = gui
    widget.items = _roll(tmp_path, 6)
    widget.engine = 'scientific'
    names = set()

    def load(path, flat_field=None):
        names.add(threading.current_thread().name)
        return np.full((30, 40, 3), 0.3, np.float32), None
    monkeypatch.setattr(widget, 'load_preview', load)
    assert widget.reload_previews()
    assert names and all(name.startswith('smneg-restore') for name in names)
    assert all(float(item.base_positive[0, 0, 0]) == pytest.approx(0.3) for item in widget.items)
    monkeypatch.setattr(widget, 'load_preview', lambda path, flat_field=None: (None, None))
    monkeypatch.setattr(window.QMessageBox, 'warning', staticmethod(lambda *a, **k: None))
    assert widget.reload_previews() is False                 # a frame that cannot be read: nothing is replaced
    assert all(float(item.base_positive[0, 0, 0]) == pytest.approx(0.3) for item in widget.items)


def test_contact_sheet_of_the_roll_is_saved_from_the_window(gui, tmp_path, monkeypatch):
    from smneg import contact_sheet_dialog
    private = lambda: QSettings(str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat)
    monkeypatch.setattr(contact_sheet_dialog, 'app_settings', private)
    _, widget = gui
    widget.items = _roll(tmp_path, 5)
    widget.items[1].is_passed = True
    widget.session_info = {'shoot_title': 'Trip', 'film': 'Kodak ColorPlus 200'}
    seen = {}

    def use(dialog):
        seen.update(title=dialog.title.text(), subtitle=dialog.subtitle.text(), summary=dialog.summary.text())
        dialog.file_format.setCurrentIndex(dialog.file_format.findData('.jpg'))
        dialog.columns.setValue(3)
        dialog.accept()
        return True
    monkeypatch.setattr(contact_sheet_dialog.ContactSheetDialog, 'exec', use)
    target = tmp_path / 'out' / 'sheet.jpg'
    monkeypatch.setattr(window.QFileDialog, 'getSaveFileName', staticmethod(lambda *a, **k: (str(target), '')))
    widget.export_contact_sheet()
    assert seen['title'] == 'Trip' and seen['subtitle'] == 'Kodak ColorPlus 200' and seen['summary'].startswith('4 frames')
    assert target.is_file() and 'Contact sheet: 4 frames on 1 page' in widget.statusBar().currentMessage()


def test_black_pick_makes_the_clicked_shadow_a_neutral_black(gui, tmp_path):
    """G on the darkest thing of the picture: it prints black in the three channels, white stays, and the pick
    is undone and removed."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, scene
    _, widget = gui
    refl, boxes, rebate = scene('cool', np.random.default_rng(2), 300, 450, small_wedge=True)
    raw = expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['LED'])
    item = FrameItem(0, 'cool.tif', raw, yellow=-8)               # shadows with a tint
    widget.items = [item]
    widget.switch_to_large_view(0)
    plain = widget.render_item(item).astype(float)
    patches = [plain[a:b, c:d].reshape(-1, 3).mean(0) for a, b, c, d in boxes]
    usable = [i for i, patch in enumerate(patches) if 8 < patch.max() < 120]
    darkest = min(usable, key=lambda i: patches[i].sum())
    a, b, c, d = boxes[darkest]
    widget.pick_kind = 'black'
    widget.on_point_picked((c + d) / 2 / 450, (a + b) / 2 / 300)
    assert item.black is not None
    after = widget.render_item(item).astype(float)
    assert after[a:b, c:d].reshape(-1, 3).mean(0).max() < 4          # black, in every channel
    assert after.max() >= plain.max() - 1                            # white is where it was
    widget.clear_black_pick()
    assert item.black is None
    widget.undo()
    assert item.black is not None
    widget.undo()
    assert item.black is None
    # a bright point is not a black
    brightest = max(range(len(boxes)), key=lambda i: patches[i].sum())
    a, b, c, d = boxes[brightest]
    widget.pick_kind = 'black'
    widget.on_point_picked((c + d) / 2 / 450, (a + b) / 2 / 300)
    assert item.black is None


def roll_of_scans(count=3):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / 'audit'))
    from audit_color import LIGHTS, STOCKS, expose, scene
    frames = []
    for index in range(count):
        refl, _boxes, rebate = scene('cool', np.random.default_rng(index), 300, 450, small_wedge=True)
        frames.append(FrameItem(index, f'frame{index}.tif', expose(refl, rebate, STOCKS['Portra-like'], LIGHTS['LED'])))
    return frames


def test_the_black_point_of_a_frame_goes_to_its_whole_roll_and_back(gui):
    _, widget = gui
    frames = roll_of_scans(4)
    frames[3].roll = 1                                       # another roll: not touched
    widget.items = frames
    widget.switch_to_large_view(0)
    frames[0].black = [0.10, 0.10, 0.15]
    widget.black_to_roll()
    assert [item.black for item in frames] == [[0.10, 0.10, 0.15]] * 3 + [None]
    widget.undo()                                            # one step for the whole roll
    assert [item.black for item in frames] == [[0.10, 0.10, 0.15], None, None, None]
    # from a frame without one: the roll's are removed
    widget.black_to_roll()
    frames[0].black = None
    widget.black_to_roll()
    assert all(item.black is None for item in frames)


def test_auto_crop_crops_the_frames_without_a_crop_in_one_undo_step(gui):
    from smneg import auto_crop
    _, widget = gui
    frames = roll_of_scans(3)
    frames[1].manual_crop = [0.1, 0.1, 0.9, 0.9]             # cropped by hand: kept
    widget.items = frames
    widget.switch_to_large_view(0)
    found = {id(frames[0].base_positive): (0.2, 0.25, 0.8, 0.75)}        # the picture is found on the first only
    original = auto_crop.find_picture
    auto_crop.find_picture = lambda values, base: found.get(id(values))
    try:
        widget.auto_crop_frames()
    finally:
        auto_crop.find_picture = original
    assert frames[0].manual_crop == [0.2, 0.25, 0.8, 0.75]
    assert frames[1].manual_crop == [0.1, 0.1, 0.9, 0.9] and frames[2].manual_crop is None
    assert "1 frame cropped" in widget.statusBar().currentMessage()
    assert "1 left whole" in widget.statusBar().currentMessage() and "1 already cropped" in widget.statusBar().currentMessage()
    widget.undo()
    assert frames[0].manual_crop is None
