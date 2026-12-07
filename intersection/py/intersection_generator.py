"""
Minecraft Road Intersection Generator
=====================================
Builds a .schem junction from 3 or more road ends. Each road end is given as
two points: the two edges of the road where it meets the junction (Edge A,
Edge B) - the same corner system as the Road Curve and Bridge Generators, so
6 points make a 3-way junction, 8 points a 4-way, and so on.

  * Plain junction: every road runs in to a shared center, and the corners
    between neighbouring roads are rounded off with circular fillets.
  * Roundabout: a flat ring around a grass center island. Each road flares
    out around a splitter island (an entry lane and an exit lane), and the
    entry/exit corners are rounded the same way.
  * The middle of the junction is flat, at the average height of all the
    road ends. Each road ramps to it with the Road Curve Generator's steady
    grade and eased ends (half-slab steps).

Needs bridge_generator.py, schem_writer.py and road_generator.py in the same
folder (or on the path): it shares their slab, ramp, arc and preview helpers.

Layout of this file:
  1. Constants / IntersectionConfig
  2. Road ends: midpoint, heading, width, heights
  3. The junction center and road arms
  4. Sizes: roundabout radius, corner radius, flat zone
  5. Raster helpers (distance transform, rounding corners)
  6. Turning the layout into blocks
  7. generate_intersection() and summary
  8. Preview drawing
  9. Tkinter GUI and main()
"""

import math
from dataclasses import dataclass, field

import bridge_generator as bg
import road_generator as rg
from schem_writer import write_schem

# ============================================================== 1. constants
SAMPLE_STEP = 0.25        # blocks between arm centerline samples
MIN_ROADS, MAX_ROADS = 3, 8
MAX_ARM_TURN = 80         # degrees an arm may bend between its end and the center
MIN_RAMP = 2              # blocks of road (at least) between the end and the flat zone
MIN_ISLAND_RADIUS = 3     # smallest grass center island

ISLAND_TOP = "minecraft:grass_block"
ISLAND_FILL = "minecraft:dirt"
CURB_BLOCK = "minecraft:smooth_stone"

EXTRA_COLORS = {
    "grass_block": "#6a9a3a",
    "dirt": "#86603f",
    "smooth_stone": "#b4b4b4",
}


@dataclass
class IntersectionConfig:
    roads: list                       # [(edge_a, edge_b), ...], points are (x, y, z)
    roundabout: bool = False
    radius: float = None              # roundabout outer radius (None = auto)
    corner_radius: float = None       # corner fillet radius (None = auto)


# ============================================================== 2. road ends
@dataclass
class RoadEnd:
    index: int
    mid: tuple          # (x, z) midpoint of the two edges
    width: float        # distance between the two edge blocks
    y: float            # average height of the two edges
    tilt: float         # height difference across the road (perp side - other) / 2
    heading: tuple = None   # unit vector into the junction


def read_ends(cfg):
    ends = []
    for i, (a, b) in enumerate(cfg.roads):
        pa, pb = rg.xz(a), rg.xz(b)
        ends.append(RoadEnd(i, rg.v_scale(rg.v_add(pa, pb), 0.5), rg.length(rg.v_sub(pb, pa)),
                            (a[1] + b[1]) / 2, 0.0))
    # Each road heads in at right angles to its edge, towards the other roads.
    centroid = rg.v_scale((sum(e.mid[0] for e in ends), sum(e.mid[1] for e in ends)), 1 / len(ends))
    for e, (a, b) in zip(ends, cfg.roads):
        h = rg.unit(rg.perp(rg.v_sub(rg.xz(b), rg.xz(a))))
        if rg.dot(h, rg.v_sub(centroid, e.mid)) < 0:
            h = rg.v_scale(h, -1)
        e.heading = h
        # Same convention as road_generator.end_frames: tilt is measured towards perp(heading).
        on_perp_side = rg.dot(rg.v_sub(rg.xz(a), e.mid), rg.perp(h)) >= 0
        ya, yb = a[1], b[1]
        e.tilt = (ya - yb) / 2 if on_perp_side else (yb - ya) / 2
    return ends


