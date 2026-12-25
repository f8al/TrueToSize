#!/usr/bin/env python3
"""Temperature x volumetric flow plate, first draft.

One block of solid bands per nozzle temperature. Inside a block every band is printed at a higher
volumetric flow than the one before it, so the band where gaps and ragged lines begin shows how
much plastic the hotend can melt at that temperature. The blocks sit on a two-layer base, and the
plate is printed on a glass sheet that is later laid print side down on the scanner.

Before each block the nozzle waits beside the plate for its new temperature and prints a purge line
there, so the block starts with plastic melted at the right temperature.

Writes the G-code, a JSON plan of every band (for the scan analysis) and a preview PNG.
For Klipper and a 0.5 mm nozzle; set printer.json to your printer first.
"""
import argparse
import json
import math
from pathlib import Path

from plate_common import BED, PRINTER, Z_FEED, Toolpath, bead_area, end_lines, glass_rect, prime, printer_args, solid_layer, start_lines

COLUMNS = 2


def purge(tp, x0, x1, y, h):
    """A thick line there and back beside the plate, on the glass."""
    tp.line(x1, y, 1.0, h, 12, "prime")
    tp.line(x1, y - 1.2, 1.0, h, 12, "prime")
    tp.line(x0, y - 1.2, 1.0, h, 12, "prime")


