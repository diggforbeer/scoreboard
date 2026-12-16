# Enclosure

OpenSCAD models for a 3D-printed case holding the Raspberry Pi and the
chained HUB75 panel(s). There is one design, **v3**, in a Pi 4 and a
Pi 3 Model B+ variant. Earlier iterations (v1, v2) were removed; they
remain in git history.

## `scoreboard-case-v3.scad` / `scoreboard-case-v3-pi3b.scad` (current)

A rework after printing and fitting the earlier v2 design. The two files are identical
except for `pi_model` (`4` or `3`), which only changes the port
faceplate -- the Pi 3 Model B+ has its Ethernet and USB jacks in swapped
positions. The board variant and `case_version` are printed as raised
text on the inside of the back wall, along with the repo URL, so a
printed case can be matched to its source; bump `case_version` with
every design change.

What changed from v2:

- **Power brick moves outside.** Having it inside blocked access to the
  Pi. A 22mm hole, centred on the end wall opposite the Pi (the right wall by default), takes a panel-mount 5.5mm barrel
  jack (nut inside, flange outside) that feeds the matrix hat. The nut's
  size is an assumption (30mm across, 3mm of room: `jack_nut_d` /
  `jack_nut_room`), and an `assert` stops the render if it would hit the
  nearest bottom magnet pad; measure the real nut and adjust.
