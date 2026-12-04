"""
Minecraft Road Curve Generator
==============================
Builds a .schem road from four points: the two edges of the road at the
start (Start 1, Start 2) and at the end (End 1, End 2) - the same corner
system as the Bridge Generator.

  * The road leaves the start edge, and arrives at the end edge, at right angles.
  * Curves are circular arcs: one or two arcs of steady radius (a "biarc"),
    which covers left/right turns and S-curves.
  * Ramps use a steady grade with short eased sections at each end, so the
    road meets flat ground smoothly. Heights use half-slab steps.
  * Optional guard rails of iron or copper bars along both curved edges.

Needs bridge_generator.py and schem_writer.py in the same folder (shared
slab, colour and preview helpers).

Layout of this file:
  1. Constants / RoadConfig
  2. 2D vector helpers
  3. Centerline: biarc of circular arcs
  4. Height profile (ramp) and road width
  5. Turning the centerline into blocks (road, rails)
  6. generate_road() and summary
  7. Preview drawing
  8. Tkinter GUI and main()
"""

import math
from dataclasses import dataclass

import bridge_generator as bg
from schem_writer import write_schem

# ============================================================== 1. constants
SAMPLE_STEP = 0.25       # blocks between centerline samples
EASE_FRACTION = 0.15     # share of the road length used to ease in/out of the ramp
RAIL_HEIGHT = 3          # bars per rail column: beside the road block + 2 above
MAX_GRADE_NOTE = 0.5     # above 50% the road climbs more than a slab per block

BAR_MATERIALS = bg.CABLE_MATERIALS   # Iron Bars + the four waxed copper bars


@dataclass
class RoadConfig:
    start1: tuple
    start2: tuple
    end1: tuple
    end2: tuple
    guard_rails: bool = False
    rail_block: str = "minecraft:iron_bars"
    flip_end: bool = False      # arrive from the other side of the end edge (U-turns)


# ============================================================== 2. 2D vectors (x, z)
def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def v_scale(a, k):
    return (a[0] * k, a[1] * k)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def length(a):
    return math.hypot(a[0], a[1])


def unit(a):
    n = length(a)
    return (a[0] / n, a[1] / n)


def perp(a):
    """Rotate 90 degrees. With Minecraft's axes (x east, z south) this points
    to the RIGHT of a heading."""
    return (-a[1], a[0])


def rotate(a, angle):
    c, s = math.cos(angle), math.sin(angle)
    return (a[0] * c - a[1] * s, a[0] * s + a[1] * c)


def xz(p):
    return (p[0], p[2])


# ============================================================== 3. centerline
@dataclass
class Segment:
    """A straight line (radius None) or a circular arc (signed radius, + = right turn)."""
    start: tuple
    tangent: tuple
    radius: float
    length: float

    def at(self, s):
        """(point, heading) at distance s along this segment."""
        if self.radius is None:
            return v_add(self.start, v_scale(self.tangent, s)), self.tangent
        angle = s / self.radius
        center = v_add(self.start, v_scale(perp(self.tangent), self.radius))
        point = v_add(center, rotate(v_sub(self.start, center), angle))
        return point, rotate(self.tangent, angle)

    @property
    def turn_degrees(self):
        return 0.0 if self.radius is None else math.degrees(self.length / self.radius)


def segment_between(a, heading, b):
    """The arc that leaves a along `heading` and passes through b (or a line)."""
    chord = v_sub(b, a)
    normal = perp(heading)
    denom = 2 * dot(normal, chord)
    if abs(denom) < 1e-9:                             # b is straight ahead
        return Segment(a, heading, None, length(chord))
    radius = dot(chord, chord) / denom
    center = v_add(a, v_scale(normal, radius))
    va, vb = v_sub(a, center), v_sub(b, center)
    sweep = math.atan2(cross(va, vb), dot(va, vb))
    if sweep * radius < 0:                            # go the forward way round
        sweep += 2 * math.pi * (1 if radius > 0 else -1)
    return Segment(a, heading, radius, sweep * radius)


