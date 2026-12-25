#!/usr/bin/env python3
"""Pressure advance test without a base: single lines straight on the build sheet.

Every line runs slow - fast - slow - fast - slow at one pressure advance value. Where the speed
changes, too little pressure advance leaves the line thin after speeding up and thick after slowing
down, and too much does the opposite. So the width error at the changes, measured on the scan,
passes through zero at the right value.

All values are printed three times: rising, falling and rising again, so that an uneven bed or a
slow drift does not look like an effect of pressure advance.

A thin frame with one cut corner lets the scan be placed on the plan. Lay the sheet on the scanner
print side down, with the lines along the long side of the scanner.

Writes the G-code, a JSON plan of every line and a preview PNG.
For Klipper and a 0.5 mm nozzle; set printer.json to your printer first.
"""
import argparse
import json
from pathlib import Path

from plate_common import BED, PRINTER, Toolpath, bead_area, end_lines, glass_rect, prime, printer_args, set_pa, start_lines


def build(a):
    w, h = a.width, a.layer
    pas = [round(a.pa_start + i * a.pa_step, 4) for i in range(a.pa_count)]
    order = [(r, pa) for r in range(a.repeats) for pa in (pas if r % 2 == 0 else pas[::-1])]
    parts = [(a.slow_len, a.slow), (a.fast_len, a.fast), (a.slow_len, a.slow), (a.fast_len, a.fast), (a.slow_len, a.slow)]
    length = sum(d for d, _ in parts)
    margin = 5.0
    pw = length + 2 * margin
    ph = (len(order) - 1) * a.pitch + (a.repeats - 1) * a.block_gap + 2 * margin
    cx, cy = a.center
    x0, y0, x1, y1 = cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2
    c = a.chamfer
    # counter-clockwise; the cut front-right corner tells rotation and flip apart on the scan
    frame = [(x0, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1), (x0, y1)]
    purge_y = y0 - 5.0
    sheet = glass_rect(a, ((x0, purge_y - 1.4), (x1, y1)))
    top_flow = a.fast * bead_area(w, h)
    if top_flow > a.max_flow:
        raise SystemExit(f"{a.fast} mm/s needs {top_flow:.1f} mm3/s, over the limit of {a.max_flow}")

    tp = Toolpath(a)
    g = tp.g
    g("; TrueToSize pressure advance lines, draft v0, one layer straight on the sheet")
    g(f"; filament {a.filament} {a.temp} C, bed {a.bed} C, nozzle 0.5, line {w} x {h} mm, flow multiplier {a.flow}, fan off")
    g(f"; PA {pas[0]} .. {pas[-1]} step {a.pa_step}, {a.repeats} times; slow {a.slow} mm/s x {a.slow_len} mm, "
      f"fast {a.fast} mm/s x {a.fast_len} mm = {top_flow:.1f} mm3/s, accel {a.accel}")
    g("; probes the sheet as it lies now and takes a 4x4 mesh over the test area; ignores the saved mesh")
    start_lines(g, a, (x0 - 2, purge_y - 3, x1 + 2, y1 + 2))
    g(f"G0 X{x0:.3f} Y{purge_y:.3f} F{a.travel * 60:.0f}")
    g(f"M109 S{a.temp}")
    prime(g)
    tp.x, tp.y = x0, purge_y
    tp.layer(h, "purge, frame and lines")
    for x, y in ((x1, purge_y), (x1, purge_y - 1.4), (x0, purge_y - 1.4)):
        tp.line(x, y, 1.0, h, 12, "prime")
    tp.travel(*frame[0])
    for p in frame[1:] + frame[:1]:
        tp.line(*p, w, h, 30, "frame")

    xl, xr = x0 + margin, x1 - margin
    lines = []
    for i, (repeat, pa) in enumerate(order):
        y = y0 + margin + i * a.pitch + repeat * a.block_gap
        way = 1 if i % 2 == 0 else -1
        x = xl if way == 1 else xr
        if i == 0:
            tp.travel(x, y)
        else:
            tp.line(x, y, w, h, a.slow, "slow")
        g(set_pa(pa))
        marks = [round(x, 3)]
        for d, v in parts:
            x += way * d
            tp.line(x, y, w, h, v, "fast" if v == a.fast else "slow")
            marks.append(round(x, 3))
        lines.append({"pa": pa, "repeat": repeat, "y": round(y, 3), "x": marks, "speed": [v for _, v in parts],
                      "x_start": marks[0], "x_end": marks[-1]})
    end_lines(tp, a)

    meta = {"sample": "pa_lines", "version": 0, "printer": PRINTER["name"],
            "plate_polygon": [[round(x, 3), round(y, 3)] for x, y in frame], "layer": h, "width": w,
            "line_pitch": a.pitch, "accel": a.accel, "filament": a.filament, "temp": a.temp,
            "flow_multiplier": a.flow, "lines": lines}
    return tp, meta, sheet