def build(a):
    w, h = a.width, a.layer
    area = bead_area(w, h)
    pitch = w - h * (1 - math.pi / 4)
    band_h = (a.lines - 1) * pitch
    step = band_h + w + a.band_gap
    block_h = (len(a.flows) - 1) * step + band_h
    rows = math.ceil(len(a.temps) / COLUMNS)
    margin = 5.0
    pw = COLUMNS * a.length + (COLUMNS - 1) * a.block_gap + 2 * margin
    ph = rows * block_h + (rows - 1) * a.block_gap + 2 * margin
    cx, cy = a.center
    x0, y0, x1, y1 = cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2
    c = a.chamfer
    # counter-clockwise; the chamfered front-right corner tells rotation and flip apart on the scan
    plate = [(x0, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1), (x0, y1)]
    purge_ys = [y0 - 8.0 - 3.0 * i for i in range(len(a.temps) + 1)]
    purge_end = purge_ys[-1] - 1.2
    glass = glass_rect(a, ((x0, purge_end), (x1, y1)))

    fastest = max(a.flows) / area
    if fastest > a.max_speed:
        raise SystemExit(f"{max(a.flows)} mm3/s needs {fastest:.0f} mm/s, over the limit of {a.max_speed:.0f}")
    if max(a.temps + [a.base_temp]) > 260:
        raise SystemExit("over 260 C: the printer's own limit is 270")

    tp = Toolpath(a)
    g = tp.g
    g("; TrueToSize temperature x flow plate, draft v0")
    g(f"; filament {a.filament}, bed {a.bed} C, nozzle 0.5, width {w} mm, layer {h} mm, flow multiplier {a.flow}")
    g(f"; temperatures {a.temps} C; flows {a.flows} mm3/s, {a.lines} lines of {a.length} mm each; PA {a.pa}")
    g(f"; plate {pw:.1f} x {ph:.1f} mm centred at {cx}, {cy}; glass {a.glass[0]} x {a.glass[1]} mm centred there too")
    g("; prints on the glass: probes the glass, takes a 4x4 mesh over the plate only, ignores the bed mesh")
    g("; PETG CAN TEAR CHIPS OUT OF BARE GLASS: use a layer of glue stick, and let it cool before removing")
    start_lines(g, a, (x0 - 2, purge_end - 2, x1 + 2, y1 + 2))
    g(f"G0 X{x0:.3f} Y{purge_ys[0]:.3f} F{a.travel * 60:.0f}")
    g(f"M109 S{a.base_temp}")
    prime(g)
    tp.x, tp.y = x0, purge_ys[0]

    tp.layer(h, "prime and first base layer")
    purge(tp, x0, x1, purge_ys[0], h)
    solid_layer(tp, plate, w, h, 20, 30, along_y=False)
    tp.layer(2 * h, "second base layer")
    solid_layer(tp, plate, w, h, 30, a.base_flow / area, along_y=True)

    top = 3 * h
    pull = f"G1 E{-a.retract:.3f} F{a.retract_speed * 60:.0f}"
    push = f"G1 E{a.retract:.3f} F{a.retract_speed * 60:.0f}"
    g("M106 S255")
    blocks = []
    for i, temp in enumerate(a.temps):
        col, row = i % COLUMNS, i // COLUMNS
        bx = x0 + margin + col * (a.length + a.block_gap)
        by = y0 + margin + row * (block_h + a.block_gap)
        tp.layer(top, f"block {temp} C")
        tp.travel(x0, purge_ys[i + 1])
        g(pull)
        g(f"G1 Z3 F{Z_FEED}")
        g(f"M109 S{temp}")
        tp.layer(h, "purge")
        g(push)
        purge(tp, x0, x1, purge_ys[i + 1], h)
        tp.layer(top, f"bands at {temp} C")
        bands = []
        for j, flow in enumerate(a.flows):
            v = flow / area
            y = by + j * step
            g(f";BAND {temp} C {flow} mm3/s = {v:.1f} mm/s")
            for k in range(a.lines):
                ends = (bx, bx + a.length) if k % 2 == 0 else (bx + a.length, bx)
                yk = y + k * pitch
                if k == 0:
                    tp.travel(ends[0], yk)
                else:
                    tp.line(ends[0], yk, w, h, v, f"band{j}")
                tp.line(ends[1], yk, w, h, v, f"band{j}")
            bands.append({"flow_mm3_s": flow, "speed_mm_s": round(v, 2),
                          "x": [round(bx, 3), round(bx + a.length, 3)],
                          "y": [round(y - w / 2, 3), round(y + band_h + w / 2, 3)],
                          # the first lines still use plastic melted during the band before
                          "score_y": [round(y + a.skip_lines * pitch - w / 2, 3), round(y + band_h + w / 2, 3)],
                          "score_x": [round(bx + a.skip_ends, 3), round(bx + a.length - a.skip_ends, 3)]})
        blocks.append({"temp": temp, "bands": bands})

    end_lines(tp, a)

    meta = {
        "sample": "temp_flow_plate", "version": 0, "printer": PRINTER["name"],
        "plate_polygon": [[round(x, 3), round(y, 3)] for x, y in plate], "layer": h, "width": w,
        "line_pitch": round(pitch, 4), "test_layer_z": round(top, 3), "accel": a.accel, "pa": a.pa,
        "filament": a.filament, "flow_multiplier": a.flow, "blocks": blocks,
    }
    return tp, meta, glass