def end_frames(cfg):
    """Midpoint, heading (unit), width and left/right heights at both ends."""
    s1, s2, e1, e2 = (xz(p) for p in (cfg.start1, cfg.start2, cfg.end1, cfg.end2))
    p0 = v_scale(v_add(s1, s2), 0.5)
    p1 = v_scale(v_add(e1, e2), 0.5)
    travel = v_sub(p1, p0)

    t0 = unit(perp(v_sub(s2, s1)))
    if dot(t0, travel) < 0:
        t0 = v_scale(t0, -1)
    t1 = unit(perp(v_sub(e2, e1)))
    if dot(t1, travel) < 0 or (abs(dot(t1, travel)) < 1e-9 and dot(t1, t0) > 0):
        t1 = v_scale(t1, -1)
    if cfg.flip_end:
        t1 = v_scale(t1, -1)

    def side_heights(a, b, pa, pb, mid, heading):
        """(height on the perp() side, height on the other side)."""
        return (pa[1], pb[1]) if dot(v_sub(a, mid), perp(heading)) >= 0 else (pb[1], pa[1])

    return {
        "p0": p0, "t0": t0, "w0": length(v_sub(s2, s1)),
        "p1": p1, "t1": t1, "w1": length(v_sub(e2, e1)),
        "h0": side_heights(s1, s2, cfg.start1, cfg.start2, p0, t0),
        "h1": side_heights(e1, e2, cfg.end1, cfg.end2, p1, t1),
    }


def biarc(p0, t0, p1, t1):
    """Two circular arcs (equal tangent lengths) joining p0->p1 with the given headings."""
    v = v_sub(p1, p0)
    t = v_add(t0, t1)
    c = dot(t0, t1)
    if 1 - c < 1e-9:                                  # headings parallel, same direction
        vt = dot(v, t1)
        if abs(vt) < 1e-9:
            raise ValueError("The end can't be reached going that direction - try 'Flip end direction'.")
        d = dot(v, v) / (4 * vt)
    else:
        d = (-dot(v, t) + math.sqrt(dot(v, t) ** 2 + 2 * (1 - c) * dot(v, v))) / (2 * (1 - c))
    if d <= 0:
        raise ValueError("Couldn't fit a smooth curve between these points - try 'Flip end direction'.")
    q0 = v_add(p0, v_scale(t0, d))
    q1 = v_sub(p1, v_scale(t1, d))
    joint = v_scale(v_add(q0, q1), 0.5)
    first = segment_between(p0, t0, joint)
    second = segment_between(joint, unit(v_sub(q1, q0)), p1)
    return [s for s in (first, second) if s.length > 1e-6]


def centerline_at(segments, s):
    for seg in segments:
        if s <= seg.length or seg is segments[-1]:
            return seg.at(min(s, seg.length))
        s -= seg.length


# ============================================================== 4. height + width
def ramp_y(s, total, y0, y1):
    """Steady grade with eased ends: slope builds up, holds, then eases off."""
    if total <= 0:
        return y0
    ease = EASE_FRACTION * total
    grade = (y1 - y0) / (total - ease)
    if s < ease:
        return y0 + grade * s * s / (2 * ease)
    if s > total - ease:
        r = total - s
        return y1 - grade * r * r / (2 * ease)
    return y0 + grade * (s - ease / 2)


def max_grade(total, y0, y1):
    return abs(y1 - y0) / (total * (1 - EASE_FRACTION)) if total > 0 else 0.0


@dataclass
class Sample:
    s: float
    point: tuple
    heading: tuple
    y: float           # centerline height
    half_width: float  # includes the edge blocks (points are block positions)
    tilt: float        # (perp-side height - other-side height) / 2 at this point


def sample_road(cfg):
    """Centerline samples every SAMPLE_STEP blocks, with height, width and tilt."""
    f = end_frames(cfg)
    segments = biarc(f["p0"], f["t0"], f["p1"], f["t1"])
    total = sum(seg.length for seg in segments)
    y0 = sum(f["h0"]) / 2
    y1 = sum(f["h1"]) / 2
    tilt0 = (f["h0"][0] - f["h0"][1]) / 2
    tilt1 = (f["h1"][0] - f["h1"][1]) / 2
    n = max(2, math.ceil(total / SAMPLE_STEP))
    samples = []
    for i in range(n + 1):
        s = total * i / n
        u = s / total if total else 0
        point, heading = centerline_at(segments, s)
        samples.append(Sample(
            s=s, point=point, heading=heading,
            y=ramp_y(s, total, y0, y1),
            half_width=bg.lerp(f["w0"], f["w1"], u) / 2 + 0.5,
            tilt=bg.lerp(tilt0, tilt1, u),
        ))
    return segments, samples, {"length": total, "y0": y0, "y1": y1}


