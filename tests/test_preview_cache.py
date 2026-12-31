# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import numpy as np

from smneg import preview_cache as pc
from smneg import scientific as sc


def scan(seed=0):
    rng = np.random.default_rng(seed)
    v = (np.array([0.6, 0.35, 0.18], np.float32) * 10 ** -rng.uniform(0.2, 1.4, (60, 90, 1))).astype(np.float32)
    v[:6] = (0.6, 0.35, 0.18)
    return v


def test_a_preview_reads_back_the_same(tmp_path):
    source = tmp_path / "a.nef"
    source.write_bytes(b"raw")
    file = pc.cache_file(tmp_path, source, "scientific", pc.gain_id(None))
    assert pc.read(file) is None                                   # nothing kept yet
    quantised = pc.quantise(scan())
    preview = pc.restore(quantised)
    stats = sc.frame_stats(preview)
    pc.write(file, quantised, stats)
    back, back_stats = pc.read(file)
    assert np.array_equal(back, preview) and back.dtype == np.float32      # bit for bit
    assert np.abs(back - scan()).max() < 2e-5                              # and the scan to 16 bits
    assert np.array_equal(back_stats.base, stats.base) and back_stats.source == stats.source
    assert np.array_equal(back_stats.hist, stats.hist) and back_stats.mono == stats.mono
    assert np.array_equal(back_stats.samples, stats.samples)
    assert np.array_equal(pc.quantise(back), quantised)                    # rounding again changes nothing


def test_a_preview_is_used_only_for_the_same_input(tmp_path):
    source = tmp_path / "a.nef"
    source.write_bytes(b"raw")
    gain = np.ones((4, 6, 3), np.float32)
    plain = pc.cache_file(tmp_path, source, "scientific", pc.gain_id(None))
    assert pc.cache_file(tmp_path, source, "classic", pc.gain_id(None)) != plain          # another engine
    assert pc.cache_file(tmp_path, source, "scientific", pc.gain_id(gain)) != plain       # another flat field
    assert pc.gain_id(gain) != pc.gain_id(gain * 1.01) and pc.gain_id(gain) == pc.gain_id(gain.copy())
    source.write_bytes(b"another raw file")                                               # the file changed
    assert pc.cache_file(tmp_path, source, "scientific", pc.gain_id(None)) != plain
    assert pc.cache_file(tmp_path, tmp_path / "missing.nef", "scientific", "none") is None


def test_old_previews_of_a_frame_and_of_removed_frames_go(tmp_path):
    a, b = tmp_path / "a.nef", tmp_path / "b.nef"
    a.write_bytes(b"raw")
    b.write_bytes(b"raw")
    quantised = pc.quantise(scan())
    first = pc.cache_file(tmp_path, a, "scientific", "none")
    pc.write(first, quantised)
    second = pc.cache_file(tmp_path, a, "scientific", pc.gain_id(np.ones((2, 2, 3), np.float32)))
    pc.write(second, quantised)                                    # the flat field changed: one preview a frame
    other = pc.cache_file(tmp_path, b, "scientific", "none")
    pc.write(other, quantised)
    assert not first.exists() and second.exists() and other.exists()
    assert pc.prune(tmp_path, [a]) == 1                            # b left the project
    assert second.exists() and not other.exists()
    preview, stats = pc.read(second)
    assert stats is None and preview.shape == (60, 90, 3)          # Classic engine: no statistics


def test_the_flat_field_gain_is_kept_too(tmp_path):
    flat = tmp_path / "flat.nef"
    flat.write_bytes(b"raw")
    file = pc.gain_file(tmp_path, flat, 2)
    assert pc.read_gain(file) is None
    gain = np.random.default_rng(0).random((20, 30, 3)).astype(np.float32)
    pc.write_gain(file, gain)
    back = pc.read_gain(file)
    assert np.array_equal(back, gain) and pc.gain_id(back) == pc.gain_id(gain)    # same previews stay valid
    assert pc.gain_file(tmp_path, flat, 3) != file                                 # a new version: built again
    assert pc.prune(tmp_path, []) == 0 and file.exists()                           # pruning frames leaves it
