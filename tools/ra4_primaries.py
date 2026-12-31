# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Derive the RA-4 paper matrix used by the Print profile (smneg/colour.py: PAPER_TO_REC2020).

A chromogenic (RA-4) colour paper forms its picture with three dyes: cyan (made by the red-sensitive layer),
magenta (green) and yellow (blue). What the eye sees is the paper's reflectance spectrum: the white base seen
through the three dyes (Beer-Lambert), under the viewing light.

This script models that spectrally and finds the 3 x 3 matrix that takes the three layers' print light (0..1 per
channel, as paper.py gives it) to linear Rec.2020, as well as a 3 x 3 matrix can: a least-squares fit over the
colours the paper can make, with greys kept exactly neutral. The dye curves are a generic model of modern RA-4
dyes (peak wavelengths, band widths and unwanted absorptions typical of published dye sets); they are not
measurements of one product.

Needs colour-science (a development tool only; SMneg itself does not use it):  python tools/ra4_primaries.py
"""
import numpy as np
import colour

SHAPE = colour.SpectralShape(380, 730, 5)
WL = SHAPE.wavelengths
CMFS = colour.MSDS_CMFS["CIE 1931 2 Degree Standard Observer"].copy().align(SHAPE).values
D50 = colour.SDS_ILLUMINANTS["D50"].copy().align(SHAPE).values
DMIN, DMAX = 0.05, 2.00                      # as smneg/paper.py
BASE = 10.0 ** -DMIN                         # the paper base, spectrally flat


def band(peak, left, right, height=1.0):
    """An absorption band: a Gaussian with its own width on each side of the peak."""
    sigma = np.where(WL < peak, left, right)
    return height * np.exp(-0.5 * ((WL - peak) / sigma) ** 2)


# spectral density of each dye for a peak density of 1 (main band + unwanted absorptions)
CYAN = band(655, 45, 60) + band(560, 40, 40, 0.12) + band(440, 45, 45, 0.08)
MAGENTA = band(548, 30, 24) + band(440, 35, 35, 0.15)
YELLOW = band(446, 40, 30)
DYES = np.stack([CYAN, MAGENTA, YELLOW], 1)                 # (wavelengths, 3)


def xyz(reflectance):
    """Spectral reflectance(s) (..., wavelengths) -> XYZ under D50, Y = 1 for a perfect white."""
    return (reflectance * D50) @ CMFS / (D50 @ CMFS[:, 1])


def spectrum(amounts):
    """Peak densities of the three dyes (..., 3) -> the print's reflectance spectrum."""
    return BASE * 10.0 ** -(np.asarray(amounts) @ DYES.T)


def balance():
    """Dye amounts per unit of layer density that make an equal-density grey neutral under D50 (a paper is
    balanced by its maker so that a neutral exposure prints grey)."""
    white = xyz(spectrum([0, 0, 0]))
    scale = np.ones(3)
    for _ in range(60):                                     # Newton on the two colour differences
        def cast(s):
            lab = colour.XYZ_to_Lab(xyz(spectrum(0.74 * s)), colour.XYZ_to_xy(white))
            return lab[1:]
        now = cast(scale)
        jac = np.empty((2, 2))
        for k, index in enumerate((0, 2)):                  # cyan and yellow against magenta
            step = scale.copy(); step[index] += 1e-4
            jac[:, k] = (cast(step) - now) / 1e-4
        delta = np.linalg.solve(jac, -now)
        scale[[0, 2]] += delta
        if np.abs(now).max() < 1e-7:
            break
    return scale


SCALE = balance()
WHITE = xyz(spectrum([0, 0, 0]))                            # paper white under D50
D65 = colour.xy_to_XYZ(colour.CCS_ILLUMINANTS["CIE 1931 2 Degree Standard Observer"]["D65"])
ADAPT = colour.adaptation.matrix_chromatic_adaptation_VonKries(WHITE, D65, "Bradford")   # paper white -> D65


def paper_xyz(light):
    """Print light of the three layers (..., 3: red, green, blue channel, 0..1) -> XYZ, paper white = D65 white."""
    light = np.clip(np.asarray(light, float), 0, 1)
    density = -np.log10(light * (10 ** -DMIN - 10 ** -DMAX) + 10 ** -DMAX) - DMIN      # layer density above Dmin
    return xyz(spectrum(density * SCALE)) @ ADAPT.T


