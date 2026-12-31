# Changelog

All notable changes are listed here. Format based on [Keep a Changelog](https://keepachangelog.com/),
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Planned
- Split `window.py` into smaller modules (needs GUI testing).
- Code signing / notarization of the macOS app and signing of the Windows app.
- Real-hardware testing on Windows.

## [0.2.2] - 2026-12-31
Shooting the roll from SMneg: projects, a Camera window with direct tethering, and a faster, more careful print.
(0.2.1 was not published: everything since 0.2.0 is listed here.)

### Added
**Camera**
- **Camera window** (`Camera`, ⇧⌘K): direct tethering through gPhoto2 (Nikon, Fujifilm, Canon, Sony …; the library
  comes with the macOS app): connect, ISO, shutter, aperture, quality, white balance, live view, and SHOOT (Space)
  straight into the project, with numbered names after the project's.
- **Nikon SDK driver** (optional, macOS, Z bodies): a small native helper you build from Nikon's own download
  (`native/nikon-helper`). Nikon's files are not part of SMneg.
- **All settings…**: every setting the camera offers, with search. **Saved setups**: the camera's settings under a name.
- **Watch**: shots taken with the camera's own shutter or a cable release come into the project.
- **Positive live view**: the negative shown inverted while you frame and focus; after the first shot it is drawn by the
  editor's own engine, with the roll's film base, colour and tone profile.
- Live view tools: focus peaking, click to focus, AF and focus steps, magnify, grid and rulers, rotation, camera info.
- **Frame**: finds the film frame in the live view and shows its tilt and its distance from the centre.
- **Level**: is the camera square to the film? Read off the holder's opening, to a few hundredths of a degree.
- **Auto exposure**: test RAWs find the shutter speed that puts the clearest film at 70 % of the sensor's range. ISO and
  aperture stay yours.
- **Shoot flat field** and **Pick film base** (a click or a box on the live view).
- **Camera log** (`~/Library/Logs/SMneg/camera.log`; a click on the status line opens it).
- **⌘↩** shoots from anywhere in SMneg (the connected camera, or NX Tether).

**Projects**
- **Projects** (⇧⌘O): a library of every roll with its cover, title, film, date and frame count; search and sort.
- **Several rolls in one project**, each with its own film base and colour.
- **Backups**: a copy of the project file every ten minutes of work, and before a save that would drop many frames.
- Projects open in seconds: decoded previews are kept in the project (`.smneg/previews`; the folder can be deleted).

**Picture**
- **Print tone profile**: a printing paper's characteristic curve, with the RA-4 paper's own primaries.
- **Shadows, highlights and a free tone curve** (`U`), **colour by tone range**, and **skin protection**.
- **Cineon tone profile with a 3D LUT** of your choice; the **Warm Print** look comes with SMneg.
- **Black Pick** (`G`; `⌘G` for the whole roll) and **Area Pick** (`I`: exposure and contrast read from a part).
- **Auto Crop** (`C` this frame, `⇧C` or `⇧K` every frame), **Crop on import** and **Auto Rotate** (`J`). `C` took 5 % off each
  side before; it finds the picture now (the Classic engine still trims). Pictures that are dark along their edges are found too.
  A frame that cannot be told for sure is left whole.
- **Previews, 100 % zoom and export on the GPU** (Scientific engine); the CPU stays the reference and the fallback.
- **Film calibration reads a Spyder Checkr 24 too**, and says when a chart was not read.

**Output**
- **Export colour space**: sRGB, Display P3 or Rec. 2020, with the matching ICC profile.
- **Contact sheet** (⇧⌘E): the roll on a page as PDF, JPEG or PNG. **Export This Frame**: one picture alone.
- **Updates**: SMneg asks GitHub once at start which release is the latest; nothing is installed without your yes.

### Changed
- The main window's bars were rebuilt: a header, the keys and a set-up bar that wrap on a narrow window.
- **Flat field**: the light is fitted as a smooth surface, so dust and the holder's edge do not print into the pictures.
  Changing it no longer freezes the window, and the film bases are measured again through it.
- Changing the engine reads several frames at a time.
- A film profile no longer follows you into a new project.
- SMneg saves the project when it is stopped from outside (SIGTERM, Ctrl-C).
- The macOS app is built for macOS 14 and newer (its camera library needs it).

### Good to know
- The Camera window was developed on a Nikon Z 8, mostly with the Nikon SDK driver. Through gPhoto2, what a camera can do
  depends on gPhoto2's support for it. Reports are welcome, with the camera log.
- On Windows the Camera window needs the `gphoto2` program and has not been tried on real hardware.

### Fixed
- Flat field: a reference shot through the empty film holder was refused ("too uneven or partially obstructed"). Only
  the holder's window is read now; a hand or a card across the light is still refused.
- Film profile: a profile kept from a chart that was not read took the colour out of the roll without a word. SMneg
  asks before using one, and says it when a project is reopened with one.
- Auto print: the film base prints black in every channel (the rebate could come out dark blue).
- A roll's film base is never measured again on a picture when the flat field changes.
- Original (`O`): the whole picture is shown (it was cut on the right).
- A frame whose file is there but cannot be read by this version stays in the session, with its settings. It was left out
  at the next save.

## [0.2.0] - 2026-11-11
Answer to the community's IT8 test of 0.1.0 (see `AUDIT_REPORT.md`): a new, measured inversion engine.

- **Scientific engine** (new default for new sessions; `ENGINE` menu next to the tone profile):
  measured film base (rebate auto-detection, bare light and film holder rejected), density above base,
  roll-level neutral balance of the three dye layers, partial auto-exposure, printer lights in log exposure
  (1 point = 0.025 log E), scene-referred tone with a soft highlight shoulder, sRGB output.
  B&W negatives are detected and rendered neutral. Sessions saved earlier keep the Classic engine.
- **Film base reference**: measure the base on 1–3 scans of clear film (the roll's leader); used for the
  whole roll, saved with the session. Fixes the colour cast of tight 35 mm scans without a visible rebate.
- A detected rebate must be a strip along a side of the frame with the roll's colour; bright picture
  areas at an edge (sky, wall) are no longer taken for the film base.
- **Grey picker** (`N`) and **film-base picker** (`B`, `⇧B` = automatic) in the enlarged view; work at any
  rotation, crop, straightening or zoom. The picked base is saved with the session and used by the roll.
- **Auto print** (Scientific engine, on by default, `L`): the Classic rendering (open shadows, bright
  mid-tones) with the roll's colour: each channel is normalized between its shadow and highlight ends, and
  the colour part of those ends is the median of the roll's frames; off = flat master. The film holder,
  sprocket holes and bare light are kept out of the statistics.
- **Several grey picks** (`N` again on a lighter or darker grey, `⇧N` clears): also corrects the tilt
  between the dye layers, i.e. casts in the highlights or shadows.
- **Roll balance**: save the dye balance measured on a full roll as a film profile and reuse it on short
  rolls or single frames of the same film (`FILM` menu).
- Auto print smooths the colour noise it amplifies (edge-aware, brightness and grain untouched).
- **Meter** choice for Auto print brightness: Frame (default), Balanced or Roll lock. Colour always comes
  from the roll, except for frames on another film base.
- B&W detection no longer mistakes a colourless colour frame (plain sky) for B&W: a base with the
  orange mask is always colour film.
- **Film profile** (`FILM` button): calibrate a film + rig from a ColorChecker photographed on the film
  (4 clicks): density crosstalk matrix, dye-layer slopes and film contrast; saved, reusable, per session.
  See `docs/calibration.md`.
- RAW decoding pins LibRaw's scale (`adjust_maximum_thr=0`): every frame of a roll on the same scale.
- **Camera profile** (`CAMERA` button): loads an IT8 profile report from `it8_profiler` (camera + light),
  applied by the Scientific engine in linear light (on scene exposure when Auto print is on),
  neutral-preserving; saved with the session.
- Color keys range ±50 (was ±20) to leave room for picked corrections.
- Exports (JPEG and 16-bit TIFF) embed an sRGB ICC profile. `tifffile` is now a required dependency.
- Info bar shows the C/M/Y/D values and how the film base was found.
- `C` (auto-crop) no longer discards a manual crop: it says so and leaves the crop (`K` changes or removes it).
- Windows file version follows the app version; the built app's `--self-test` now also runs the Scientific
  engine and checks the ICC profile of exported TIFF and JPEG files.
- Sharpness radius follows the image size, so the export matches the preview.
- HOLD no longer reverts color/density edits; turning HOLD on is a single undoable step.
- Camera RAW from Canon, Sony, Olympus/OM, Panasonic, Pentax and the other formats LibRaw reads
  (0.1.0 accepted only Nikon, Fujifilm and DNG).
- JPEG, PNG and 8-bit TIFF scans are decoded as sRGB-encoded values (they were treated as linear).
- An ICC profile embedded in a TIFF, JPEG or PNG scan now decides how it is linearized (Scientific engine):
  gamma-encoded 16-bit TIFFs and Adobe RGB files no longer invert with wrong tones.
- The app's windows are declared sRGB: on wide-gamut displays (macOS) the preview is colour-managed and matches
  the exported files. JPEG exports also carry the EXIF ColorSpace tag.
- Mirror always flips the picture left to right as seen, also on frames rotated 90° or 270°.
- Grey picks after the second one keep C/Y trims made by hand.
- Copy / paste (`⌘C` / `⌘V`) in the Scientific engine now also carries the measured print settings (exposure,
  contrast, colour balance), so the pasted frame is printed like the copied one; `⇧⌘V` releases it.
- Folder import decodes previews in parallel (about 2.5× faster) and lists the files it could not read.
- A blank (black) frame on a roll no longer breaks the roll analysis.
- Accuracy tests (`tests/test_scientific.py`, `tests/test_film_profile.py`) and an audit harness
  (`tests/audit/`).


## [0.1.0] - 2026-11-08
Refreshed first release: includes the corrections below, with the original release archived.

### Fixed
- A manual crop now stays on the same part of the picture when you rotate or mirror the frame (before, the crop box
  stayed at the same place on screen and framed something else). The straighten angle follows too, also when frames
  receive rotation / mirror through Copy-Paste or Hold. Crops saved by earlier versions are read as they were.
- 16-bit TIFF input is decoded without being reduced to 8 bits first (the inversion formulas are unchanged;
  8-bit TIFF, JPEG, PNG and RAW inputs give the same results as before).
- Export no longer writes a preview-resolution image when the full-resolution decode fails: that frame is listed as
  *not exported* and nothing is written for it.
- Session files are validated (structure and types) before use; a file with valid JSON but the wrong structure now gives a
  clear error instead of failing later.
- Three remaining French status messages are now English.

### Added
- Creator attribution in the app and Windows executable; LICENSE, NOTICE and third-party notices in native bundles.
- Offscreen Qt workflow tests; 221 tests pass.
- An explicit first-release refresh mode keeps the tag, source archives and downloadable packages consistent, with a backup of the previous release.
- Release workflow: tests must pass on macOS and Windows before anything is built; each app runs a start-up
  self-test; the macOS app is labelled arm64 (`SMneg-macOS-arm64.dmg`) and the Windows app `SMneg-Windows-x64.zip`.
- CI installs the wheel and the sdist into a clean environment; `tests/test_versions.py` keeps version numbers in sync.
- Tests for 16-bit TIFF precision and orientation, session validation, exact parallel/sequential equality and unreadable files.

### Initial public release
First public release. SMneg is the open-source version of an existing in-house film-negative inversion tool
(previously an unreleased "Frontier SP-500 Master v6" controller).

### Added
- Tests (44) including a golden test that pins the inversion engine to reference outputs; CI on macOS and Windows.
- Documentation (`docs/`), screenshots, GitHub Release with macOS `.dmg`, Windows `.zip`, wheel and sdist.
- Session information at *New Session*, with presets, autocomplete and validation; it pre-fills the export dialog.
- Export: JPEG (8-bit) and TIFF (16-bit, XMP), filename templates with variables, `metadata.json`, a pipelined
  exporter, a *Current frame* button.
- Undo/redo, in-place zoom with full-resolution decoding, flat-field correction, shortcuts help (F1).

### Changed
- Renamed to **SMneg**; the UI is now English and brand names were removed from it.
- A larger, centered **PASS** mark on skipped frames.
- Settings migrate automatically from the old settings store; sessions from earlier versions still open.
- Windows support: capture is disabled outside macOS and keyboard hints show Ctrl/Alt/Shift.

### Unchanged
- The negative inversion algorithm (`load_negative_base`) is identical to the original.

[Unreleased]: https://github.com/saidmrigua/SmNeg/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/saidmrigua/SmNeg/releases/tag/v0.2.2
[0.2.0]: https://github.com/saidmrigua/SmNeg/releases/tag/v0.2.0
[0.1.0]: https://github.com/saidmrigua/SmNeg/releases/tag/v0.1.0
