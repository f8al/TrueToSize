"""Geometry and G-code writing shared by the test plate generators.

What belongs to one printer (bed size, macros, limits) is in printer.json beside this file, or in the file that
--printer names: a path, or the name of a file in printers/ such as bambu-h2d.
"""
import argparse
import json
import math
from pathlib import Path

HERE = Path(__file__).parent


def printer_path(arg):
    """The printer description that --printer names: a path, or a name from printers/."""
    path = Path(arg)
    if not path.exists() and (HERE / "printers" / f"{arg}.json").exists():
        path = HERE / "printers" / f"{arg}.json"
    if not path.exists():
        names = ", ".join(sorted(p.stem for p in (HERE / "printers").glob("*.json")))
        raise SystemExit(f"no printer description {arg}; give a path or one of: {names}")
    return path


def _chosen_printer():
    """Read --printer before the generator parses its own options, because their defaults depend on the printer."""
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--printer", default=str(HERE / "printer.json"))
    return printer_path(p.parse_known_args()[0].printer)


FILAMENT_AREA = math.pi * (1.75 / 2) ** 2
PRINTER = json.loads(_chosen_printer().read_text(encoding="utf-8"))
FIRMWARE = PRINTER.get("firmware", "klipper")
if FIRMWARE not in ("klipper", "bambu"):
    raise SystemExit(f"printer firmware {FIRMWARE!r} is not supported: use klipper or bambu")
BED = tuple(PRINTER["bed"])
Z_FEED = PRINTER["z_speed"] * 60
CENTER = tuple(PRINTER.get("center", (BED[0] / 2, BED[1] / 2)))


def printer_args(p, sheet):
    """Options every generator has that depend on the printer. sheet is the default usable size of the sheet."""
    p.add_argument("--printer", default=str(HERE / "printer.json"),
                   help="printer description: a path, or a name from generators/printers/")
    p.add_argument("--center", type=float, nargs=2, default=CENTER)
    p.add_argument("--glass", type=float, nargs=2, default=tuple(PRINTER.get("sheet", sheet)),
                   help="usable sheet W H, centred on --center")


def set_pa(pa):
    """The line that sets pressure advance, as the firmware wants it."""
    if FIRMWARE == "bambu":
        return f"M400\nM900 K{pa:.4f}"  # Bambu Studio waits for the moves before it, too
    return f"SET_PRESSURE_ADVANCE ADVANCE={pa}"


def set_accel(accel):
    """The line that sets the acceleration for printing and travel."""
    if FIRMWARE == "bambu":
        return f"M204 S{accel}"
    return f"SET_VELOCITY_LIMIT ACCEL={accel}"


def bead_area(w, h):
    """Cross-section of an extruded bead: a rectangle with round sides, as Slic3r models it."""
    return (w - h) * h + math.pi * h * h / 4


def offset_convex(poly, d):
    """Move every edge of a counter-clockwise convex polygon inward by d."""
    n = len(poly)
    edges = []
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        length = math.hypot(x1 - x0, y1 - y0)
        nx, ny = -(y1 - y0) / length, (x1 - x0) / length
        edges.append(((x0 + nx * d, y0 + ny * d), (x1 - x0, y1 - y0)))
    out = []
    for i in range(n):
        (p, r), (q, s) = edges[i - 1], edges[i]
        t = ((q[0] - p[0]) * s[1] - (q[1] - p[1]) * s[0]) / (r[0] * s[1] - r[1] * s[0])
        out.append((p[0] + t * r[0], p[1] + t * r[1]))
    return out


def span(poly, y):
    """Where the horizontal line at y crosses a convex polygon, as (x_min, x_max)."""
    xs = []
    for i in range(len(poly)):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % len(poly)]
        if y0 <= y < y1 or y1 <= y < y0:
            xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    return (min(xs), max(xs)) if len(xs) >= 2 else None


class Toolpath:
    """Relative-extrusion G-code writer that also keeps every extruded segment for the preview."""

    def __init__(self, a):
        self.a = a
        self.out = []
        self.segs = []
        self.x = self.y = None
        self.z = 0.0
        self.seconds = 0.0

    def g(self, line):
        self.out.append(line)

    def layer(self, z, comment):
        self.g(f";LAYER z={z:.2f} {comment}")
        self.g(f"G1 Z{z:.3f} F{Z_FEED}")
        self.z = z

    def travel(self, x, y):
        a = self.a
        far = self.x is not None and math.hypot(x - self.x, y - self.y) > 2.0
        if far:
            self.g(f"G1 E{-a.retract:.3f} F{a.retract_speed * 60:.0f}")
            self.g(f"G1 Z{self.z + a.zhop:.3f} F{Z_FEED}")
        self.g(f"G0 X{x:.3f} Y{y:.3f} F{a.travel * 60:.0f}")
        if far:
            self.g(f"G1 Z{self.z:.3f} F{Z_FEED}")
            self.g(f"G1 E{a.retract:.3f} F{a.retract_speed * 60:.0f}")
        if self.x is not None:
            self.seconds += math.hypot(x - self.x, y - self.y) / a.travel + (0.3 if far else 0)
        self.x, self.y = x, y

    def line(self, x, y, w, h, v, kind):
        d = math.hypot(x - self.x, y - self.y)
        e = d * bead_area(w, h) / FILAMENT_AREA * self.a.flow
        self.g(f"G1 X{x:.3f} Y{y:.3f} E{e:.5f} F{v * 60:.0f}")
        self.segs.append((self.x, self.y, x, y, kind))
        self.seconds += d / v
        self.x, self.y = x, y