- **Pi against an end wall**, `pi_side` = `"left"` (the default: the HUB75
  ribbon runs to the first panel's input, which is at the left) or `"right"`,
  USB/Ethernet end out through a port
  faceplate -- on the Pi 4, one wide opening spanning both USB jacks (no
  pillar between them, sized from measured jack shells 14.5 and 15.1mm wide,
  3.72mm apart) and a separate Ethernet opening; the Pi 3B+ is the same
  idea, sized from its own measured jacks (USB shells 15 x 16mm with 3.2mm
  between, RJ45 16 x 14mm) with 0.9mm of clearance all round. An external USB speaker can plug straight in. The board sits 5mm
  off the floor (the 3.5mm audio jack overhangs its bottom edge ~3mm).
  Standoffs are cones (16mm base, 9mm top, 12mm tall) so they don't snap off. The port openings and the push button sit on the board, so they follow the standoff height (`pi_lift`); the Pi 3B+ file still has the 6mm standoffs.
- **Power-cord clips.** One long U per panel on the "top" wall (the one with the magnet pads), between two pads, opening toward the back wall where the label text is so the cord slips in from the back. The wall is one side of the U, a parallel arm is the other, and a base at the front joins them; the 4-wire panel power lead lies along the wall between them. Printed back face down, the arm hangs 10mm in the air, so print with supports under it. Sizes (`cord_clip_*`) are a guess at the bundle; measure it and adjust.
  Tilted vent slits through the back wall behind it (#49). With the Pi on
  the left the board is turned 180 degrees (ports facing the left wall), so
  its GPIO header edge is at the bottom of the case and the HDMI/audio edge
  at the top.
- **Magnetic panel mounting.** The panels' own magnetic screws land on
  16mm steel washers glued into pads on the top and bottom walls; the old
  ledge is gone and the panel fronts sit flush with the case. Magnet
  positions were read from a photo of the panel backs -- the washers are
  oversized to absorb a couple of mm of error. The bottom magnets of
  the panel that would sit over the Pi/hat have no pad (with the Pi on the
  left that is the first two, 16 and 94mm in; unscrew those). A half-circle finger notch in each side wall's
  front edge helps pull the panels off.
- **Light sensor (#44/#45)** in the model's y=0 wall, which is the real TOP of
  the mounted case (see "Mounted upside down" below), just left of the speaker
  grille at the jack's end (the right panel by default; that panel's middle
  y=0-wall magnet has no pad, so it is held by its other five): the
  GY-302/BH1750 board
  slides into rails from the open front, chip facing a 6mm window, until
  it hits a stop. The chip-side step is trimmed to 0.8mm (`bh_step_ov`)
  so a part near the board edge doesn't catch. Mounted, it faces up, so it
  reads room light as long as the top of the case isn't against a surface.
- **Push button (#50)**, 7mm, on the Pi's wall above the Pi as mounted (toward
  y=0, the real top; forward in z so it clears the port openings).
- **Speaker grilles (#114)** in the same y=0 wall (the real top when mounted),
  one per panel, each in the middle of the widest free gap there (clear of the
  magnet pads, the Pi, the seam flange and the end walls; computed, so it
  follows `pi_side`), firing up.
  Still sized for a placeholder 40mm driver (`speaker_d`/`speaker_depth`).
- **Seam gap.** The two panels sit `panel_gap` = 2mm apart, with the split
  and the seam flanges centred in that gap, so the flanges clear the panels'
  ends. Each panel's magnet pads are placed from its own left end, so they
  stay aligned with that panel's magnets whatever the gap is.
- **Bolted seam.** Still two halves split at the panel seam (`part` =
  `"left"` / `"right"`), now joined by a 5mm internal U-flange on each
  half (back, top and bottom walls) with five M3 bolts -- heads on the
  left half, nuts captured in hex pockets on the right. Nothing crosses
  the cut, so each half is one clean solid for the slicer.

Hardware: 5x M3x10 socket-head bolts + nuts (seam), 4x M2.5 screws (Pi),
9x ~16mm steel washers (magnet pads), panel-mount 5.5mm barrel jack
(22mm hole), 7mm momentary button.

Still open: the speaker grille's hole size/pitch (generic until a real
driver is picked), and confirming the magnet
positions and right-panel stability on a full print.

## `legs/scoreboard-legs.scad`

Retro 70s-style furniture legs to glue under the case after printing:
splayed, tapered round legs with a ferrule band near the foot and a flat
foot, each on a 28mm square glue plate (its flat face goes against the
case's bottom wall; the version is raised on the plate's edge). The four
legs are one part rotated 90 degrees, so **print four of
`legs/scoreboard-legs-leg.stl`**. It is printed plate-down with no supports (the
leg leans only ~11 degrees from vertical). Defaults: 100mm floor to case,
8 degree splay, 24mm tapering to 14mm; every number is a parameter at the
top. `part` is `preview` (legs under a stand-in slab, the image
`legs/scoreboard-legs.png`), `leg` (the printable one) or `set` (four on one bed).
`case_w`/`case_d` mirror the case's outside size: update them if that changes.

## Mounted upside down

The case as modelled is not the way up it mounts. Hung or stood up, it is the
model turned 180 degrees about the front-back axis, which is what the Pi's
cables and board orientation needed: the Pi ends up on the RIGHT, with the
Ethernet jack at the bottom and the USB jacks above it. So in the `.scad`
files and in the text above, "bottom" (y=0) is the real top, "top" is the real
bottom and "left" is the real right. The coordinates and the `top`/`bottom`
names stay as modelled; the raised version label is turned round so it reads
upright when mounted. The exported STL file names are the exception: they are
as mounted, so `-right.stl` is the half with the Pi (the model's `part="left"`),
and `-left.stl` is the model's `part="right"`.

## Shared conventions

All panel dimensions at the top of each file come from the spec sheet in
`CLAUDE.md`'s Hardware facts section. earlier versions' `panel_depth` was an
estimate; v3 uses the measured panel thickness (`panel_t`, 15mm) and the
panel + magnet-screw depth (`mag_total_t`, 27mm). `wall` (2.4mm) assumes a 0.4mm nozzle at
~6 perimeters; adjust to your printer/slicer if different. Both print
without supports: flat base (the back wall), no overhangs beyond 45°,
open front face.

Every design change bumps `case_version` and regenerates the preview
images (`scoreboard-case-v3.png`, `scoreboard-case-v3-pi3b.png`) and the
printable STLs (`*-left.stl`, `*-right.stl`), all beside the models, with
`scripts/enclosure.sh all` -- see `CLAUDE.md`. The STLs are ready to slice
as they are; they match the `case_version` printed on the part.

```bash
# Preview
openscad enclosure/scoreboard-case-v3.scad

# Render a still, e.g. for a quick visual check
openscad -o case.png --imgsize=1600,500 \
  --camera=162,42,300,0,0,0,600 --projection=ortho \
  enclosure/scoreboard-case-v3.scad

# Export the two printable halves. The file names are as mounted, so the
# model's "left" half (the Pi's) is the right one; scripts/enclosure.sh does this.
openscad -D 'part="left"'  -o case-right.stl enclosure/scoreboard-case-v3.scad
openscad -D 'part="right"' -o case-left.stl  enclosure/scoreboard-case-v3.scad
```
