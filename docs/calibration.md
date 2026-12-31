<!-- SPDX-License-Identifier: Apache-2.0 | Copyright 2026 Said Mrigua -->
# Calibrating a film (a colour chart on film)

A film profile makes the Scientific engine measure what it otherwise estimates: dye crosstalk, the
balance of the three dye layers and the film's contrast. One profile describes **one film stock on one
scanning set-up** (light source + camera). Make one per film you use.

The light matters most: a profile made with one light source is wrong with another, and every colour of the roll
shifts. A new project starts on *Automatic*: choose the film's profile again for each roll of that film. SMneg asks
before it uses a profile whose chart was not read.

## Without a chart: keep a roll's balance
The dye balance SMneg estimates is reliable on a full roll with varied subjects, and much less on a single
frame (grey chroma about 5.5 alone, 1.1–1.8 with a saved balance, on the synthetic model). After a good
roll: `FILM` → *Save this roll's colour balance as a film profile…* (at least 6 colour frames). Load it
later for short rolls or single frames of the same film on the same set-up. It holds the balance only: no
crosstalk correction, and the default contrast.

## Shoot the chart
1. One of the two charts SMneg reads, clean and flat:
   - **ColorChecker Classic 24** (X-Rite / Calibrite),
   - **Spyder Checkr 24** (Datacolor): the same 24 colours, laid out differently and with values of its own.

   Another chart, or another page of these products, is not read.
2. Daylight (sun or overcast), even light, no glare on the patches. The chart about a third of the frame.
3. On the film you want to profile (for example Portra 400), three frames: normal, −1 and +1 stop.
4. Develop normally.

## Scan it
Same camera, light, lens and exposure method as your usual scans, flat field on. Include some clear
film (rebate) in the frame if you can, or pick it with `B`.

## Calibrate
1. Open the frame (Scientific engine), `FILM` → *Calibrate from a colour chart on this frame…*
2. Click the centres of the four corner patches (dark skin, bluish green, white, black), in any order.
   The same four colours are in the corners of both charts. SMneg finds which chart it is and which way
   round it lies (upside down or mirrored too), and holds it against that chart's own published colours.
3. Read the result: the chart that was read, and its colour error before → after. Name the profile, save.
   It is stored in `Documents/SmNeg/film_profiles/` and applied to the session.

Use the normal-exposure frame. `FILM` → *Load film profile…* reuses a profile on other rolls of the
same film, and *Automatic* returns to the roll estimate.

## When the chart is not read
A chart that is read leaves a colour error of 2 to 5 after the calibration. When it stays above 10, SMneg
says that the chart was not read and makes no profile: such a profile takes the colour out of every picture
it is used on. Check that
- the four clicks are on the **corner patches**, near their centres (a third of a patch off is fine);
- the chart is one of the two above, whole in the picture, evenly lit and not clipped;
- the film base is right: clear film in the frame, or picked with `B`.
