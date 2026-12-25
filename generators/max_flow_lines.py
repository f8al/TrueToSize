#!/usr/bin/env python3
"""Maximum flow test without a base: single lines straight on the build sheet.

Each flow is one continuous zigzag of separate lines, long enough to use up the plastic that was
already molten and to turn the extruder's drive gear almost twice. The height of a line is fixed by
the nozzle, so its width on the scan gives the plastic that really came out, everywhere along the
filament. The step where the lines get narrower is the limit of the hotend, and a narrowing that
returns with every turn of the drive gear is a fault of the extruder.

A thin frame with one cut corner lets the scan be placed on the plan. Lay the sheet on the scanner
print side down, with the lines along the long side of the scanner.

Writes the G-code, a JSON plan of every line and a preview PNG.
For Klipper and a 0.5 mm nozzle; set printer.json to your printer first.
"""
import argparse
import json
from pathlib import Path

from plate_common import BED, PRINTER, Z_FEED, Toolpath, bead_area, end_lines, glass_rect, prime, printer_args, start_lines


def build(a):
    w, h = a.width, a.layer
    area = bead_area(w, h)
    step = (a.lines - 1) * a.pitch + a.level_gap
    block_h = len(a.flows) * step - a.level_gap
    margin = 5.0
    pw = a.length + 2 * margin
    ph = len(a.temps) * block_h + (len(a.temps) - 1) * a.block_gap + 2 * margin
    cx, cy = a.center
    x0, y0, x1, y1 = cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2
    c = a.chamfer
    # counter-clockwise; the cut front-right corner tells rotation and flip apart on the scan
    frame = [(x0, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1), (x0, y1)]
    purge_ys = [y0 - 5.0 - 4.0 * i for i in range(len(a.temps))]
    sheet = glass_rect(a, ((x0, purge_ys[-1] - 1.4), (x1, y1)))
    fastest = max(a.flows) / area
    if fastest > a.max_speed:
        raise SystemExit(f"{max(a.flows)} mm3/s needs {fastest:.0f} mm/s, over the limit of {a.max_speed:.0f}")
    if max(a.temps) > 260:
        raise SystemExit("over 260 C: the printer's own limit is 270")

    tp = Toolpath(a)
    g = tp.g
    g("; TrueToSize maximum flow lines, draft v0, one layer straight on the sheet")
    g(f"; filament {a.filament}, bed {a.bed} C, nozzle 0.5, line {w} x {h} mm, flow multiplier {a.flow}, fan off")
    g(f"; temperatures {a.temps} C; flows {a.flows} mm3/s, {a.lines} lines of {a.length} mm each; PA {a.pa}")
    g("; probes the sheet as it lies now and takes a 4x4 mesh over the test area; ignores the saved mesh")
    start_lines(g, a, (x0 - 2, purge_ys[-1] - 3, x1 + 2, y1 + 2))

    pull = f"G1 E{-a.retract:.3f} F{a.retract_speed * 60:.0f}"
    push = f"G1 E{a.retract:.3f} F{a.retract_speed * 60:.0f}"
    lines = []
    for i, temp in enumerate(a.temps):
        g(f";BLOCK {temp} C")
        if i:
            g(pull)
            g(f"G1 Z3 F{Z_FEED}")
        g(f"G0 X{x0:.3f} Y{purge_ys[i]:.3f} F{a.travel * 60:.0f}")
        g(f"M109 S{temp}")
        g(push) if i else prime(g)
        tp.x, tp.y = x0, purge_ys[i]
        tp.layer(h, "purge")
        for x, y in ((x1, purge_ys[i]), (x1, purge_ys[i] - 1.4), (x0, purge_ys[i] - 1.4)):
            tp.line(x, y, 1.0, h, 12, "prime")
        if i == 0:
            tp.travel(*frame[0])
            for p in frame[1:] + frame[:1]:
                tp.line(*p, w, h, 30, "frame")
        by = y0 + margin + i * (block_h + a.block_gap)
        xl, xr = x0 + margin, x1 - margin
        for j, flow in enumerate(a.flows):
            v = flow / area
            g(f";LEVEL {temp} C {flow} mm3/s = {v:.1f} mm/s")
            for k in range(a.lines):
                y = by + j * step + k * a.pitch
                start, end = (xl, xr) if k % 2 == 0 else (xr, xl)
                if k == 0:
                    tp.travel(start, y)
                else:
                    tp.line(start, y, w, h, v, f"level{j}")
                tp.line(end, y, w, h, v, f"level{j}")
                lines.append({"temp": temp, "flow_mm3_s": flow, "speed_mm_s": round(v, 2), "line": k,
                              "y": round(y, 3), "x_start": round(start, 3), "x_end": round(end, 3)})

    end_lines(tp, a)

    meta = {"sample": "max_flow_lines", "version": 0, "printer": PRINTER["name"],
            "plate_polygon": [[round(x, 3), round(y, 3)] for x, y in frame], "layer": h, "width": w,
            "line_pitch": a.pitch, "accel": a.accel, "pa": a.pa, "filament": a.filament,
            "flow_multiplier": a.flow, "skip_ends": a.skip_ends, "lines": lines}
    return tp, meta, sheet