# ============================================================== 3. center + arms
def find_center(ends):
    """
    The point closest to every road's line of travel (least squares), so
    roads that all aim at one spot meet exactly there. Falls back to the
    middle of the road ends if the roads are nearly parallel. Snapped to a
    block center so circles come out symmetric.
    """
    sxx = sxz = szz = bx = bz = 0.0
    for e in ends:
        hx, hz = e.heading
        # (I - h h^T): projects onto the direction across the road
        m00, m01, m11 = 1 - hx * hx, -hx * hz, 1 - hz * hz
        sxx, sxz, szz = sxx + m00, sxz + m01, szz + m11
        bx += m00 * e.mid[0] + m01 * e.mid[1]
        bz += m01 * e.mid[0] + m11 * e.mid[1]
    det = sxx * szz - sxz * sxz
    centroid = rg.v_scale((sum(e.mid[0] for e in ends), sum(e.mid[1] for e in ends)), 1 / len(ends))
    center = centroid
    if det > 1e-6:
        center = ((szz * bx - sxz * bz) / det, (sxx * bz - sxz * bx) / det)
        if any(rg.dot(rg.v_sub(center, e.mid), e.heading) <= 1 for e in ends):
            center = centroid
    return (float(bg.to_block(center[0])), float(bg.to_block(center[1])))


@dataclass
class Arm:
    """One road, from its end edge in to the junction center."""
    end: RoadEnd
    segment: rg.Segment
    out_angle: float = 0.0           # direction from the center out along this road (radians)
    flat_s: float = 0.0              # distance along the arm where the flat zone starts
    island_len: float = 0.0          # roundabout splitter island length
    island_base: float = 0.0         # roundabout splitter island width at the ring
    samples: list = field(default_factory=list)

    @property
    def number(self):
        return self.end.index + 1


def build_arms(ends, center):
    arms = []
    for e in ends:
        seg = rg.segment_between(e.mid, e.heading, center)
        if abs(seg.turn_degrees) > MAX_ARM_TURN:
            raise ValueError(f"Road {e.index + 1} doesn't point toward the junction - check its two edge points "
                             "(they should run across the road, where it meets the junction).")
        _, arrive = seg.at(seg.length)
        out = rg.v_scale(arrive, -1)
        arms.append(Arm(e, seg, math.atan2(out[1], out[0])))
    return arms


def neighbour_gaps(arms):
    """[(arm, next arm going round, angle between them)] in order around the center."""
    order = sorted(arms, key=lambda a: a.out_angle)
    gaps = []
    for i, a in enumerate(order):
        b = order[(i + 1) % len(order)]
        gap = (b.out_angle - a.out_angle) % (2 * math.pi)
        gaps.append((a, b, gap))
    return gaps


# ============================================================== 4. sizes
def half_width(arm):
    """Half the road width, counting the edge blocks (points are block positions)."""
    return arm.end.width / 2 + 0.5


def auto_corner_radius(arms, roundabout):
    avg = sum(a.end.width for a in arms) / len(arms)
    return max(3.0, round(avg * (0.6 if roundabout else 1.0)))


def ring_width(arms):
    return float(max(4, math.ceil(max(a.end.width for a in arms) * 0.75)))


def splitter_sizes(arm):
    """(length, base width) of a roundabout splitter island."""
    w = arm.end.width
    return max(6.0, round(w * 1.5)), (3.0 if w < 8 else 5.0)


def auto_roundabout_radius(arms, corner):
    """Big enough for the center island, and for every road's flare + rounded
    corners to fit side by side around the outer edge."""
    need = ring_width(arms) + MIN_ISLAND_RADIUS
    for a, b, gap in neighbour_gaps(arms):
        space = sum(half_width(x) + x.island_base / 2 + corner for x in (a, b)) + 2
        need = max(need, space / gap)
    return math.ceil(need) + 0.5