# ============================================================== 5. blocks
def nearest_samples(samples, reach_extra=1.5):
    """
    For every block column near the road, the closest centerline sample.
    Returns {(x, z): (index, side offset, along offset)}.
    """
    candidates = {}
    for i, smp in enumerate(samples):
        left = perp(smp.heading)
        reach = smp.half_width + reach_extra
        steps = int(reach * 2) + 1
        for k in range(-steps, steps + 1):
            p = v_add(smp.point, v_scale(left, k * 0.5))
            cell = (bg.to_block(p[0]), bg.to_block(p[1]))
            candidates.setdefault(cell, set()).add(i)

    nearest = {}
    for cell, idxs in candidates.items():
        best = None
        for i in idxs:
            d = v_sub(cell, samples[i].point)
            dist2 = dot(d, d)
            if best is None or dist2 < best[0]:
                best = (dist2, i, d)
        _, i, d = best
        heading = samples[i].heading
        nearest[cell] = (i, dot(d, perp(heading)), dot(d, heading))
    return nearest


def beyond_ends(i, along, last):
    """True if a column sits past the start or end edge of the road."""
    return (i == 0 and along < -0.3) or (i == last and along > 0.3)


def compute_road_cells(samples, nearest):
    """{(x, z): (level, u)} - same format bridge_generator.build_deck uses."""
    road = {}
    last = len(samples) - 1
    for cell, (i, side, along) in nearest.items():
        smp = samples[i]
        if abs(side) >= smp.half_width or beyond_ends(i, along, last):
            continue
        y = smp.y + smp.tilt * (side / smp.half_width)
        road[cell] = (bg.round_half(y), i / last)
    return road


def rail_columns(road, samples, nearest):
    """
    {(x, z): (low y, high y)} for the rail. Starts with every column touching
    the road edge, then fills the corners where two rail columns only meet
    diagonally - bars don't connect diagonally, so the rail would break there.
    """
    last = len(samples) - 1
    side = lambda x, z: ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1))

    rails = {}
    for cell, (i, _, along) in nearest.items():
        if cell in road or beyond_ends(i, along, last):
            continue
        levels = [math.floor(road[n][0]) for n in side(*cell) if n in road]
        if levels:
            rails[cell] = (min(levels), max(levels) + RAIL_HEIGHT - 1)

    for (x, z), (low, high) in list(rails.items()):
        for dx, dz in ((1, 1), (1, -1)):
            other = (x + dx, z + dz)
            if other not in rails:
                continue
            links = [(x + dx, z), (x, z + dz)]
            if any(c in rails for c in links):
                continue                                   # already joined
            outside = [c for c in links if c not in road]
            if outside:
                o_low, o_high = rails[other]
                rails[outside[0]] = (min(low, o_low), max(high, o_high))
    return rails


def build_rails(grid, cfg, road, samples, nearest):
    """Bars RAIL_HEIGHT tall along both road edges; the two ends stay open."""
    for (x, z), (low, high) in rail_columns(road, samples, nearest).items():
        bg.place_column(grid, x, z, low, high, cfg.rail_block, overwrite=False)


# ============================================================== 6. orchestration
def validate_road(cfg):
    errors = []
    pts = [cfg.start1, cfg.start2, cfg.end1, cfg.end2]
    if any(not bg.MIN_Y <= p[1] <= bg.MAX_Y for p in pts):
        errors.append(f"All Y values must be between {bg.MIN_Y} and {bg.MAX_Y}.")
    if xz(cfg.start1) == xz(cfg.start2) or xz(cfg.end1) == xz(cfg.end2):
        errors.append("Start 1 / Start 2 (and End 1 / End 2) must be different columns.")
    elif bg.horizontal_distance(bg.midpoint(cfg.start1, cfg.start2), bg.midpoint(cfg.end1, cfg.end2)) < 3:
        errors.append("The start and end need to be at least 3 blocks apart.")
    return errors