def solid_layer(tp, poly, w, h, v_perimeter, v_infill, along_y):
    """One perimeter, then rectilinear infill that overlaps it by 15 %."""
    loop = offset_convex(poly, w / 2)
    tp.travel(*loop[0])
    for p in loop[1:] + loop[:1]:
        tp.line(*p, w, h, v_perimeter, "base")
    swap = (lambda p: (p[1], p[0])) if along_y else (lambda p: p)
    inner = [swap(p) for p in offset_convex(poly, w / 2 + 0.85 * w)]
    pitch = w - h * (1 - math.pi / 4)
    lo, hi = min(p[1] for p in inner), max(p[1] for p in inner)
    y, first, backwards = lo + pitch / 2, True, False
    while y < hi:
        s = span(inner, y)
        if s:
            a, b = (s[1], s[0]) if backwards else s
            if first:
                tp.travel(*swap((a, y)))
                first = False
            else:
                tp.line(*swap((a, y)), w, h, v_infill, "base")
            tp.line(*swap((b, y)), w, h, v_infill, "base")
            backwards = not backwards
        y += pitch


def glass_rect(a, points):
    """The glass sheet as (x0, y0, x1, y1), after checking that points and the Z probe spot are on it."""
    cx, cy = a.center
    gx0, gy0 = cx - a.glass[0] / 2, cy - a.glass[1] / 2
    gx1, gy1 = gx0 + a.glass[0], gy0 + a.glass[1]
    for x, y in points:
        if not (gx0 + 5 <= x <= gx1 - 5 and gy0 + 5 <= y <= gy1 - 5):
            raise SystemExit(f"plate or prime line at ({x:.1f}, {y:.1f}) is within 5 mm of the glass edge or off it")
    if FIRMWARE == "klipper" and not (gx0 + 10 <= BED[0] / 2 <= gx1 - 10 and gy0 + 10 <= BED[1] / 2 <= gy1 - 10):
        raise SystemExit("the glass must cover the bed centre: G28 probes Z there")
    return gx0, gy0, gx1, gy1


def start_lines(g, a, mesh):
    """Heat the bed, probe the sheet as it lies now and mesh only the area mesh (x0, y0, x1, y1)."""
    probe = PRINTER["probe_nozzle_temp"]
    g("G90")
    g("M83")
    if FIRMWARE == "bambu":
        g("M220 S100 ; speed and flow at 100 %, whatever the screen was set to")
        g("M221 S100")
        g("G29.1 Z0 ; clear the Z trim of the last job")
    g(f"M140 S{a.bed}")
    g(f"M104 S{probe} ; nozzle temperature for probing")
    g(f"M190 S{a.bed}")
    g(f"G4 P{a.soak * 1000}")
    if FIRMWARE == "bambu":
        bambu_mesh(g, probe, mesh)
    else:
        g("BED_MESH_CLEAR")
        g("G28")
        g(f"{PRINTER['mesh_command']} PROFILE={PRINTER['mesh_profile']} MESH_MIN={mesh[0]:.1f},{mesh[1]:.1f} "
          f"MESH_MAX={mesh[2]:.1f},{mesh[3]:.1f} PROBE_COUNT=4,4")
    g(set_accel(a.accel))
    g(set_pa(a.pa))
    g("M106 P1 S0" if FIRMWARE == "bambu" else "M107")
    g(f"G1 Z3 F{Z_FEED}")


def bambu_mesh(g, probe, mesh):
    """Home and mesh with the lines the printer's own start G-code uses, copied into its printer file."""
    g("G29.2 S0 ; no old mesh while homing")
    for line in PRINTER["home_gcode"]:
        g(line)
    g(f"M109 S{probe} ; wait for the probing temperature")
    g("G29.2 S1 ; mesh compensation on")
    area = {"x0": mesh[0], "y0": mesh[1], "w": mesh[2] - mesh[0], "h": mesh[3] - mesh[1]}
    for line in PRINTER["mesh_gcode"]:
        g(line.format(**area))
    g("M400")
    if PRINTER.get("z_trim"):
        g(f"G29.1 Z{PRINTER['z_trim']:g} ; Z trim of the plate, as in the printer's start G-code")
    g("G29.2 S1")
    g("M975 S1 ; vibration suppression on")


def end_lines(tp, a):
    """Put back the printer's own limits and pressure advance, then finish."""
    tp.g(set_pa(a.pa_restore))
    tp.g(set_accel(a.accel_restore))
    tp.g(f"G1 E{-a.retract:.3f} F{a.retract_speed * 60:.0f}")
    tp.g(f"G1 Z{tp.z + 5:.3f} F{Z_FEED}")
    end = PRINTER["end_gcode"]
    for line in [end] if isinstance(end, str) else end:
        tp.g(line)
    tp.g(f"; estimated motion time {tp.seconds / 60:.1f} min, without heating and probing")


def prime(g):
    """Push back what the end macro of the last job pulled out of the melt zone."""
    if PRINTER["prime"]:
        g(f"G1 E{PRINTER['prime']:g} F300 ; the end macro of the last job pulled this much back")