def plain_flat_radius(arms, corner):
    """Distance from the center that covers the corner fillets of a plain junction."""
    reach = max(half_width(a) for a in arms)
    for a, b, gap in neighbour_gaps(arms):
        if gap >= math.pi:
            continue                                   # no inside corner on this side
        hw = (half_width(a) + half_width(b)) / 2
        reach = max(reach, hw / math.sin(gap / 2) + corner / math.tan(gap / 2))
    return reach + 1


def check_gaps(arms):
    for a, b, gap in neighbour_gaps(arms):
        if math.degrees(gap) < 20:
            raise ValueError(f"Roads {a.number} and {b.number} come in too close together "
                             f"({math.degrees(gap):.0f}° apart) - spread them out.")


# ============================================================== 5. raster helpers
INF = 1e10


def _edt_1d(f):
    """Squared distance transform of one row (Felzenszwalb & Huttenlocher)."""
    n = len(f)
    d = [0.0] * n
    v = [0] * n
    z = [0.0] * (n + 1)
    k = 0
    z[0], z[1] = -math.inf, math.inf
    for q in range(1, n):
        s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k])
        while s <= z[k]:
            k -= 1
            s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k])
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = math.inf
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        d[q] = (q - v[k]) ** 2 + f[v[k]]
    return d


def squared_distance(cells, x0, z0, nx, nz):
    """{(x, z): squared distance to the nearest cell in `cells`} over the box."""
    cols = []
    for i in range(nx):
        f = [0.0 if (x0 + i, z0 + j) in cells else INF for j in range(nz)]
        cols.append(_edt_1d(f))
    out = {}
    for j in range(nz):
        row = _edt_1d([cols[i][j] for i in range(nx)])
        for i in range(nx):
            out[(x0 + i, z0 + j)] = row[i]
    return out


def round_corners(cells, radius):
    """
    Morphological closing: grow the shape by `radius`, then shrink it back.
    Inside corners come out as circular arcs of that radius; outside corners
    and straight edges don't move.
    """
    if radius <= 0 or not cells:
        return set(cells)
    pad = int(radius) + 3
    xs = [c[0] for c in cells]
    zs = [c[1] for c in cells]
    x0, z0 = min(xs) - pad, min(zs) - pad
    nx, nz = max(xs) - x0 + pad + 1, max(zs) - z0 + pad + 1
    r2 = radius * radius
    grown_d = squared_distance(cells, x0, z0, nx, nz)
    outside = {c for c, d in grown_d.items() if d > r2}
    back_d = squared_distance(outside, x0, z0, nx, nz)
    return {c for c, d in back_d.items() if d > r2}


def dist_to(cell, center):
    return math.hypot(cell[0] - center[0], cell[1] - center[1])


# ============================================================== 6. blocks
@dataclass
class ArmSample:
    """Same fields road_generator.nearest_samples() reads."""
    s: float
    point: tuple
    heading: tuple
    half_width: float      # includes any roundabout flare
    y: float
    tilt: float
    flare: float           # roundabout splitter island half width here (0 = none)


def sample_arm(arm, center, flat_radius, yc, ring_outer=None):
    total = arm.segment.length
    n = max(2, math.ceil(total / SAMPLE_STEP))
    raw = []
    for i in range(n + 1):
        s = total * i / n
        point, heading = arm.segment.at(s)
        raw.append((s, point, heading, dist_to(point, center)))

    flat_s = next((s for s, _, _, d in raw if d <= flat_radius), total)
    if flat_s < MIN_RAMP:
        short = flat_radius + MIN_RAMP - dist_to(arm.end.mid, center)
        raise ValueError(f"Road {arm.number}'s end is too close to the junction - move it about "
                         f"{max(1, math.ceil(short))} blocks further out (or make the "
                         f"{'roundabout' if ring_outer else 'corners'} smaller).")
    arm.flat_s = flat_s

    hw = half_width(arm)
    samples = []
    for s, point, heading, d in raw:
        if s < flat_s:
            y = rg.ramp_y(s, flat_s, arm.end.y, yc)
            tilt = arm.end.tilt * (1 - s / flat_s)
        else:
            y, tilt = yc, 0.0
        flare = 0.0
        if ring_outer is not None:
            t = d - ring_outer                          # distance outside the ring
            if t <= 0:
                flare = arm.island_base / 2
            elif t < arm.island_len:
                # teardrop: full width near the ring, narrowing to a point
                flare = arm.island_base / 2 * math.sqrt(1 - t / arm.island_len)
        samples.append(ArmSample(s, point, heading, hw + flare, y, tilt, flare))
    arm.samples = samples
    return samples