def preview(tp, meta, glass, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    flows = [b["flow_mm3_s"] for b in meta["blocks"][0]["bands"]]
    shades = [plt.cm.viridis_r(0.08 + 0.84 * j / max(1, len(flows) - 1)) for j in range(len(flows))]
    colors = {"base": "#d5d5d5", "prime": "#9a9a9a", **{f"band{j}": s for j, s in enumerate(shades)}}
    fig, (ax, az) = plt.subplots(1, 2, figsize=(15, 8), gridspec_kw={"width_ratios": [1, 1]})
    for axis in (ax, az):
        for kind, color in colors.items():
            segs = [((s[0], s[1]), (s[2], s[3])) for s in tp.segs if s[4] == kind]
            axis.add_collection(LineCollection(segs, colors=[color], linewidths=0.35 if kind == "base" else 1.2))
        axis.set_aspect("equal")
    ax.add_patch(Rectangle((0, 0), *BED, fill=False, ec="k", lw=1.2))
    ax.add_patch(Rectangle(glass[:2], glass[2] - glass[0], glass[3] - glass[1], fill=False, ec="#2a9d8f", lw=1.5, ls="--"))
    ax.set_xlim(-5, BED[0] + 5)
    ax.set_ylim(-5, BED[1] + 5)
    ax.set_title("Bed 235 x 235 (black), glass (dashed)")
    ax.set_xlabel("X, mm")
    ax.set_ylabel("Y, mm")
    xs = [p[0] for p in meta["plate_polygon"]]
    ys = [p[1] for p in meta["plate_polygon"]]
    az.set_xlim(min(xs) - 14, max(xs) + 14)
    az.set_ylim(min(ys) - 3, max(ys) + 3)
    for i, block in enumerate(meta["blocks"]):
        left = i % COLUMNS == 0
        for band in block["bands"]:
            x = min(xs) - 1 if left else max(xs) + 1
            az.text(x, sum(band["y"]) / 2, f"{band['flow_mm3_s']:g}", ha="right" if left else "left", va="center", fontsize=9)
        az.text(sum(block["bands"][0]["x"]) / 2, (block["bands"][0]["y"][0] + block["bands"][-1]["y"][1]) / 2,
                f"{block['temp']} °C", ha="center", va="center", fontsize=15,
                bbox={"fc": "white", "ec": "none", "alpha": 0.85})
    az.set_title("Plate: flow of each band in mm³/s")
    fig.tight_layout()
    fig.savefig(path, dpi=110)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/temp_flow_plate_v0.gcode"))
    p.add_argument("--filament", default="PETG")
    p.add_argument("--temps", type=int, nargs="+", default=[225, 235, 245, 255], help="printed in this order")
    p.add_argument("--flows", type=float, nargs="+", default=[4, 6, 8, 10, 12, 14, 16, 18], help="mm3/s")
    p.add_argument("--base-temp", type=int, default=255)
    p.add_argument("--base-flow", type=float, default=5.4, help="mm3/s, known to print well")
    p.add_argument("--bed", type=int, default=60)
    p.add_argument("--soak", type=int, default=180, help="seconds for the glass to warm up")
    p.add_argument("--width", type=float, default=0.56)
    p.add_argument("--layer", type=float, default=0.25)
    p.add_argument("--flow", type=float, default=1.0, help="extrusion multiplier")
    p.add_argument("--length", type=float, default=50.0)
    p.add_argument("--lines", type=int, default=12, help="lines per band, an even number")
    p.add_argument("--skip-lines", type=int, default=4, help="first lines of a band that are not scored")
    p.add_argument("--skip-ends", type=float, default=6.0, help="mm at both ends that are not scored")
    p.add_argument("--band-gap", type=float, default=1.0)
    p.add_argument("--block-gap", type=float, default=8.0)
    p.add_argument("--pa", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--pa-restore", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--accel", type=int, default=4000)
    p.add_argument("--accel-restore", type=int, default=PRINTER["max_accel"])
    p.add_argument("--max-speed", type=float, default=200.0)
    p.add_argument("--chamfer", type=float, default=4.0)
    printer_args(p, sheet=(200.0, 200.0))
    p.add_argument("--retract", type=float, default=0.8)
    p.add_argument("--retract-speed", type=float, default=35.0)
    p.add_argument("--zhop", type=float, default=0.4)
    p.add_argument("--travel", type=float, default=150.0)
    a = p.parse_args()
    if a.lines % 2:
        p.error("--lines must be even, so that every band ends on the side where the next one starts")

    tp, meta, glass = build(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(tp.out) + "\n", encoding="ascii")
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="ascii")
    preview(tp, meta, glass, a.out.with_suffix(".png"))
    print(f"{a.out}: {len(tp.out)} lines, {len(meta['blocks'])} temperatures x {len(a.flows)} flows, "
          f"motion about {tp.seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
