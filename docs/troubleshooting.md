<!-- SPDX-License-Identifier: Apache-2.0 | Copyright 2026 Said Mrigua -->
# Troubleshooting

## The app does not open
- **macOS says the app "cannot be opened" / "is damaged"**: it is not notarized. See
  [installation](installation.md#macos-apple-silicon-smneg-macos-arm64dmg) (*Open Anyway*, or `xattr -dr com.apple.quarantine`).
- **Windows SmartScreen blocks it**: *More info → Run anyway*.
- **From source: `ModuleNotFoundError`**: activate the virtual environment and run `pip install -e ".[tiff]"`.
- **From source on Linux or a server**: Qt needs a display. For tests use `QT_QPA_PLATFORM=offscreen`.
- Run `python -m smneg` from a terminal to see the error message.

## Colors look wrong
- The orange mask is removed by the density inversion; a strong color cast on one frame is normal. Use
  `Q/A`, `W/S`, `E/D` to correct it, then `H` (Hold) to keep the setting for the next frames.
- Keep the **bare light source** exposure to the right without clipping any channel when you scan. Clipped channels
  cannot be recovered.
- Uneven corners: shoot the bare light source once and use *Flat Field*. SMneg rejects a reference that is
  over-exposed, too dark, or framed differently from the scan.
- Press `O` to compare with the original (before inversion).
- **Scientific engine, the whole roll is off**: look at the line under the picture. *Film: …* names a film
  profile: it must be this film's, made under this light (`FILM` → *Automatic* removes it). *Base: reference*
  means the roll uses a film base you picked: if it was not picked on clear film, remove it (`FILM` → *Remove
  film base reference*) or pick it again; the frames' own edges are used otherwise.

## Slow or out of memory
- 45 MP class frames need several GB of RAM at 100 % zoom (the last full-resolution frame is cached).
- RAW decoding speed is limited by LibRaw; previews use a half-size decode. Export decodes at full resolution.
- Close other heavy apps and export in smaller batches if memory is tight.

## Export
- **"Choose the destination folder" stays red**: pick a folder you can write to.
- **TIFF has no XMP metadata**: install `tifffile` (`pip install tifffile`, or `pip install "smneg[tiff]"`).
- **A frame is missing**: it was marked **PASS** (`P`). Press `P` again to restore it.
- **"not exported ... could not be decoded at full resolution"**: the source file is missing, moved or damaged. Fix the
  file and export that frame again; the other frames were exported normally.
- **"Invalid session file"**: the `smneg-session.json` is damaged or was edited by hand. Restore it from a backup or delete
  it (your images are not touched; frame settings stored in it are lost).
- **Names have no city / location**: empty variables are dropped on purpose with their separator.

## Camera window: SHOOT takes no picture
The status line under SHOOT says what the camera answered ("No picture: …"), and it is gone with the next line.
SMneg keeps it in the **camera log**: click the status line to open it (`~/Library/Logs/SMneg/camera.log` on
macOS; it stays on your computer). The log lists every command sent to the camera with its answer and the time
it took, the camera helper's own messages, each change of a camera setting and every line the status line
showed. Look for `FAILED` at the time of the shot.

- **"The camera is not ready (check focus, card and mode dial)"**: the camera refused the release. A card must
  be in, the camera must be in a photo mode and not in a menu or in playback, and it may still be writing the
  shot before: try again after a moment.
- **The camera took a picture and nothing came in**: with the Nikon SDK driver every picture is saved onto the
  computer, also one taken with the camera's own shutter. SMneg brings it into the project within a few
  seconds; pictures it finds from an earlier session are asked about when the camera is connected.
- When you report a problem, add the log's lines around the failed shot: they name the command the camera
  refused and the code it answered.

## Capture button (Nikon NX Tether)
Only on macOS, and only for NX Tether. Grant SMneg the **Accessibility** permission (System Settings → Privacy &
Security → Accessibility). The button is disabled on Windows.

## Windows
SMneg is developed on macOS. The non-GUI tests run on Windows in CI, but the interface has not been checked on real
Windows hardware yet. Reports are welcome: open an [issue](https://github.com/saidmrigua/SmNeg/issues/new/choose).

## Still stuck?
Open an issue with: SMneg version (`F1`, bottom line), operating system, camera/RAW format, what you did, what you
expected, and the terminal output if any. Please do not attach client photos you are not allowed to share.
