<!-- SPDX-License-Identifier: Apache-2.0 | Copyright 2026 Said Mrigua -->
# Nikon camera helper (optional, macOS)

SMneg tethers through gPhoto2 out of the box. With a Nikon Z body you can also use **Nikon's own SDK**
(Remote SDK for the Z series: Z8, Z9, Zf, Z6III, Z7II, Z6II, Z5II, Z50II …): the Camera window then offers
**Driver: Nikon SDK**.

The SDK is Nikon's and is **not part of SMneg**: download it from Nikon (you accept Nikon's terms there) and build
the helper against your copy. Its headers are read at build time and its runtime files are copied into your own
Library folder, never into this repository.

## Build
```bash
native/nikon-helper/build.sh "/path/to/S-SDKZ-210BF-ALLIN"
```
Needs the Xcode command-line tools (`xcode-select --install`). The result goes to
`~/Library/Application Support/SMneg/nikon-helper/` (`bin/smneg-nikon-helper` with Nikon's module next to it and
its libraries in `Frameworks/`), where SMneg finds it. `SMNEG_NIKON_HELPER` can point SMneg to another build.

The SDK reads three profiles from `~/Library/Preferences/Nikon/NXTether`; the script installs them only if they are
missing (NX Tether keeps its own up to date there).

## How it works
`nikon_helper.mm` runs Nikon's SDK in a process of its own and speaks the same protocol as
`src/smneg/camera_helper.py` (JSON lines in; framed JSON + JPEG out), so the Camera window, Watch, file naming and
import are shared with the gPhoto2 driver. A crash inside Nikon's library ends the helper only.

- Settings: ISO, shutter, aperture, image quality, white balance (the camera's own value lists).
- Live view: frames pushed by the camera; switched off 3 s after the window stops asking.
- SHOOT: `StartShooting` saves the picture straight into the project's staging folder.
- Watch: pictures the SDK saves while watching (camera shutter, cable release) are reported as they arrive.

Close NX Tether, Camera Control Pro 2, Nikon Transfer 2 and Webcam Utility first: Nikon's SDK talks to one
program at a time.