def generate_road(cfg):
    errors = validate_road(cfg)
    if errors:
        raise ValueError("\n".join(errors))
    segments, samples, info = sample_road(cfg)

    tightest = min((abs(seg.radius) for seg in segments if seg.radius is not None), default=None)
    widest = max(smp.half_width for smp in samples)
    if tightest is not None and tightest < widest:
        raise ValueError(f"The curve is too tight for this road width (radius {tightest:.1f} blocks). "
                         "Move the start and end further apart, or narrow the road.")

    nearest = nearest_samples(samples)
    road = compute_road_cells(samples, nearest)
    grid = {}
    bg.build_deck(grid, road)
    if cfg.guard_rails:
        build_rails(grid, cfg, road, samples, nearest)

    info.update(
        blocks=len(grid),
        turns=[seg.turn_degrees for seg in segments],
        radii=[seg.radius for seg in segments],
        grade=max_grade(info["length"], info["y0"], info["y1"]),
        samples=samples,
    )
    return grid, info


def describe_curves(turns, radii):
    """'90° left, radius 37.0' - joins the two arcs when they're really one curve."""
    parts = []
    for turn, radius in zip(turns, radii):
        if parts and parts[-1][1] is not None and radius is not None and \
                abs(parts[-1][1] - radius) < 0.05:
            parts[-1][0] += turn                           # same circle: one turn
        elif parts and parts[-1][1] is None and radius is None:
            continue                                       # straight, then straight
        else:
            parts.append([turn, radius])
    text = []
    for turn, radius in parts:
        if radius is None:
            text.append("straight")
        else:
            side = "right" if radius > 0 else "left"       # x east, z south
            text.append(f"{abs(turn):.0f}° {side}, radius {abs(radius):.1f}")
    return ", then ".join(text)


def summarize_road(info, origin=None, size=None):
    curves = describe_curves(info["turns"], info["radii"])
    lines = [
        f"Length: {info['length']:.1f} blocks   Height change: {info['y1'] - info['y0']:+.1f}",
        f"Curve: {curves}",
        f"Steepest grade: {info['grade'] * 100:.0f}%" +
        ("  (steeper than a slab per block)" if info["grade"] > MAX_GRADE_NOTE else ""),
        f"Blocks placed: {info['blocks']}",
    ]
    if origin and size:
        lines += [f"Size (W x H x L): {size[0]} x {size[1]} x {size[2]}",
                  f"Paste min corner at: {origin[0]}, {origin[1]}, {origin[2]}"]
    return "\n".join(lines)


# ============================================================== 7. preview
def profile_rects(info):
    """Height along the road, unrolled into a straight line (shows the ramp and slabs)."""
    rects = []
    slab = bg.block_color(bg.ROAD_SLAB)
    full = bg.block_color(bg.ROAD_BLOCK)
    total = info["length"]
    for k in range(int(math.floor(total)) + 1):
        level = bg.round_half(ramp_y(k, total, info["y0"], info["y1"]))
        n = math.floor(level)
        if level == n:
            rects.append((k, n, k + 1, n + 1, full))
        else:
            rects.append((k, n + 0.5, k + 1, n + 1, slab))
            rects.append((k, n + 1, k + 1, n + 1.5, slab))
    return rects


def plan_rects(grid):
    """Top view, north up: the highest block in every column."""
    highest = {}
    for (x, y, z), block in grid.items():
        if (x, z) not in highest or y > highest[(x, z)][0]:
            highest[(x, z)] = (y, block)
    return [(x, z, x + 1, z + 1, bg.block_color(b)) for (x, z), (_, b) in highest.items()]


