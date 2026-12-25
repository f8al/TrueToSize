#!/usr/bin/env python3
"""Flow, ringing and retraction on one sheet, for one heating and two scans.

Run it after the maximum flow and the pressure advance are known; the three tests here do not
depend on each other.

Ringing: nested corners at three speeds. Half of them are drawn one way and half the other. After the
corner the axis that has just stopped goes on shaking and bends the line sideways: the legs along X
show the shaking of the Y axis, the legs along Y that of the X axis. The wave gets longer with the
speed if it is a resonance, and stays 2 mm if it comes from the belt's teeth. The stop takes
speed / acceleration seconds and excites nothing when that is a whole number of periods, so one
speed is not enough.

Flow: small tiles; the first layer is printed at flow 1, the layers above at the tile's own flow.

Retraction: rows of dashes; every row pulls the filament back by its own length between the dashes.

Dashes and corners start and end on lines printed before them, so that their ends do not peel off.

Scan twice, print side down, turning the sheet by 90 degrees: each set of legs has to lie along the
carriage once. Writes the G-code, a JSON plan and a preview PNG.
For Klipper and a 0.5 mm nozzle; set printer.json to your printer first.
"""
import argparse
import json
import math
from pathlib import Path

from plate_common import PRINTER, Toolpath, bead_area, end_lines, glass_rect, offset_convex, prime, printer_args, span, start_lines

RING_W, RING_H = 0.5, 0.2  # thin lines, so that the fastest stays under the flow limit
W, H = 0.56, 0.25          # lines of the tiles and dashes, as in the slicer profile
FRAME_W, FRAME_H = 0.6, 0.3
BITE = 0.15                # how far the end of a line runs into the anchor line it stands on
# mixed order, so that a tilted bed does not look like an effect of flow
FLOWS = [1.0, 0.925, 1.075, 1.05, 0.9, 1.025, 0.95, 1.1, 0.975]


def tile_layer(tp, x, y, size, v_edge, v_fill, rising, kind):
    """One perimeter and solid lines at 45 degrees."""
    square = [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]
    loop = offset_convex(square, W / 2)
    tp.travel(*loop[0])
    for p in loop[1:] + loop[:1]:
        tp.line(*p, W, H, v_edge, kind)
    c = math.sqrt(0.5)
    s = c if rising else -c
    turn = lambda p: (p[0] * c + p[1] * s, -p[0] * s + p[1] * c)
    back = lambda p: (p[0] * c - p[1] * s, p[0] * s + p[1] * c)
    inner = [turn(p) for p in offset_convex(square, W / 2 + 0.85 * W)]
    pitch = W - H * (1 - math.pi / 4)
    v, first, backwards = min(p[1] for p in inner) + pitch / 2, True, False
    while v < max(p[1] for p in inner):
        s_ = span(inner, v)
        if s_ and s_[1] - s_[0] > 0.3:
            a, b = (s_[1], s_[0]) if backwards else s_
            if first:
                tp.travel(*back((a, v)))
                first = False
            else:
                tp.line(*back((a, v)), W, H, v_fill, kind)
            tp.line(*back((b, v)), W, H, v_fill, kind)
            backwards = not backwards
        v += pitch


