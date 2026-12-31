#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
#
# Build SMneg's Nikon camera helper against Nikon's Remote SDK (Z series), which you download from Nikon
# yourself. Nothing of Nikon's goes into SMneg's repository: the SDK's headers are read from your copy, and its
# runtime files are copied next to the helper in your own Library folder.
#
#   native/nikon-helper/build.sh "/path/to/S-SDKZ-210BF-ALLIN"      (or the folder that contains it)
#
# Result: ~/Library/Application Support/SMneg/nikon-helper/bin/smneg-nikon-helper  (SMneg finds it there)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
sdk_arg="${1:-${NIKON_SDK:-}}"
if [ -z "$sdk_arg" ]; then
    echo "usage: $0 /path/to/Nikon/S-SDKZ-xxx-ALLIN" >&2
    exit 2
fi
mac="$(find "$sdk_arg" -type d -path '*Module/Mac' -maxdepth 4 | head -1)"
if [ -z "$mac" ] || [ ! -f "$mac/HeaderFile/Maid3.h" ] || [ ! -f "$mac/BinaryFile/TestApp.zip" ]; then
    echo "Nikon's Remote SDK for macOS was not found under: $sdk_arg" >&2
    echo "(expected Module/Mac/HeaderFile/Maid3.h and Module/Mac/BinaryFile/TestApp.zip)" >&2
    exit 1
fi

out="${SMNEG_NIKON_HELPER_DIR:-$HOME/Library/Application Support/SMneg/nikon-helper}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

echo "SDK:    $mac"
echo "Output: $out"

# Nikon's runtime: the module next to the helper, its libraries in ../Frameworks (the module's own load paths)
# Everything is built in a staging folder first: a failed build leaves the working helper in place.
unzip -q "$mac/BinaryFile/TestApp.zip" -d "$work" -x '__MACOSX/*'
stage="$work/stage"
mkdir -p "$stage/bin" "$stage/Frameworks"
cp -R "$work/TestApp/TestApp/TypeCommon Module.bundle" "$stage/bin/"
cp -R "$work/TestApp/Frameworks/." "$stage/Frameworks/"

# The SDK reads three profiles from NX Tether's folder. Install them only when missing: never overwrite the
# ones NX Tether keeps up to date.
profiles="$HOME/Library/Preferences/Nikon/NXTether"
mkdir -p "$profiles"
for name in DC_PTP_Config.config MaidLayer.config RangeValue.config; do
    if [ ! -f "$profiles/$name" ]; then
        cp "$work/TestApp/TestApp/$name" "$profiles/$name"
        echo "Installed $name into $profiles"
    fi
done

# readable names for the numeric settings, generated from Nikon's own header (into the temporary folder only)
python3 -I "$here/gen_names.py" "$mac/HeaderFile/Maid3d1.h" "$work/nikon_names.inc"

xcrun clang++ -std=gnu++17 -fobjc-arc -O2 -arch arm64 -arch x86_64 -mmacosx-version-min=12.0 \
    -Wno-deprecated-declarations -Wno-nullability-completeness -Wno-comment \
    -I "$mac/HeaderFile" -I "$work" \
    -framework Foundation -framework CoreFoundation \
    -Wl,-rpath,@executable_path/../Frameworks \
    -o "$stage/bin/smneg-nikon-helper" "$here/nikon_helper.mm"

mkdir -p "$(dirname "$out")"
rm -rf "$out.previous"
if [ -e "$out" ]; then mv "$out" "$out.previous"; fi
mv "$stage" "$out"
rm -rf "$out.previous"
echo "Built:  $out/bin/smneg-nikon-helper"
