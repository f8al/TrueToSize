# TrueToSize

Closed-loop calibration for FDM printers with an ordinary flatbed scanner: print a small sample, scan it,
let a script measure it, change one setting, repeat.

**Work in progress.** These are the scripts and results of our first full pass on one printer (an Ender 3 with a
Clockwork 2 extruder, Klipper, 0.5 mm nozzle, blue PETG). They are not a finished tool yet, and nothing here has
been tried on a second machine.

![The combined test sheet as the scanner sees it](docs/img/combined-sheet.jpg)

## Why a scanner

A 1200 dpi scan has a pixel of 21 µm. A line printed straight on the sheet has its height set by the nozzle, so its
**width shows how much plastic really came out**, at every point along the filament. That turns "looks a bit
under-extruded" into a number, and the number into a setting.

## What came out on our printer

| Test | Found | Changed |
|---|---|---|
| Rhythm of the feed | Lines went thin once per turn of the extruder's drive gear, ±8 % | Extruder taken apart, cleaned, greased: ±1 % |
| Maximum flow | 255 °C feeds evenly up to 20 mm³/s | Limit in the slicer 5.4 → 14 mm³/s |
| Pressure advance | Zero error at 0.023, the same in three repeats | 0.05 → 0.023 |
| Nozzle height along X | 0.09 mm too low at the right edge | `[axis_twist_compensation]` in Klipper |
| Flow | Smoothest top surface at 0.95-0.97 | 1.0 → 0.96 |
| Ringing | Y shakes at 33 Hz | Input shaper on, acceleration 4000 → 3000 |

### The extruder slipped once per turn
Each row is one printed line; red is where plastic is missing. The diagonal is the giveaway: the fault follows the
filament, not the place on the bed.

![Before and after the repair](docs/img/extruder-before-after.png)

### Pressure advance
At every change of speed the script adds up the plastic too much or too little. It must grow along a straight line
whose slope is known in advance, and it does: 9.8 measured, 9.6 expected.

![Pressure advance](docs/img/pressure-advance.png)

### A sagging beam
Slow lines got wider to the right in every print. From the width comes the height of the nozzle.

![Nozzle height along X](docs/img/beam-sag.png)

### Ringing
![Waves after the corners](docs/img/ringing.png)

### Elephant foot and flow tiles
The comb is printed standing and scanned lying on its side, and from below. The tiles are the same patch at nine flows,
each under three directions of light.

![Elephant foot comb, side and soles](docs/img/elephant-foot.jpg)
![Flow tiles](docs/img/flow-tiles.jpg)

### Relief from four scans
Four scans turned by 90° light the print from four sides. That is enough to rebuild its surface:

![Rebuilt relief of torn lines](docs/img/relief-3d.jpg)

## Try it without printing

The repository has one of our scans. This finds the pressure advance from it:

```
pip install -r requirements.txt
python analysis/score_pa.py examples/pa_lines examples/pa_lines/plan.json
```

It should print `zero at PA 0.0227` and write `examples/pa_lines/result.png`.

## Do it on your printer

See [docs/how-to-repeat.md](docs/how-to-repeat.md). Change `generators/printer.json` first: the G-code calls macros
that exist only on our printer. For a Bambu Lab printer pass `--printer`, for example `--printer bambu-h2d`; see
[Bambu Lab printers](docs/how-to-repeat.md#bambu-lab-printers).

## What is not proven yet

- Everything was measured on one printer, one scanner and one plastic.
- **X resonance.** We use 40 Hz, from ripples at a single speed. The wave is 2 mm long, which is also the pitch of a belt
  tooth, and the corners on the combined sheet did not confirm it.
- **Input shaping** has not been checked by a scan with it switched on.
- **Retraction.** Strings were there at every length from 0 to 1.6 mm, so the test gave no better setting.
- **Elephant foot** was about 0.26 mm per side, but measured before the beam was corrected.
- **3D relief.** Fine shape is measured. For the combined sheet the heights of whole blocks come from the G-code.

## What is where

| Folder | Contents |
|---|---|
| `generators/` | Scripts that write the G-code, a JSON plan of every line and a preview |
| `analysis/` | Scripts that measure the scans |
| `viewer/` | Pages that show the relief in 3D (interface in Russian) |
| `examples/` | One scan to try the analysis on |
| `docs/` | How to repeat it; in Russian: the [extruder check](docs/workflows/extruder-check.ru.md) and an [almanac of FDM calibrations](docs/calibration-almanac.ru.md) with its [sources](docs/research-notes/) |

The idea of rebuilding relief from four flatbed scans comes from LUMEN-PS by Giorgi Samukashvili.

## License

[MIT](LICENSE)