def build(a):
    ring = a.leg + (a.corners - 1) * a.ring_pitch
    ring_row = len(a.ring_speeds) * ring + (len(a.ring_speeds) - 1) * a.ring_gap
    tiles = 3 * a.tile + 2 * a.tile_gap
    dashes = a.dashes * a.dash + (a.dashes - 1) * a.jump
    pulls = [round(i * a.pull_step, 3) for i in range(a.pull_count)]
    rows = pulls + pulls[::-1]
    dash_h = (len(rows) - 1) * a.row_pitch
    margin, between = 5.0, 8.0
    inside = max(ring_row, tiles + between + dashes)
    low_h = max(tiles, dash_h)
    pw, ph = inside + 2 * margin, low_h + between + ring + 2 * margin
    cx, cy = a.center
    x0, y0, x1, y1 = cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2
    c = a.chamfer
    # counter-clockwise; the cut front-right corner tells rotation and flip apart on the scan
    frame = [(x0, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1), (x0, y1)]
    purge_y = y0 - 5.0
    sheet = glass_rect(a, ((x0, purge_y - 1.4), (x1, y1)))
    top = max(max(a.ring_speeds) * bead_area(RING_W, RING_H), a.fill * bead_area(W, H) * max(FLOWS))
    if top > a.max_flow:
        raise SystemExit(f"{top:.1f} mm3/s is over the limit of {a.max_flow}")

    tp = Toolpath(a)
    g = tp.g
    usual_pull = a.retract
    g("; TrueToSize combined sheet, draft v0: ringing, retraction, flow")
    g(f"; filament {a.filament} {a.temp} C, bed {a.bed} C, nozzle 0.5, PA {a.pa}, accel {a.accel}")
    g(f"; ringing at {a.ring_speeds} mm/s; retraction {pulls[0]}..{pulls[-1]} mm twice; flow {sorted(FLOWS)}")
    g("; probes the sheet as it lies now and takes a 4x4 mesh over the test area; ignores the saved mesh")
    start_lines(g, a, (x0 - 2, purge_y - 3, x1 + 2, y1 + 2))
    g(f"G0 X{x0:.3f} Y{purge_y:.3f} F{a.travel * 60:.0f}")
    g(f"M109 S{a.temp}")
    prime(g)
    tp.x, tp.y = x0, purge_y
    tp.layer(FRAME_H, "purge and frame")
    for x, y in ((x1, purge_y), (x1, purge_y - 1.4), (x0, purge_y - 1.4)):
        tp.line(x, y, 1.0, FRAME_H, 12, "prime")
    tp.travel(*frame[0])
    for p in frame[1:] + frame[:1]:
        tp.line(*p, FRAME_W, FRAME_H, 30, "frame")

    ringing = []
    ry = y0 + margin + low_h + between
    for n, v in enumerate(a.ring_speeds):
        rx = x0 + margin + n * (ring + a.ring_gap)
        tp.layer(RING_H, "anchors of the corners") if n == 0 else None
        # one anchor under the lower ends, one beside the right ends
        far = (a.corners - 1) * a.ring_pitch + 1.0
        for start, end in (((rx - 1, ry), (rx + far, ry)), ((rx + ring, ry + ring - far), (rx + ring, ry + ring + 1))):
            tp.travel(*start)
            tp.line(*end, RING_W, RING_H, a.anchor_speed, "anchor")
        g(f";RINGING {v} mm/s")
        for k in range(a.corners):
            # nested: the corner of k = 0 is the innermost, legs run right and down from the corner
            d = (a.corners - 1 - k) * a.ring_pitch
            corner = (rx + d, ry + ring - d)
            right, down = (rx + ring - RING_W + BITE, corner[1]), (corner[0], ry + RING_W - BITE)
            start, end = (down, right) if k % 2 == 0 else (right, down)
            tp.travel(*start)
            tp.line(*corner, RING_W, RING_H, v, "ring")
            tp.line(*end, RING_W, RING_H, v, "ring")
            ringing.append({"speed": v, "shakes": "y" if k % 2 == 0 else "x", "corner": [round(q, 3) for q in corner],
                            "start": [round(q, 3) for q in start], "end": [round(q, 3) for q in end]})

    tp.layer(H, "anchors of the dashes")
    retraction = []
    dx = x0 + margin + tiles + between
    low, high = y0 + margin - 1.5, y0 + margin + dash_h + 1.5
    for j in range(2 * a.dashes):
        x = dx + (j // 2) * (a.dash + a.jump) + (j % 2) * a.dash
        tp.travel(x, low if j % 2 == 0 else high)
        tp.line(x, high if j % 2 == 0 else low, W, H, a.anchor_speed, "anchor")
    inset = W - BITE  # from the middle of an anchor to the end of a dash
    for i, pull in enumerate(rows):
        y = y0 + margin + i * a.row_pitch
        a.retract = usual_pull
        tp.travel(dx + inset, y)
        a.retract = pull
        g(f";RETRACTION {pull}")
        for j in range(a.dashes):
            x = dx + j * (a.dash + a.jump)
            if j:
                tp.travel(x + inset, y)
            tp.line(x + a.dash - inset, y, W, H, a.dash_speed, "dash")
        retraction.append({"pull": pull, "y": round(y, 3), "x": [round(dx + j * (a.dash + a.jump), 3) for j in range(a.dashes)]})
    a.retract = usual_pull

    flow_tiles = [{"flow": f, "x": round(x0 + margin + (i % 3) * (a.tile + a.tile_gap), 3),
                   "y": round(y0 + margin + (i // 3) * (a.tile + a.tile_gap), 3)} for i, f in enumerate(FLOWS)]
    for n in range(1, a.tile_layers + 1):
        tp.layer(n * H, f"tiles, layer {n}")
        if n == 4:
            g("M106 S255")
        for t in flow_tiles:
            a.flow = 1.0 if n == 1 else t["flow"]
            last = n == a.tile_layers
            edge, fill = (20, 30) if n == 1 else (a.top, a.top) if last else (60, a.fill)
            tile_layer(tp, t["x"], t["y"], a.tile, edge, fill, (a.tile_layers - n) % 2 == 0, "base" if n == 1 else "tile")
    a.flow = 1.0
    end_lines(tp, a)

    meta = {"sample": "combo_sheet", "version": 0, "printer": PRINTER["name"], "filament": a.filament, "temp": a.temp,
            "plate_polygon": [[round(x, 3), round(y, 3)] for x, y in frame], "pa": a.pa, "accel": a.accel,
            "ringing": {"width": RING_W, "layer": RING_H, "lines": ringing},
            "retraction": {"width": W, "layer": H, "dash": a.dash, "jump": a.jump, "anchor_inset": inset, "speed": a.retract_speed, "rows": retraction},
            "flow": {"width": W, "layer": H, "layers": a.tile_layers, "size": a.tile, "tiles": flow_tiles}}
    return tp, meta, sheet


def preview(tp, meta, sheet, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    colors = {"prime": "#9a9a9a", "frame": "#444444", "anchor": "#8a5fb0", "ring": "#e0682e", "dash": "#2a8f6d", "base": "#d5d9e2", "tile": "#3b78c4"}
    fig, ax = plt.subplots(figsize=(12.5, 10.5))
    for kind, color in colors.items():
        ax.add_collection(LineCollection([((s[0], s[1]), (s[2], s[3])) for s in tp.segs if s[4] == kind], colors=color,
                                         linewidths=0.25 if kind in ("base", "tile") else 1.2))
    size = meta["flow"]["size"]
    for t in meta["flow"]["tiles"]:
        ax.text(t["x"] + size / 2, t["y"] + size / 2, f"{t['flow']:g}", ha="center", va="center", fontsize=11, bbox={"fc": "white", "ec": "none", "alpha": 0.85})
    for r in meta["retraction"]["rows"]:
        ax.text(r["x"][-1] + meta["retraction"]["dash"] + 1, r["y"], f"{r['pull']:g}", va="center", fontsize=7)
    for v in sorted({l["speed"] for l in meta["ringing"]["lines"]}):
        l = [q for q in meta["ringing"]["lines"] if q["speed"] == v][0]
        ax.text(l["corner"][0] + 18, l["corner"][1] - 20, f"{v:g} mm/s", ha="center", fontsize=12)
    xs, ys = zip(*meta["plate_polygon"])
    ax.add_patch(Rectangle(sheet[:2], sheet[2] - sheet[0], sheet[3] - sheet[1], fill=False, ec="#2a9d8f", lw=1.2, ls="--"))
    ax.set_aspect("equal")
    ax.set_xlim(min(xs) - 8, max(xs) + 8)
    ax.set_ylim(min(ys) - 12, max(ys) + 6)
    ax.set_title("Orange: ringing. Blue: flow tiles. Green: retraction, mm. Violet: anchors")
    fig.tight_layout()
    fig.savefig(path, dpi=95)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", type=Path, default=Path("out/combo_sheet_v0.gcode"))
    p.add_argument("--filament", default="PETG")
    p.add_argument("--temp", type=int, default=255)
    p.add_argument("--bed", type=int, default=60)
    p.add_argument("--soak", type=int, default=60, help="seconds for the sheet to warm up")
    p.add_argument("--ring-speeds", type=float, nargs="+", default=[60, 100, 140], help="mm/s")
    p.add_argument("--leg", type=float, default=40.0)
    p.add_argument("--corners", type=int, default=8, help="per speed, an even number")
    p.add_argument("--ring-pitch", type=float, default=2.0)
    p.add_argument("--ring-gap", type=float, default=5.0)
    p.add_argument("--pull-step", type=float, default=0.2)
    p.add_argument("--pull-count", type=int, default=9)
    p.add_argument("--dashes", type=int, default=6)
    p.add_argument("--dash", type=float, default=8.0)
    p.add_argument("--jump", type=float, default=8.0)
    p.add_argument("--dash-speed", type=float, default=60.0)
    p.add_argument("--anchor-speed", type=float, default=20.0)
    p.add_argument("--row-pitch", type=float, default=3.0)
    p.add_argument("--tile", type=float, default=18.0)
    p.add_argument("--tile-gap", type=float, default=3.0)
    p.add_argument("--tile-layers", type=int, default=4)
    p.add_argument("--fill", type=float, default=80.0, help="mm/s, between the first and the top layer")
    p.add_argument("--top", type=float, default=50.0, help="mm/s, as in the slicer profile")
    p.add_argument("--max-flow", type=float, default=14.0, help="mm3/s, from the maximum flow test")
    p.add_argument("--pa", type=float, default=PRINTER["pressure_advance"])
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
    a.flow = 1.0

    tp, meta, sheet = build(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(tp.out) + "\n", encoding="ascii")
    a.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="ascii")
    preview(tp, meta, sheet, a.out.with_suffix(".png"))
    xs, ys = zip(*meta["plate_polygon"])
    print(f"{a.out}: frame {max(xs) - min(xs):.0f} x {max(ys) - min(ys):.0f} mm, motion about {tp.seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
