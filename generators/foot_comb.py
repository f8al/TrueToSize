#!/usr/bin/env python3
"""Elephant foot test: a comb printed standing on its teeth and scanned lying on its side.

Each tooth starts with its own first layer: the nozzle a little lower or higher, or the outline drawn
inwards (the slicer's elephant foot compensation). Above the first layer all teeth are alike. A beam
joins them on top, so the whole set is one part and one scan. Lying on its side, the comb shows the
outline of every tooth against a white background, and the foot is measured layer by layer.

The front face goes on the scanner glass. Its lowest layers are set back, so that its own foot does
not lift the part. The seam is on the back face, away from the measured edges. The first gap is
wider than the others: it tells which end is which.

Writes the G-code, a JSON plan of the teeth and a preview PNG.
For Klipper and a 0.5 mm nozzle; set printer.json to your printer first.
"""
import argparse
import json
import math
from pathlib import Path

from plate_common import PRINTER, Toolpath, bead_area, end_lines, glass_rect, prime, printer_args, start_lines

LOOPS = 6


def block(tp, x0, x1, y0, y1, h, v_outer, v_inner, kind):
    """A solid rectangle of LOOPS nested loops, inside first; the line width is fitted to fill it exactly."""
    k = h * (1 - math.pi / 4)
    pitch = (y1 - y0 - k) / (2 * LOOPS)
    w = pitch + k
    for i in reversed(range(LOOPS)):
        d = w / 2 + i * pitch
        xa, xb, ya, yb = x0 + d, x1 - d, y0 + d, y1 - d
        seam = (xa + xb) / 2
        tp.travel(seam, yb)
        for x, y in ((xa, yb), (xa, ya), (xb, ya), (xb, yb), (seam, yb)):
            tp.line(x, y, w, h, v_inner if i else v_outer, kind)
    return w


def build(a):
    h, k = a.layer, a.layer * (1 - math.pi / 4)
    depth = 2 * LOOPS * (a.width - k) + k
    # nozzle shift and inset of the first layer, mm; mixed, so that a tilted bed does not look like a trend
    teeth = [(0.0, 0.0), (-0.08, 0.0), (0.0, 0.2), (0.08, 0.0), (0.0, 0.1), (-0.04, 0.0), (0.0, 0.3), (0.04, 0.0)]
    total = len(teeth) * a.tooth + a.first_gap + (len(teeth) - 2) * a.gap
    cx, cy = a.center
    x0, y0 = cx - total / 2, cy - depth / 2
    x1, y1 = x0 + total, y0 + depth
    purge_y = y0 - 8.0
    sheet = glass_rect(a, ((x0, purge_y - 1.4), (x1, y1)))
    fastest = max(a.outer, a.inner) * bead_area(a.width, h)
    if fastest > a.max_flow:
        raise SystemExit(f"{fastest:.1f} mm3/s is over the limit of {a.max_flow}")
    plan, x = [], x0
    for i, (shift, inset) in enumerate(teeth):
        plan.append({"x": [round(x, 3), round(x + a.tooth, 3)], "nozzle_shift": shift, "inset": inset})
        x += a.tooth + (a.first_gap if i == 0 else a.gap)

    tp = Toolpath(a)
    g = tp.g
    g("; TrueToSize elephant foot comb, draft v0: print standing, scan lying on its front face")
    g(f"; filament {a.filament} {a.temp} C, bed {a.first_bed} then {a.bed_after} C, nozzle 0.5, line {a.width} x {h} mm, PA {a.pa}")
    g("; first layer of each tooth, nozzle shift / inset, mm: " + ", ".join(f"{s:+.2f}/{c:.1f}" for s, c in teeth))
    g("; probes the sheet as it lies now and takes a 4x4 mesh over the test area; ignores the saved mesh")
    start_lines(g, a, (x0 - 2, purge_y - 3, x1 + 2, y1 + 2))
    g(f"G0 X{x0:.3f} Y{purge_y:.3f} F{a.travel * 60:.0f}")
    g(f"M109 S{a.temp}")
    prime(g)
    tp.x, tp.y = x0, purge_y
    tp.layer(h, "purge")
    for px, py in ((x1, purge_y), (x1, purge_y - 1.4), (x0, purge_y - 1.4)):
        tp.line(px, py, 1.0, h, 12, "prime")

    for n in range(1, a.tooth_layers + a.beam_layers + 1):
        z = n * h
        back = a.set_back * max(0, 4 - n) / 3  # the front face starts set back and is full from layer 4
        if n == 2:
            g(f"M140 S{a.bed_after}")
        if n == 4:
            g("M106 S255")
        if n > a.tooth_layers:
            tp.layer(z, "beam")
            slow = n == a.tooth_layers + 1  # crosses the gaps in the air
            block(tp, x0, x1, y0, y1, h, a.bridge if slow else a.outer, a.bridge if slow else a.inner, "beam")
            continue
        tp.layer(z, "teeth")
        for t in plan:
            shift, inset = (t["nozzle_shift"], t["inset"]) if n == 1 else (0.0, 0.0)
            if n == 1:
                # leave the last tooth at a safe height before taking this one's own nozzle height
                tp.z = h + 0.1
                tp.travel((t["x"][0] + t["x"][1]) / 2, y1 - 3)
                tp.layer(z + shift, f"first layer, nozzle {shift:+.2f}, inset {inset}")
            block(tp, t["x"][0] + inset, t["x"][1] - inset, y0 + max(back, inset), y1 - inset, h,
                  a.first if n == 1 else a.outer, a.first if n == 1 else a.inner, "first" if n == 1 else "tooth")
    end_lines(tp, a)

    meta = {"sample": "foot_comb", "version": 0, "printer": PRINTER["name"], "layer": h, "width": a.width,
            "size": [round(total, 3), round(depth, 3), round((a.tooth_layers + a.beam_layers) * h, 3)],
            "tooth_layers": a.tooth_layers, "beam_layers": a.beam_layers, "front_set_back": a.set_back,
            "filament": a.filament, "temp": a.temp, "bed": [a.first_bed, a.bed_after], "pa": a.pa,
            "x0": round(x0, 3), "teeth": plan}
    return tp, meta, sheet