# ============================================================== 8. GUI
def run_gui():
    import os
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    PREVIEW_W, PROFILE_MAX_H, PLAN_MAX_H = 900, 220, 520

    class PreviewWindow(tk.Toplevel):
        def __init__(self, master, grid, info):
            super().__init__(master)
            self.title("Road preview")
            self.resizable(False, False)
            self.grid_blocks, self.info = grid, info
            ttk.Label(self, text=summarize_road(info), justify="left").pack(anchor="w", padx=10, pady=(10, 4))
            for label, rects, max_h, flip in (("Top view (north up)", plan_rects(grid), PLAN_MAX_H, False),
                                              ("Height profile (unrolled)", profile_rects(info), PROFILE_MAX_H, True)):
                ttk.Label(self, text=label).pack(anchor="w", padx=10, pady=(6, 0))
                canvas = tk.Canvas(self, width=PREVIEW_W, height=max_h, bg="white", highlightthickness=1)
                canvas.pack(padx=10)
                to_px, height, _ = bg.fit_transform(rects, PREVIEW_W, max_h, flip_y=flip)
                canvas.configure(height=height)
                bg.draw_rects(canvas, rects, to_px)
            buttons = ttk.Frame(self)
            buttons.pack(fill="x", padx=10, pady=10)
            ttk.Button(buttons, text="Save .schem…", command=self._on_save).pack(side="left")
            ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")

        def _on_save(self):
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".schem",
                                                filetypes=[("Schematic", "*.schem")],
                                                initialfile="road.schem")
            if not path:
                return
            name = os.path.splitext(os.path.basename(path))[0]
            try:
                origin, size = write_schem(self.grid_blocks, os.path.dirname(path), name)
            except Exception as err:
                messagebox.showerror("Road Generator", str(err), parent=self)
                return
            messagebox.showinfo("Road Generator",
                                f"Saved {name}.schem\n\n{summarize_road(self.info, origin, size)}",
                                parent=self)

    class RoadApp(tk.Tk):
        POINT_NAMES = ("Start 1", "Start 2", "End 1", "End 2")

        def __init__(self):
            super().__init__()
            self.title("Minecraft Road Curve Generator")
            self.resizable(False, False)
            self.point_vars = {}

            frame = ttk.LabelFrame(self, text="Road corners (block coordinates)")
            frame.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="ew")
            for col, axis in enumerate("XYZ", start=1):
                ttk.Label(frame, text=axis).grid(row=0, column=col)
            for row, name in enumerate(self.POINT_NAMES, start=1):
                ttk.Label(frame, text=name).grid(row=row, column=0, sticky="w", padx=5)
                self.point_vars[name] = []
                for col in range(3):
                    var = tk.StringVar()
                    ttk.Entry(frame, textvariable=var, width=8).grid(row=row, column=col + 1, padx=2, pady=2)
                    self.point_vars[name].append(var)

            opts = ttk.LabelFrame(self, text="Options")
            opts.grid(row=1, column=0, padx=10, pady=5, sticky="ew")
            self.rails = tk.BooleanVar()
            self.flip = tk.BooleanVar()
            ttk.Checkbutton(opts, text="Guard rails", variable=self.rails,
                            command=self._on_option_change).grid(row=0, column=0, sticky="w")
            ttk.Label(opts, text="Rail material").grid(row=1, column=0, sticky="w", padx=(22, 0))
            self.bars = ttk.Combobox(opts, values=list(BAR_MATERIALS), state="readonly", width=20)
            self.bars.set("Iron Bars")
            self.bars.grid(row=1, column=1, padx=5, pady=2)
            ttk.Checkbutton(opts, text="Flip end direction (if the road arrives backwards)",
                            variable=self.flip).grid(row=2, column=0, columnspan=2, sticky="w")

            ttk.Button(self, text="Generate preview", command=self._on_generate).grid(
                row=2, column=0, padx=10, pady=(5, 10), sticky="ew")
            self._on_option_change()

        def _on_option_change(self):
            self.bars.configure(state="readonly" if self.rails.get() else "disabled")

        def _read_config(self):
            points = []
            for name in self.POINT_NAMES:
                try:
                    points.append(tuple(int(v.get()) for v in self.point_vars[name]))
                except ValueError:
                    raise ValueError(f"{name} needs whole-number X, Y and Z values.")
            return RoadConfig(*points, guard_rails=self.rails.get(),
                              rail_block=BAR_MATERIALS[self.bars.get()], flip_end=self.flip.get())

        def _on_generate(self):
            try:
                grid, info = generate_road(self._read_config())
            except ValueError as err:
                messagebox.showerror("Road Generator", str(err))
                return
            PreviewWindow(self, grid, info)

    RoadApp().mainloop()


def main():
    run_gui()


if __name__ == "__main__":
    main()