def arm_cells(arm):
    """{(x, z): (sample index, side offset)} for every column on this arm's road."""
    out = {}
    last = len(arm.samples) - 1
    for cell, (i, side, along) in rg.nearest_samples(arm.samples).items():
        smp = arm.samples[i]
        if abs(side) >= smp.half_width or rg.beyond_ends(i, along, last):
            continue
        out[cell] = (i, side)
    return out


def layout(cfg):
    """Work out every column's role. Returns (road levels, island cells, info)."""
    ends = read_ends(cfg)
    center = find_center(ends)
    arms = build_arms(ends, center)
    check_gaps(arms)
    yc = float(round(sum(e.y for e in ends) / len(ends)))

    corner = cfg.corner_radius if cfg.corner_radius is not None else auto_corner_radius(arms, cfg.roundabout)
    info = {"center": center, "yc": yc, "corner": corner, "arms": arms, "roundabout": cfg.roundabout}

    if cfg.roundabout:
        for a in arms:
            a.island_len, a.island_base = splitter_sizes(a)
        ring = ring_width(arms)
        outer = cfg.radius if cfg.radius is not None else auto_roundabout_radius(arms, corner)
        inner = outer - ring
        if inner < MIN_ISLAND_RADIUS - 0.5:
            raise ValueError(f"The roundabout radius must be at least {ring + MIN_ISLAND_RADIUS:.0f} "
                             f"for these roads (ring lane {ring:.0f} wide + center island).")
        flat_radius = outer + max(corner, max(a.island_len for a in arms)) + 1
        info.update(outer=outer, inner=inner, ring=ring)
    else:
        outer = None
        flat_radius = plain_flat_radius(arms, corner)
    info["flat_radius"] = flat_radius

    per_arm = []
    for a in arms:
        sample_arm(a, center, flat_radius, yc, outer)
        per_arm.append(arm_cells(a))

    # Everything that's paved before the corners are rounded.
    shape = set()
    for cells in per_arm:
        shape.update(cells)
    xs = [c[0] for c in shape]
    zs = [c[1] for c in shape]
    core_r = outer if cfg.roundabout else max(half_width(a) for a in arms)
    cx, cz = int(center[0]), int(center[1])
    reach = int(core_r) + 2
    for x in range(cx - reach, cx + reach + 1):
        for z in range(cz - reach, cz + reach + 1):
            if dist_to((x, z), center) <= core_r:
                shape.add((x, z))

    # Round the corners - only near the junction, so roads that run
    # alongside each other further out aren't joined up.
    rounded = round_corners(shape, corner)
    paved = shape | {c for c in rounded if dist_to(c, center) <= flat_radius}

    islands = set()
    if cfg.roundabout:
        islands |= {c for c in paved if dist_to(c, center) <= info["inner"]}
        for a, cells in zip(arms, per_arm):
            for cell, (i, side) in cells.items():
                smp = a.samples[i]
                if smp.flare > 0 and dist_to(cell, center) > outer and abs(side) < smp.flare:
                    islands.add(cell)
    paved -= islands

    # Heights: flat in the middle, otherwise from the arm the column sits on
    # (the one it's most central on, where two overlap).
    road = {}
    for cell in paved:
        level = yc
        if dist_to(cell, center) > flat_radius:
            best = None
            for a, cells in zip(arms, per_arm):
                if cell in cells:
                    i, side = cells[cell]
                    smp = a.samples[i]
                    score = abs(side) / smp.half_width
                    if best is None or score < best[0]:
                        best = (score, smp.y + smp.tilt * (side / smp.half_width))
            if best is not None:
                level = best[1]
        road[cell] = (bg.round_half(level), 0.0)
    return road, islands, info