def preview(meta, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    length, _, height = meta["size"]
    beam = meta["tooth_layers"] * meta["layer"]
    fig, ax = plt.subplots(figsize=(15, 3.6))
    for t in meta["teeth"]:
        a, b = (v - meta["x0"] for v in t["x"])
        ax.add_patch(Rectangle((a, 0), b - a, beam, fc="#59647a", ec="none"))
        ax.add_patch(Rectangle((a + t["inset"], 0), b - a - 2 * t["inset"], meta["layer"], fc="#e0682e", ec="none"))
        label = f"inset {t['inset']:g}" if t["inset"] else f"nozzle {t['nozzle_shift']:+.2f}"
        ax.text((a + b) / 2, -0.9, label, ha="center", va="top", fontsize=10)
    ax.add_patch(Rectangle((0, beam), length, height - beam, fc="#8b95aa", ec="none"))
    ax.set_xlim(-2, length + 2)
    ax.set_ylim(-3, height + 1.5)
    ax.set_aspect("equal")
    ax.set_xlabel("X, mm")
    ax.set_ylabel("Z, mm")
    ax.set_title("What the scanner sees: the comb on its side; orange is the first layer, each tooth has its own")
    fig.tight_layout()
    fig.savefig(path, dpi=100)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/foot_comb_v0.gcode"))
    p.add_argument("--filament", default="PETG")
    p.add_argument("--temp", type=int, default=255)
    p.add_argument("--bed", dest="first_bed", type=int, default=60)
    p.add_argument("--bed-after", type=int, default=55, help="from the second layer, as in the slicer profile")
    p.add_argument("--soak", type=int, default=60, help="seconds for the sheet to warm up")
    p.add_argument("--width", type=float, default=0.56)
    p.add_argument("--layer", type=float, default=0.25)
    p.add_argument("--flow", type=float, default=1.0, help="extrusion multiplier")
    p.add_argument("--tooth", type=float, default=12.0)
    p.add_argument("--gap", type=float, default=8.0)
    p.add_argument("--first-gap", type=float, default=12.0)
    p.add_argument("--tooth-layers", type=int, default=20)
    p.add_argument("--beam-layers", type=int, default=8)
    p.add_argument("--set-back", type=float, default=0.45, help="mm, of the front face at the first layer")
    p.add_argument("--first", type=float, default=20.0, help="mm/s")
    p.add_argument("--outer", type=float, default=60.0, help="mm/s")
    p.add_argument("--inner", type=float, default=90.0, help="mm/s")
    p.add_argument("--bridge", type=float, default=25.0, help="mm/s")
    p.add_argument("--max-flow", type=float, default=14.0, help="mm3/s, from the maximum flow test")
    p.add_argument("--pa", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--pa-restore", type=float, default=PRINTER["pressure_advance"])
    p.add_argument("--accel", type=int, default=4000)
    p.add_argument("--accel-restore", type=int, default=PRINTER["max_accel"])
    printer_args(p, sheet=(215.0, 215.0))
    p.add_argument("--retract", type=float, default=0.8)
    p.add_argument("--retract-speed", type=float, default=35.0)
    p.add_argument("--zhop", type=float, default=0.4)
    p.add_argument("--travel", type=float, default=150.0)
    a = p.parse_args()
    a.bed = a.first_bed

    tp, meta, _ = build(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(tp.out) + "\n", encoding="ascii")
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="ascii")
    preview(meta, a.out.with_suffix(".png"))
    print(f"{a.out}: {meta['size']} mm, {len(meta['teeth'])} teeth, motion about {tp.seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