def fit():
    """The matrix M with M @ light closest to the paper's XYZ over its gamut, greys exactly neutral."""
    steps = np.array([0.0, 0.02, 0.05, 0.1, 0.18, 0.3, 0.45, 0.6, 0.8, 1.0])
    light = np.stack(np.meshgrid(steps, steps, steps, indexing="ij"), -1).reshape(-1, 3)
    target = paper_xyz(light)
    weight = 1.0 / (target[:, 1] + 0.03)                    # relative error: dark colours count too
    # greys: M @ (1, 1, 1) = white. Solve for the first two columns, the third follows.
    a = (light[:, :2] - light[:, 2:3]) * weight[:, None]
    b = (target - light[:, 2:3] * D65) * weight[:, None]
    two, *_ = np.linalg.lstsq(a, b, rcond=None)
    matrix = np.column_stack([two[0], two[1], D65 - two[0] - two[1]])
    model = light @ matrix.T
    de = colour.delta_E(colour.XYZ_to_Lab(np.maximum(target, 1e-6), colour.XYZ_to_xy(D65)),
                        colour.XYZ_to_Lab(np.maximum(model, 1e-6), colour.XYZ_to_xy(D65)), method="CIE 2000")
    return matrix, de


if __name__ == "__main__":
    np.set_printoptions(precision=4, suppress=True)
    print("dye balance (cyan, magenta, yellow amount per unit of layer density):", SCALE)
    for name, amounts in (("red     (magenta + yellow)", [0, 1, 1]), ("green   (cyan + yellow)", [1, 0, 1]),
                          ("blue    (cyan + magenta)", [1, 1, 0]), ("cyan", [1, 0, 0]), ("magenta", [0, 1, 0]),
                          ("yellow", [0, 0, 1]), ("black", [1, 1, 1])):
        value = xyz(spectrum(np.array(amounts) * (DMAX - DMIN) * SCALE))
        lab = colour.XYZ_to_Lab(value, colour.XYZ_to_xy(WHITE))
        print(f"  paper {name:26s} xy {colour.XYZ_to_xy(value).round(3)}  Lab {lab.round(0)}")
    # what smneg/colour.py uses: the paper's own red, green and blue as primaries, white = D65
    primaries = np.array([colour.XYZ_to_xy(xyz(spectrum(np.array(a) * (DMAX - DMIN) * SCALE)))
                          for a in ([0, 1, 1], [1, 0, 1], [1, 1, 0])])
    print("PAPER_PRIMARIES =", tuple(tuple(float(v) for v in row) for row in primaries.round(4)))
    to_xyz = colour.normalised_primary_matrix(primaries, colour.XYZ_to_xy(D65))
    for space in ("ITU-R BT.2020", "sRGB"):
        rgb = colour.RGB_COLOURSPACES[space].matrix_XYZ_to_RGB @ to_xyz
        print(f"paper -> {space}:\n{np.array2string(rgb, precision=4)}\n   smallest coefficient {rgb.min():.4f}")
    # how well a 3 x 3 matrix can stand for the paper (which mixes its dyes subtractively)
    steps = np.array([0.0, 0.02, 0.05, 0.1, 0.18, 0.3, 0.45, 0.6, 0.8, 1.0])
    light = np.stack(np.meshgrid(steps, steps, steps, indexing="ij"), -1).reshape(-1, 3)
    target = paper_xyz(light)
    d65 = colour.XYZ_to_xy(D65)
    best, _ = fit()
    srgb = np.linalg.inv(colour.RGB_COLOURSPACES["sRGB"].matrix_XYZ_to_RGB)
    for name, matrix in (("the channels read as sRGB", srgb), ("the paper's primaries (used)", to_xyz),
                         ("least-squares fit (flat, not used)", best)):
        de = colour.delta_E(colour.XYZ_to_Lab(np.maximum(target, 1e-6), d65),
                            colour.XYZ_to_Lab(np.maximum(light @ matrix.T, 1e-6), d65), method="CIE 2000")
        print(f"  {name:36s} against the spectral paper: mean dE2000 {de.mean():.1f}, worst {de.max():.1f}")