def build_islands(grid, road, islands, yc):
    """Grass on dirt, raised one block, with a smooth stone curb wherever it meets the road."""
    y = int(yc)
    for (x, z) in islands:
        touches_road = any(n in road for n in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1),
                                               (x + 1, z + 1), (x + 1, z - 1), (x - 1, z + 1), (x - 1, z - 1)))
        if touches_road:
            bg.set_block(grid, (x, y, z), bg.ROAD_BLOCK)
            bg.set_block(grid, (x, y + 1, z), CURB_BLOCK)
        else:
            bg.set_block(grid, (x, y, z), ISLAND_FILL)
            bg.set_block(grid, (x, y + 1, z), ISLAND_TOP)


# ============================================================== 7. orchestration
def validate(cfg):
    errors = []
    n = len(cfg.roads)
    if not MIN_ROADS <= n <= MAX_ROADS:
        errors.append(f"Enter between {MIN_ROADS} and {MAX_ROADS} roads ({n} given).")
    for i, (a, b) in enumerate(cfg.roads, start=1):
        if any(not bg.MIN_Y <= p[1] <= bg.MAX_Y for p in (a, b)):
            errors.append(f"Road {i}: Y values must be between {bg.MIN_Y} and {bg.MAX_Y}.")
        if rg.xz(a) == rg.xz(b):
            errors.append(f"Road {i}: Edge A and Edge B must be different columns.")
    if cfg.radius is not None and cfg.radius <= 0:
        errors.append("The roundabout radius must be a positive number.")
    if cfg.corner_radius is not None and cfg.corner_radius < 0:
        errors.append("The corner radius can't be negative.")
    return errors


def generate_intersection(cfg):
    errors = validate(cfg)
    if errors:
        raise ValueError("\n".join(errors))
    road, islands, info = layout(cfg)
    grid = {}
    bg.build_deck(grid, road)
    build_islands(grid, road, islands, info["yc"])
    info["blocks"] = len(grid)
    return grid, info


def summarize_intersection(info, origin=None, size=None):
    cx, cz = info["center"]
    kind = "Roundabout" if info["roundabout"] else f"{len(info['arms'])}-way junction"
    lines = [f"{kind} centered at {cx:.0f}, {info['yc']:.0f}, {cz:.0f} (flat center)"]
    if info["roundabout"]:
        lines.append(f"Outer radius: {info['outer']:.1f}   Ring lane: {info['ring']:.0f} wide   "
                     f"Center island radius: {info['inner']:.1f}")
    lines.append(f"Corner radius: {info['corner']:.1f}")
    for a in sorted(info["arms"], key=lambda a: a.number):
        rise = info["yc"] - a.end.y
        grade = rg.max_grade(a.flat_s, a.end.y, info["yc"])
        note = "  (steeper than a slab per block)" if grade > rg.MAX_GRADE_NOTE else ""
        ramp = f", ramp {a.flat_s:.0f} blocks, {grade * 100:.0f}%{note}" if abs(rise) > 0.01 else ", level"
        lines.append(f"Road {a.number}: {a.end.width + 1:.0f} wide, rises {rise:+.1f} into the junction{ramp}")
    lines.append(f"Blocks placed: {info['blocks']}")
    if origin and size:
        lines += [f"Size (W x H x L): {size[0]} x {size[1]} x {size[2]}",
                  f"Paste min corner at: {origin[0]}, {origin[1]}, {origin[2]}"]
    return "\n".join(lines)


# ============================================================== 8. preview
def block_color(block):
    base = block.split("[")[0].split(":")[1]
    return EXTRA_COLORS.get(base) or bg.block_color(block)