def preview(tp, meta, sheet, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    colors = {"prime": "#9a9a9a", "frame": "#444444", "slow": "#3b78c4", "fast": "#e0682e"}
    fig, ax = plt.subplots(figsize=(10, 9.6))
    for kind, color in colors.items():
        ax.add_collection(LineCollection([((s[0], s[1]), (s[2], s[3])) for s in tp.segs if s[4] == kind], colors=color, linewidths=1.5, label=kind))
    ax.add_patch(Rectangle((0, 0), *BED, fill=False, ec="k", lw=1.2))
    ax.add_patch(Rectangle(sheet[:2], sheet[2] - sheet[0], sheet[3] - sheet[1], fill=False, ec="#2a9d8f", lw=1.2, ls="--"))
    right = max(p[0] for p in meta["plate_polygon"])
    for i, l in enumerate(meta["lines"]):
        if round(l["pa"] / 0.02, 6) % 1 == 0:
            ax.text(right + 1.5, l["y"], f"PA {l['pa']:g}", va="center", fontsize=7)
    ax.set_aspect("equal")
    ax.set_xlim(-4, BED[0] + 4)
    ax.set_ylim(-4, BED[1] + 4)
    ax.set_title("Pressure advance lines: blue slow, orange fast")
    fig.tight_layout()
    fig.savefig(path, dpi=100)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/pa_lines_v0.gcode"))
    p.add_argument("--filament", default="PETG")
    p.add_argument("--temp", type=int, default=255)
    p.add_argument("--bed", type=int, default=60)
    p.add_argument("--soak", type=int, default=60, help="seconds for the sheet to warm up")
    p.add_argument("--width", type=float, default=0.6)
    p.add_argument("--layer", type=float, default=0.3)
    p.add_argument("--flow", type=float, default=1.0, help="extrusion multiplier")
    p.add_argument("--pa-start", type=float, default=0.0)
    p.add_argument("--pa-step", type=float, default=0.005)
    p.add_argument("--pa-count", type=int, default=21)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--slow", type=float, default=20.0)
    p.add_argument("--fast", type=float, default=80.0)
    p.add_argument("--slow-len", type=float, default=25.0)
    p.add_argument("--fast-len", type=float, default=30.0)
    p.add_argument("--max-flow", type=float, default=14.0, help="mm3/s, from the maximum flow test")
    p.add_argument("--pitch", type=float, default=1.6)
    p.add_argument("--block-gap", type=float, default=1.6)
    p.add_argument("--pa", type=float, default=PRINTER["pressure_advance"], help="for the purge and the frame")
    p.add_argument("--pa-restore", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--accel", type=int, default=4000)
    p.add_argument("--accel-restore", type=int, default=PRINTER["max_accel"])
    p.add_argument("--chamfer", type=float, default=6.0)
    printer_args(p, sheet=(215.0, 215.0))
    p.add_argument("--retract", type=float, default=0.8)
    p.add_argument("--retract-speed", type=float, default=35.0)
    p.add_argument("--zhop", type=float, default=0.4)
    p.add_argument("--travel", type=float, default=150.0)
    a = p.parse_args()

    tp, meta, sheet = build(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(tp.out) + "\n", encoding="ascii")
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="ascii")
    preview(tp, meta, sheet, a.out.with_suffix(".png"))
    print(f"{a.out}: {len(meta['lines'])} lines, motion about {tp.seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