def preview(tp, meta, sheet, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    flows = sorted({l["flow_mm3_s"] for l in meta["lines"]})
    colors = {"prime": "#9a9a9a", "frame": "#444444",
              **{f"level{j}": plt.cm.viridis_r(0.08 + 0.84 * j / max(1, len(flows) - 1)) for j in range(len(flows))}}
    fig, ax = plt.subplots(figsize=(10.5, 10))
    for kind, color in colors.items():
        ax.add_collection(LineCollection([((s[0], s[1]), (s[2], s[3])) for s in tp.segs if s[4] == kind], colors=[color], linewidths=1.5))
    ax.add_patch(Rectangle((0, 0), *BED, fill=False, ec="k", lw=1.2))
    ax.add_patch(Rectangle(sheet[:2], sheet[2] - sheet[0], sheet[3] - sheet[1], fill=False, ec="#2a9d8f", lw=1.2, ls="--"))
    right = max(p[0] for p in meta["plate_polygon"])
    for temp in sorted({l["temp"] for l in meta["lines"]}):
        block = [l for l in meta["lines"] if l["temp"] == temp]
        for f in flows:
            ys = [l["y"] for l in block if l["flow_mm3_s"] == f]
            ax.text(right + 1.5, sum(ys) / len(ys), f"{f:g}", va="center", fontsize=9)
        ys = [l["y"] for l in block]
        ax.text(min(p[0] for p in meta["plate_polygon"]) - 2, sum(ys) / len(ys), f"{temp} °C", ha="right", va="center", fontsize=13, rotation=90)
    ax.set_aspect("equal")
    ax.set_xlim(-4, BED[0] + 4)
    ax.set_ylim(-4, BED[1] + 4)
    ax.set_title("Flow of each group in mm³/s; bed (black), usable sheet (dashed)")
    fig.tight_layout()
    fig.savefig(path, dpi=100)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/max_flow_lines_v0.gcode"))
    p.add_argument("--filament", default="PETG")
    p.add_argument("--temps", type=int, nargs="+", default=[245, 255], help="printed in this order")
    p.add_argument("--flows", type=float, nargs="+", default=[6, 8, 10, 12, 14, 16, 18, 20, 22, 24], help="mm3/s")
    p.add_argument("--bed", type=int, default=60)
    p.add_argument("--soak", type=int, default=60, help="seconds for the sheet to warm up")
    p.add_argument("--width", type=float, default=0.6)
    p.add_argument("--layer", type=float, default=0.3)
    p.add_argument("--flow", type=float, default=1.0, help="extrusion multiplier")
    p.add_argument("--length", type=float, default=160.0)
    p.add_argument("--lines", type=int, default=4, help="lines per flow, an even number")
    p.add_argument("--pitch", type=float, default=1.4)
    p.add_argument("--level-gap", type=float, default=1.95, help="under 2 mm, so that the move does not retract")
    p.add_argument("--block-gap", type=float, default=6.0)
    p.add_argument("--skip-ends", type=float, default=10.0, help="mm at both ends that are not scored")
    p.add_argument("--pa", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--pa-restore", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--accel", type=int, default=4000)
    p.add_argument("--accel-restore", type=int, default=PRINTER["max_accel"])
    p.add_argument("--max-speed", type=float, default=200.0)
    p.add_argument("--chamfer", type=float, default=6.0)
    printer_args(p, sheet=(215.0, 215.0))
    p.add_argument("--retract", type=float, default=0.8)
    p.add_argument("--retract-speed", type=float, default=35.0)
    p.add_argument("--zhop", type=float, default=0.4)
    p.add_argument("--travel", type=float, default=150.0)
    a = p.parse_args()
    if a.lines % 2:
        p.error("--lines must be even, so that every flow ends on the side where the next one starts")

    tp, meta, sheet = build(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(tp.out) + "\n", encoding="ascii")
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="ascii")
    preview(tp, meta, sheet, a.out.with_suffix(".png"))
    print(f"{a.out}: {len(meta['lines'])} lines, motion about {tp.seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