def highest_blocks(grid):
    highest = {}
    for (x, y, z), block in grid.items():
        if (x, z) not in highest or y > highest[(x, z)][0]:
            highest[(x, z)] = (y, block)
    return highest


def plan_rects(grid):
    """Top view, north up."""
    return [(x, z, x + 1, z + 1, block_color(b)) for (x, z), (_, b) in highest_blocks(grid).items()]


def height_color(t):
    """0 = low (blue) ... 0.5 = middle (light) ... 1 = high (red)."""
    lo, mid, hi = (49, 99, 189), (235, 235, 225), (196, 58, 49)
    a, b, k = (lo, mid, t * 2) if t < 0.5 else (mid, hi, (t - 0.5) * 2)
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * k) for i in range(3))


def height_rects(grid, info):
    """Top view shaded by road height (islands in grey) - shows the ramps."""
    highest = highest_blocks(grid)
    road = {c: y + (0.5 if "type=bottom" in b else 1.0) for c, (y, b) in highest.items()
            if b.split("[")[0] in (bg.ROAD_BLOCK, bg.ROAD_SLAB)}
    span = max((abs(h - (info["yc"] + 1)) for h in road.values()), default=0) or 1
    rects = []
    for (x, z), (_, b) in highest.items():
        color = height_color(0.5 + (road[(x, z)] - info["yc"] - 1) / span / 2) if (x, z) in road else "#9a9a9a"
        rects.append((x, z, x + 1, z + 1, color))
    return rects


