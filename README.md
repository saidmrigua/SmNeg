<div align="center">

<img src="src/smneg/assets/icon.png" width="96" alt="SMneg icon">

# SMneg

<sub>FREE &amp; OPEN SOURCE · V0.2.2 · SMNEG = SAID MRIGUA NEGATIVE</sub>

## From negative to picture.

SMneg inverts film negatives you photograph with a digital camera.<br>
Shoot the roll from the app, RAW or 16-bit TIFF in, lab-style printer-lights color, full-resolution JPEG or 16-bit TIFF out.

[![Download for macOS](https://img.shields.io/badge/Download%20for%20macOS-Apple%20Silicon%20·%20.dmg-E8912D?style=for-the-badge&logo=apple&logoColor=white)](https://github.com/saidmrigua/SmNeg/releases/latest/download/SMneg-macOS-arm64.dmg)
[![Download for Windows](https://img.shields.io/badge/Download%20for%20Windows-64--bit%20·%20.zip-E8912D?style=for-the-badge)](https://github.com/saidmrigua/SmNeg/releases/latest/download/SMneg-Windows-x64.zip)

[![CI](https://github.com/saidmrigua/SmNeg/actions/workflows/ci.yml/badge.svg)](https://github.com/saidmrigua/SmNeg/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Windows-lightgrey)

<sub>The apps are not code-signed: your system asks for confirmation the first time. <a href="#install">How to open them</a> · <a href="https://github.com/saidmrigua/SmNeg/releases/latest">Release notes &amp; checksums</a></sub>

<img src="docs/images/hero.jpg" width="820" alt="Color photograph of a traditional Moroccan water seller in a red outfit walking among pigeons on a palm-lined square, converted from a film negative with SMneg">

<sub>Camera scan, converted with SMneg 0.2.0. No retouching. Photograph © Said Mrigua.</sub>

**[Website](https://smneg.saidmrigua.com/)** · **[Before / After](#before--after)** · **[Features](#what-it-does)** · **[Demo](#see-it-in-action)** · **[Tutorial](#tutorial)** · **[Install](#install)** · **[Documentation](#documentation)** · **[License](#license)**

<sub>Created and developed by <b>Said Mrigua</b> · Copyright © 2026 Said Mrigua</sub>

</div>

---

## Before / After

<sub>ELEVEN FRAMES FROM ONE DAY OF SCANNING</sub>

**The negative as photographed, and the result.** Nikon Z8 camera scans, converted with SMneg 0.2.2 (Scientific
engine) at its default colour. No retouching; the crops were trimmed by hand.

| Negative | SMneg |
|:---:|:---:|
| <img src="docs/images/before-after/06-negative.webp" width="420" alt="Horse grazing in front of a village, the negative"> | <img src="docs/images/before-after/06-smneg.webp" width="420" alt="Horse grazing in front of a village, after conversion with SMneg"> |
| <img src="docs/images/before-after/04-negative.webp" width="420" alt="A poppy above a wheat field, the negative"> | <img src="docs/images/before-after/04-smneg.webp" width="420" alt="A poppy above a wheat field, after conversion with SMneg"> |
| <img src="docs/images/before-after/09-negative.webp" width="420" alt="Poppies among the wheat, the negative"> | <img src="docs/images/before-after/09-smneg.webp" width="420" alt="Poppies among the wheat, after conversion with SMneg"> |
| <img src="docs/images/before-after/01-negative.webp" width="420" alt="Daisies in green wheat, the negative"> | <img src="docs/images/before-after/01-smneg.webp" width="420" alt="Daisies in green wheat, after conversion with SMneg"> |

<details>
<summary><b>Show the seven other frames</b></summary>
<br>

| Negative | SMneg |
|:---:|:---:|
| <img src="docs/images/before-after/03-negative.webp" width="420" alt="Rows of wheat and poppies under a clear sky, the negative"> | <img src="docs/images/before-after/03-smneg.webp" width="420" alt="Rows of wheat and poppies under a clear sky, after conversion with SMneg"> |
| <img src="docs/images/before-after/05-negative.webp" width="420" alt="Dirt road between two fields, the negative"> | <img src="docs/images/before-after/05-smneg.webp" width="420" alt="Dirt road between two fields, after conversion with SMneg"> |
| <img src="docs/images/before-after/07-negative.webp" width="420" alt="Low sun over a wheat field, the negative"> | <img src="docs/images/before-after/07-smneg.webp" width="420" alt="Low sun over a wheat field, after conversion with SMneg"> |
| <img src="docs/images/before-after/08-negative.webp" width="420" alt="Ears of wheat against the sky, the negative"> | <img src="docs/images/before-after/08-smneg.webp" width="420" alt="Ears of wheat against the sky, after conversion with SMneg"> |
| <img src="docs/images/before-after/11-negative.webp" width="420" alt="Daisies in low golden light, the negative"> | <img src="docs/images/before-after/11-smneg.webp" width="420" alt="Daisies in low golden light, after conversion with SMneg"> |
| <img src="docs/images/before-after/12-negative.webp" width="420" alt="One poppy among daisies, the negative"> | <img src="docs/images/before-after/12-smneg.webp" width="420" alt="One poppy among daisies, after conversion with SMneg"> |
| <img src="docs/images/before-after/13-negative.webp" width="420" alt="Yellow flowers in tall grass, the negative"> | <img src="docs/images/before-after/13-smneg.webp" width="420" alt="Yellow flowers in tall grass, after conversion with SMneg"> |

</details>

---

## What it does

<sub>BUILT FOR CAMERA SCANNING</sub>

<table>
<tr>
<td width="25%" valign="top">
<sub>IN</sub><br>
<b>RAW and 16-bit TIFF</b><br><br>
Nikon, Fujifilm, Canon, Sony, DNG and every other RAW format LibRaw reads. 16-bit TIFF keeps its full precision.
</td>
<td width="25%" valign="top">
<sub>COLOR</sub><br>
<b>Printer lights</b><br><br>
Correct like an analog enlarger or a lab scanner: cyan, magenta, yellow and density, one key per step.
</td>
<td width="25%" valign="top">
<sub>ROLL</sub><br>
<b>Whole-roll workflow</b><br><br>
Hot Folder import while you shoot, copy-paste and Hold, crop, rotate and mirror, undo for every change.
</td>
<td width="25%" valign="top">
<sub>OUT</sub><br>
<b>Full-resolution export</b><br><br>
JPEG or 16-bit TIFF in sRGB, Display P3 or Rec. 2020 (with its ICC profile), files named from your session,
metadata embedded in every file.
</td>
</tr>
</table>

### New in 0.2.2: shoot the roll from SMneg

<table>
<tr>
<td width="25%" valign="top">
<sub>CAMERA</sub><br>
<b>Direct tethering</b><br><br>
A Camera window (<kbd>⇧⌘K</kbd>): live view, settings, SHOOT straight into the project. gPhoto2 for most
brands, Nikon's own SDK for Z bodies.
</td>
<td width="25%" valign="top">
<sub>LIVE VIEW</sub><br>
<b>See the positive</b><br><br>
The negative inverted in real time, drawn by the editor's engine. Focus peaking, click to focus, magnify, grid,
rotation, film-frame finder.
</td>
<td width="25%" valign="top">
<sub>STAND</sub><br>
<b>Precision level</b><br><br>
Is the camera square to the film? Read off the live view, to a few hundredths of a degree.
</td>
<td width="25%" valign="top">
<sub>EXPOSURE</sub><br>
<b>Auto exposure</b><br><br>
One test RAW, read on the sensor's own values: the shutter speed that exposes the film to the right without
clipping.
</td>
</tr>
<tr>
<td width="25%" valign="top">
<sub>PROJECTS</sub><br>
<b>A library of rolls</b><br><br>
Every roll with its cover, film and date (<kbd>⇧⌘O</kbd>). Several rolls in one project, each with its own
film base. Opens in seconds.
</td>
<td width="25%" valign="top">
<sub>PRINT</sub><br>
<b>Paper and RA-4 colour</b><br><br>
A <i>Print</i> tone profile through a printing paper's curve, with the paper's own primaries, in a Rec. 2020
working space.
</td>
<td width="25%" valign="top">
<sub>TONE</sub><br>
<b>Shadows, highlights, curve</b><br><br>
Two sliders and a free curve (<kbd>U</kbd>) that never reverses tones, the same on screen and in every export
space.
</td>
<td width="25%" valign="top">
<sub>SPEED</sub><br>
<b>On the GPU</b><br><br>
Previews, 100 % zoom and export render on the graphics processor, checked against the CPU: a 45 MP frame in
under a second.
</td>
</tr>
<tr>
<td width="25%" valign="top">
<sub>PICKERS</sub><br>
<b>Black point and analysis area</b><br><br>
<kbd>G</kbd>: the darkest thing becomes a neutral black. <kbd>I</kbd>: exposure and contrast read from the part
of the picture that matters.
</td>
<td width="25%" valign="top">
<sub>CROP</sub><br>
<b>To the picture, by itself</b><br><br>
<i>Crop on import</i> and <i>Auto Crop</i> (<kbd>C</kbd> this frame, <kbd>⇧C</kbd> all) find the picture inside the clear film around it.
A frame that cannot be told for sure is left whole.
</td>
<td width="25%" valign="top">
<sub>SAFETY</sub><br>
<b>Backups of the project</b><br><br>
A copy of the project file every ten minutes of work; <i>Backups</i> opens the project as it was. The scans
are never touched.
</td>
<td width="25%" valign="top">
<sub>OUT</sub><br>
<b>Contact sheet</b><br><br>
The roll on one page (<kbd>⇧⌘E</kbd>), as it is graded now: PDF, JPEG or PNG.
</td>
</tr>
</table>

The full list is in the [changelog](CHANGELOG.md).

### Since 0.2.0: the Scientific engine

<table>
<tr>
<td width="25%" valign="top">
<sub>FILM BASE</sub><br>
<b>The orange mask, measured</b><br><br>
Found on the rebate, on scans of the clear leader, picked by hand (<kbd>B</kbd>) or shared by the roll.
</td>
<td width="25%" valign="top">
<sub>DENSITY</sub><br>
<b>A grey stays grey</b><br><br>
Density above base, the three dye layers balanced over the whole roll. B&amp;W film is detected and kept neutral.
</td>
<td width="25%" valign="top">
<sub>AUTO PRINT</sub><br>
<b>Exposure and contrast</b><br><br>
Set for each frame like a lab printer (<kbd>L</kbd>), with the roll's colour. Off: a flat 1:1 master.
</td>
<td width="25%" valign="top">
<sub>PROFILES</sub><br>
<b>Calibrate your film</b><br><br>
Grey picker (<kbd>N</kbd>), film profile from a colour chart on film, camera profile from an IT8 target.
</td>
</tr>
</table>

The Classic engine of 0.1.0 is still there, unchanged, for comparison and for older sessions.
How both engines work: [docs/how-it-works.md](docs/how-it-works.md).

---

## See it in action

<sub>SHOOT, CORRECT, EXPORT. ONE MINUTE.</sub>

<div align="center">

<a href="docs/media/smneg-demo.mp4"><img src="docs/images/demo.gif" width="820" alt="Screen recording of SMneg: shoot a frame from the Camera window, import the roll, crop, correct with printer lights, paste on the next frame, export"></a>

<sub><a href="docs/media/smneg-demo.mp4"><b>▶ Watch the full demo video (MP4, 57 s)</b></a></sub>

</div>

Recording of the real app, SMneg 0.2.2, on six Nikon Z8 scans: shoot from the Camera window, import the rest of the
roll, rotate and crop, printer-light correction, Auto print and tone profiles, copy and paste, pass a frame, contact
sheet, export. The Camera window is shown with a demo camera that returns a real scan; importing is sped up. Both are
marked on screen. The preview above plays faster than the video. No sound.

---

## Tutorial

<sub>HOW SMNEG WORKS, IN TEN SLIDES</sub>

<table>
<tr>
<td width="50%"><img src="docs/images/tutorial/step-01.jpg" alt="Slide 1 of 10, How SMneg works: from the scan to the final file, with every keyboard shortcut"></td>
<td width="50%"><img src="docs/images/tutorial/step-02.jpg" alt="Slide 2 of 10, Step 01 Scan: photograph the negative in RAW on an even light source; expose to the right without clipping"></td>
</tr>
<tr>
<td><img src="docs/images/tutorial/step-03.jpg" alt="Slide 3 of 10, Step 02 Import: open a roll with Select Roll Folder, let Hot Folder import each new RAW, or shoot from the Camera window"></td>
<td><img src="docs/images/tutorial/step-04.jpg" alt="Slide 4 of 10, The interface: toolbar, enlarged frame, per-frame C M Y D values and status, and the control panel"></td>
</tr>
<tr>
<td><img src="docs/images/tutorial/step-05.jpg" alt="Slide 5 of 10, Step 03 Correct: printer lights, Q/A cyan, W/S magenta, E/D yellow, arrow up/down density, T tone, U curve and colour by range, L Auto print, N grey, G black and B film-base pickers, R reset"></td>
<td><img src="docs/images/tutorial/step-06.jpg" alt="Slide 6 of 10, Step 04 The whole roll: Hold, copy and paste settings, crop and rotate, mark a frame Pass, undo any change"></td>
</tr>
<tr>
<td><img src="docs/images/tutorial/step-07.jpg" alt="Slide 7 of 10, Step 05 Export: export the roll with Cmd+E, JPEG or 16-bit TIFF at full resolution in sRGB, Display P3 or Rec. 2020, named from the project"></td>
<td><img src="docs/images/tutorial/step-08.jpg" alt="Slide 8 of 10, Keyboard shortcuts: a keyboard map with every SMneg shortcut, colored by function"></td>
</tr>
<tr>
<td><img src="docs/images/tutorial/step-09.jpg" alt="Slide 9 of 10, Cheat sheet: all shortcuts grouped by color, density and tone, image, view, roll and export"></td>
<td><img src="docs/images/tutorial/step-10.jpg" alt="Slide 10 of 10, Your turn: try it on your next roll, free for macOS (Apple Silicon), Windows and Python"></td>
</tr>
</table>

<sub>Every shortcut is also in <a href="docs/shortcuts.md">docs/shortcuts.md</a>, and the step-by-step guide is <a href="docs/workflow.md">docs/workflow.md</a>.</sub>

### The app

![Grid view with six frames](docs/images/ui-grid.png)

<sub>Grid view: six frames per page, printer-lights keys, density and tone controls. Frames marked PASS are skipped at export.</sub>

| Enlarged view | Export |
|---|---|
| ![Enlarged view](docs/images/ui-enlarged.png) | ![Export dialog](docs/images/ui-export.png) |

| Session information | Keyboard shortcuts |
|---|---|
| ![Session information dialog](docs/images/ui-session-info.png) | ![Keyboard shortcuts](docs/images/ui-shortcuts.png) |

---

## Install

<sub>REQUIREMENTS AND FIRST LAUNCH</sub>

<table>
<tr>
<td width="33%" valign="top">

**macOS**<br>
<sub>macOS 14+ · Apple Silicon (M1 or newer)</sub>

1. Open `SMneg-macOS-arm64.dmg` and drag SMneg to Applications.
2. macOS 14 and older: right-click the app, then *Open*.
3. macOS 15 and newer: *System Settings → Privacy & Security*, then *Open Anyway*.

Intel Mac: install from source.

**[Download .dmg](https://github.com/saidmrigua/SmNeg/releases/latest/download/SMneg-macOS-arm64.dmg)**

</td>
<td width="33%" valign="top">

**Windows**<br>
<sub>Windows 10/11 · 64-bit</sub>

1. Unzip `SMneg-Windows-x64.zip` anywhere.
2. Run `SMneg.exe` inside the folder. Keep the other files next to it.
3. If SmartScreen warns: *More info → Run anyway*.

The Windows interface has not been checked on real Windows hardware yet.

**[Download .zip](https://github.com/saidmrigua/SmNeg/releases/latest/download/SMneg-Windows-x64.zip)**

</td>
<td width="33%" valign="top">

**From source**<br>
<sub>Python 3.10+ · macOS, Windows</sub>

```bash
git clone https://github.com/saidmrigua/SmNeg.git
cd SmNeg
python -m venv .venv
source .venv/bin/activate
pip install -e .
smneg
```

<sub>Windows: <code>.venv\Scripts\activate</code>. Or install the wheel attached to the release.</sub>

**[Installation guide](docs/installation.md)**

</td>
</tr>
</table>

Allow several GB of RAM for 45 MP frames.

### Quick start
1. Click **New Project**, fill in the shoot information, then **Select Roll Folder** (or **Hot Folder**).
2. Adjust: <kbd>Q</kbd>/<kbd>A</kbd> <kbd>W</kbd>/<kbd>S</kbd> <kbd>E</kbd>/<kbd>D</kbd> color, <kbd>↑</kbd>/<kbd>↓</kbd> density. Press <kbd>P</kbd> to skip a frame.
3. <kbd>⌘E</kbd> exports the roll. Full walk-through: [docs/workflow.md](docs/workflow.md).

---

## In detail

- **Scientific engine** (default), see [How it works](docs/how-it-works.md):
  - the **film base** (orange mask) is measured on the rebate, on scans of the roll's clear leader
    (*film base reference*), picked by hand (`B`) or shared by the roll; bare light and the film holder are rejected
  - **density above base**, with the three dye layers balanced over the whole roll, so a grey stays grey
    whatever is in the frame; B&W negatives are detected and rendered neutral
  - **Auto print** (`L`): automatic exposure and contrast per frame, like a lab printer, with the colour of the
    roll; the meter can follow each frame, the whole roll, or a balance of both. Off: a flat 1:1 master
  - **grey picker** (`N`, one or several greys) and **film-base picker** (`B`) in the enlarged view
  - optional **film profile** calibrated from a colour chart photographed on the film, a ColorChecker Classic 24
    or a Spyder Checkr 24 (density crosstalk, dye balance, contrast; a chart that is not read makes no profile;
    [Calibrating a film](docs/calibration.md)) and optional **camera profile** from an IT8 transparency target
- **Classic engine**: the original 0.1.0 inversion (per-frame auto levels), kept for comparison and for older sessions
- **Projects** (`⇧⌘O`): a library of your rolls (cover, title, film, date, frame count; search and sort). A project
  is a plain folder; several rolls can live in one, each with its own film base, and it reopens in seconds
  (decoded previews are kept in `.smneg/previews`)
- **Camera window** (`⇧⌘K`), direct tethering:
  - drivers: **gPhoto2** (Nikon, Fujifilm, Canon, Sony …, bundled on macOS) and, optionally, **Nikon's Remote SDK**
    for Z bodies through a small native helper you build from Nikon's download (`native/nikon-helper`)
  - ISO, shutter, aperture, quality, white balance and every other setting the camera offers; **saved setups**
    (one for the negatives, one for the flat field)
  - **SHOOT** into the project with numbered names; the shutter is free again as soon as it has fired, the RAW
    comes in behind. **Watch** imports shots taken with the camera's own shutter or a cable release (with the
    Nikon SDK driver such a shot comes in whether Watch is on or not: the SDK saves every picture onto the computer)
  - a **camera log** (`~/Library/Logs/SMneg/camera.log`; a click on the status line opens it): every command, the
    camera's answers and each line the status line showed, to read afterwards why a shot was refused
  - **live view**: as a **positive** (after a camera's first shot it is drawn by the editor's engine, with the
    roll's film base, colour and tone profile), focus peaking, click to focus, AF and manual focus steps, magnify,
    grid and rulers, rotation, and a **Frame** finder that shows the film frame's tilt and offset
  - **Shoot flat field** and **Pick film base** on the live view (a click or a box of any size); each roll keeps
    its base
  - **Auto exposure**: a test RAW says how high the clearest film sits in the sensor's range; SMneg sets the
    shutter speed that puts it at 70 %. ISO and aperture stay yours
- **Black Pick** (`G`), **Area Pick** (`I`), **Auto Crop** (`C`, `⇧C`) and **Crop on import**; **Backups** of the
  project file; a **precision level** on the live view; **Export This Frame**; the *Warm Print* look
- **Contact sheet** (`⇧⌘E`): the roll on a page, as it is graded now
- **Print profile**: tone through a printing paper's characteristic curve, colours through the RA-4 paper's
  primaries into Rec. 2020
- **Cineon profile with a 3D LUT**: the frame as film-scanner log values, shown through a `.cube` file of your
  choice (a print-film emulation, a grading look), or the *Warm Print* look that comes with SMneg
- **Shadows, highlights and a free tone curve** (`U`), applied before the output colour
- **Colour by tone range**: cyan, magenta and yellow for the shadows, the midtones and the highlights alone, with
  **skin protection** that holds the balance back on skin's colour
- **GPU rendering** (OpenGL through Qt, no extra dependency): previews, zoom and export; the CPU stays the
  reference and the fallback
- **Auto rotate** (`J`): landscape pictures lying on their side are turned upright where clear sky shows which
  way is up; frames without that cue are left for the Rotate keys
- **Flat field** modelled as a smooth surface, so dust and the holder's edge on the flat frame do not print into
  the pictures
- **Files in**: camera RAW (`.nef .raf .dng .cr2 .cr3 .arw .orf .rw2 .pef` and the other formats LibRaw reads),
  8/16-bit TIFF, JPEG and PNG. An embedded ICC profile says how a file is encoded; without one, 8-bit files are
  taken as sRGB and 16-bit TIFF as linear
- **Files out**: JPEG 8-bit or TIFF 16-bit in sRGB, Display P3 or Rec. 2020 with the embedded ICC profile, EXIF/XMP
  metadata and an optional
  `metadata.json`; Photo Mechanic style filename templates (`{filenamebase}_{seqn}`). See [docs/file-formats.md](docs/file-formats.md)
- CMY / RGB color keys, density, contrast, saturation, tone profiles, sharpness, rotation, mirror, auto and manual crop
- In-place zoom with full-resolution decoding, flat-field (diffuser) correction, clipping preview
- Undo / redo, copy-paste settings (a pasted frame is printed like the copied one), Hold, 6-frame navigation,
  keyboard help on `F1`
- Sessions: enter client / film / copyright information once at *New Session*; it pre-fills the export dialog
- Hot Folder watching; on macOS, optional capture trigger for Nikon NX Tether (the Camera window replaces it when a
  camera is connected)

**Privacy.** Everything runs locally. Nothing is sent to the internet and there are no accounts or API keys.
One feature uses the network. **Updates**: when SMneg opens it asks GitHub once which release is the latest; nothing about you or your pictures is sent,
nothing is installed without your yes, and `Keys` (F1) has the switch.
Settings use Qt's `QSettings` under the name *SMneg*; each session keeps its data in `smneg-session.json` in its folder
(older `frontier-session.json` files still open).

Built for photographers who scan film with a digital camera. The workflow will feel familiar to people
who have used Frontier-style scanning controllers. SMneg is an independent project, not affiliated
with FUJIFILM or Nikon (see [NOTICE](NOTICE)).

## Documentation
Start at the [documentation index](docs/README.md):
[installation](docs/installation.md) · [workflow](docs/workflow.md) · [shortcuts](docs/shortcuts.md) ·
[file formats and metadata](docs/file-formats.md) · [troubleshooting](docs/troubleshooting.md) ·
[how it works](docs/how-it-works.md) · [calibrating a film](docs/calibration.md) ·
[الدليل العربي](docs/guide-ar/index.html) ·
[development](docs/development.md) · [releasing](docs/releasing.md) ·
[changelog](CHANGELOG.md) · [audit report](AUDIT_REPORT.md)

## Color accuracy, honestly
Version 0.1.0 was tested by the community on IT8 targets shot on film and had large grey errors (ΔE 5.8–21.5): its
"film base" step had no effect and density was shown as screen brightness. The full audit is in
[AUDIT_REPORT.md](AUDIT_REPORT.md). The Scientific engine is the answer to it. On the synthetic film model of
`tests/audit/audit_color.py` (Portra- and Ektar-like stocks, D65 and LED light), grey ΔE00 falls from 13–16 (0.1.0)
to 2.2–3.1 after one density setting, and to about 0.9 C* on the greys with a film profile. These are simulation
results: **measurements on real IT8 / ColorChecker targets shot on film are welcome** (open an issue with the scans).

## Status and limits
SMneg is in beta (0.2.2). It is used daily on macOS; Windows is expected to work but has not been
tested on real hardware yet (CI runs the tests and a start-up self-test of the built app on both).

| | macOS | Windows |
|---|---|---|
| Inversion, zoom, export | yes | expected to work |
| Camera window (gPhoto2 tethering) | yes (library bundled) | needs the `gphoto2` program; not tested |
| Nikon SDK driver | optional, built by you from Nikon's SDK | no |
| GPU rendering | yes (OpenGL 4.1) | expected to work; falls back to the CPU |
| Updates install by themselves | yes (Apple Silicon app) | the download page opens |
| Nikon NX Tether capture button | yes (needs Accessibility permission) | disabled |
| Pre-built app | `.dmg` for Apple Silicon only (Intel: run from source), not notarized | `.zip` (64-bit), not signed |

- Automatic neutral balance without a film profile is estimated per roll; a slight cast can remain in the
  extreme highlights or shadows. Grey picks (`N`) or a film profile correct it.
- A camera profile (IT8 transparency) is exact for slides; for negatives it is an approximation, and a film
  profile (a colour chart on film) is the more accurate correction. Using both at once is not recommended.
- Export is sRGB, Display P3 or Rec. 2020 (no Adobe RGB / ProPhoto yet). The preview is always sRGB: the app's
  windows are declared sRGB, so macOS shows it color-managed on wide-gamut displays, and colours of the Print
  profile that only a wider space holds are shown at the edge of sRGB.
- Tethering was developed on a Nikon Z 8, mostly with the Nikon SDK driver. Every other camera goes through gPhoto2
  and depends on its support for it. The Nikon SDK itself is not part of SMneg and is never distributed with it.
- The Positive live view is a preview: it is matched to the RAW from each shot, and is not the conversion itself.
- 45 MP class frames need several GB of RAM (zoom caches the last full-resolution frame).
- RAW demosaicing speed is bounded by LibRaw; the inversion itself is parallelized.
- `window.py` is large; splitting it is planned. Offscreen Qt tests cover crop, undo/redo, sessions and TIFF export; visual and real-camera checks remain manual.
- 0.2.2 was tested on macOS (Apple silicon) with Python 3.13, PySide6 6.8, NumPy 2.3, Pillow 12, rawpy 0.26 and OpenCV 4.10;
  the bounds in `pyproject.toml` are wider.

## Tests
```bash
pip install -e ".[dev]" && QT_QPA_PLATFORM=offscreen pytest -q
python tests/audit/audit_color.py        # color-accuracy report (Classic vs Scientific, synthetic film)
```
610 tests (GPU tests run on a real display: `pytest tests/test_gpu.py`). `tests/test_scientific.py` and `tests/test_film_profile.py` measure color accuracy (grey ΔE, neutrality,
film base, B&W, scan-exposure invariance, preview = export); `tests/test_gui_scientific.py` drives the pickers, Auto print,
profiles and import through the real window. `tests/test_engine_golden.py` keeps the Classic engine unchanged; the others cover the
color pipeline, crop, flat-field, filename templates, sessions, settings migration, TIFF/XMP and the hot folder.
`tests/test_gui_workflow.py` exercises real Qt widgets with isolated temporary settings and synthetic scans.

## Contributing and support
Bug reports, ideas and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) ·
[open an issue](https://github.com/saidmrigua/SmNeg/issues/new/choose) · [code of conduct](CODE_OF_CONDUCT.md) ·
[security policy](SECURITY.md). To cite SMneg, see [CITATION.cff](CITATION.cff).

## License
**Code:** Apache License 2.0, Copyright © 2026 Said Mrigua. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
You may use, modify and share the code under that license, keeping the copyright and attribution notices.

**Photographs, video and tutorial slides** in `docs/images/` and `docs/media/` are © 2026 Said Mrigua, all rights
reserved. They are included to illustrate the software and may not be reused without permission.

Third-party libraries keep their own licenses: see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
The pre-built apps contain them.

---

<div align="center">

**SMneg** · Created and developed by **Said Mrigua**, photographer, Morocco

Copyright © 2026 Said Mrigua · Code licensed under Apache-2.0 · Sample photographs © Said Mrigua, all rights reserved

[smneg.saidmrigua.com](https://smneg.saidmrigua.com/) · [saidmrigua.com](https://saidmrigua.com/) · [@mrigua_said](https://www.instagram.com/mrigua_said/) · [Source](https://github.com/saidmrigua/SmNeg) · [Releases](https://github.com/saidmrigua/SmNeg/releases) · [Report an issue](https://github.com/saidmrigua/SmNeg/issues)

</div>