# ============================================================== 9. GUI
def run_gui():
    import os
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    PREVIEW_W, PREVIEW_MAX_H = 640, 560
    TITLE = "Intersection Generator"

    class PreviewWindow(tk.Toplevel):
        def __init__(self, master, grid, info):
            super().__init__(master)
            self.title("Intersection preview")
            self.resizable(False, False)
            self.grid_blocks, self.info = grid, info
            ttk.Label(self, text=summarize_intersection(info), justify="left").pack(anchor="w", padx=10, pady=(10, 4))
            views = ttk.Frame(self)
            views.pack(padx=10)
            for col, (label, rects) in enumerate((("Top view (north up)", plan_rects(grid)),
                                                  ("Heights (blue low, red high)", height_rects(grid, info)))):
                ttk.Label(views, text=label).grid(row=0, column=col, sticky="w")
                canvas = tk.Canvas(views, width=PREVIEW_W // 2 + 120, height=PREVIEW_MAX_H,
                                   bg="white", highlightthickness=1)
                canvas.grid(row=1, column=col, padx=(0, 8))
                to_px, height, _ = bg.fit_transform(rects, PREVIEW_W // 2 + 120, PREVIEW_MAX_H, flip_y=False)
                canvas.configure(height=height)
                bg.draw_rects(canvas, rects, to_px)
            buttons = ttk.Frame(self)
            buttons.pack(fill="x", padx=10, pady=10)
            ttk.Button(buttons, text="Save .schem…", command=self._on_save).pack(side="left")
            ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")

        def _on_save(self):
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".schem",
                                                filetypes=[("Schematic", "*.schem")],
                                                initialfile="intersection.schem")
            if not path:
                return
            name = os.path.splitext(os.path.basename(path))[0]
            try:
                origin, size = write_schem(self.grid_blocks, os.path.dirname(path), name)
            except Exception as err:
                messagebox.showerror(TITLE, str(err), parent=self)
                return
            messagebox.showinfo(TITLE, f"Saved {name}.schem\n\n{summarize_intersection(self.info, origin, size)}",
                                parent=self)

    class IntersectionApp(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("Minecraft Road Intersection Generator")
            self.resizable(False, False)
            self.rows = []          # [(edge A vars, edge B vars)]

            top = ttk.Frame(self)
            top.grid(row=0, column=0, padx=10, pady=(10, 0), sticky="ew")
            ttk.Label(top, text="Number of roads").pack(side="left")
            self.count = tk.IntVar(value=3)
            ttk.Spinbox(top, from_=MIN_ROADS, to=MAX_ROADS, textvariable=self.count, width=4,
                        state="readonly", command=self._rebuild_rows).pack(side="left", padx=6)

            self.points = ttk.LabelFrame(self, text="Road edges where each road meets the junction (block coordinates)")
            self.points.grid(row=1, column=0, padx=10, pady=5, sticky="ew")

            opts = ttk.LabelFrame(self, text="Options")
            opts.grid(row=2, column=0, padx=10, pady=5, sticky="ew")
            self.roundabout = tk.BooleanVar()
            ttk.Checkbutton(opts, text="Roundabout", variable=self.roundabout,
                            command=self._on_option_change).grid(row=0, column=0, sticky="w")
            ttk.Label(opts, text="Roundabout radius (blank = auto)").grid(row=1, column=0, sticky="w", padx=(22, 0))
            self.radius = tk.StringVar()
            self.radius_entry = ttk.Entry(opts, textvariable=self.radius, width=8)
            self.radius_entry.grid(row=1, column=1, padx=5, pady=2)
            ttk.Label(opts, text="Corner radius (blank = auto)").grid(row=2, column=0, sticky="w")
            self.corner = tk.StringVar()
            ttk.Entry(opts, textvariable=self.corner, width=8).grid(row=2, column=1, padx=5, pady=2)

            ttk.Button(self, text="Generate preview", command=self._on_generate).grid(
                row=3, column=0, padx=10, pady=(5, 10), sticky="ew")
            self._rebuild_rows()
            self._on_option_change()

        def _rebuild_rows(self):
            old = [[[v.get() for v in pt] for pt in row] for row in self.rows]
            for child in self.points.winfo_children():
                child.destroy()
            self.rows = []
            for col, axis in enumerate("XYZ", start=2):
                ttk.Label(self.points, text=axis).grid(row=0, column=col)
            r = 1
            for n in range(self.count.get()):
                row = []
                for k, edge in enumerate(("Edge A", "Edge B")):
                    ttk.Label(self.points, text=f"Road {n + 1}" if k == 0 else "").grid(row=r, column=0, sticky="w", padx=5)
                    ttk.Label(self.points, text=edge).grid(row=r, column=1, sticky="w", padx=5)
                    vars_ = []
                    for c in range(3):
                        var = tk.StringVar(value=old[n][k][c] if n < len(old) else "")
                        ttk.Entry(self.points, textvariable=var, width=8).grid(row=r, column=c + 2, padx=2, pady=1)
                        vars_.append(var)
                    row.append(vars_)
                    r += 1
                self.rows.append(row)

        def _on_option_change(self):
            self.radius_entry.configure(state="normal" if self.roundabout.get() else "disabled")

        @staticmethod
        def _optional_number(text, what):
            text = text.strip()
            if not text:
                return None
            try:
                return float(text)
            except ValueError:
                raise ValueError(f"{what} must be a number (or blank for auto).")

        def _read_config(self):
            roads = []
            for n, row in enumerate(self.rows, start=1):
                pair = []
                for edge, vars_ in zip(("Edge A", "Edge B"), row):
                    try:
                        pair.append(tuple(int(v.get()) for v in vars_))
                    except ValueError:
                        raise ValueError(f"Road {n} {edge} needs whole-number X, Y and Z values.")
                roads.append(tuple(pair))
            return IntersectionConfig(
                roads, roundabout=self.roundabout.get(),
                radius=self._optional_number(self.radius.get(), "Roundabout radius") if self.roundabout.get() else None,
                corner_radius=self._optional_number(self.corner.get(), "Corner radius"))

        def _on_generate(self):
            try:
                grid, info = generate_intersection(self._read_config())
            except ValueError as err:
                messagebox.showerror(TITLE, str(err))
                return
            PreviewWindow(self, grid, info)

    IntersectionApp().mainloop()


def main():
    run_gui()


if __name__ == "__main__":
    main()
