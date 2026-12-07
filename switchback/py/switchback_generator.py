"""
Minecraft Switchback Generator
==============================
Builds a .schem road that climbs (or descends) from a start edge to an end
edge without going steeper than a set grade (default 12%). If a direct road
would be too steep, the road zig-zags back and forth with hairpin turns
until it's long enough.

Inputs: the same corner system as the Road and Bridge generators - the two
edge blocks of the road at the start (Start A, Start B) and at the end
(End A, End B). They set where each end is, which way it faces and its
height. The road itself is built at a set width (default 5).

Layout (seen from above, start at the left, end at the right):

        hairpin         hairpin
       .-----.         .-----.
       |     |         |     |
       |     |         |     |   <- legs run across the
   ----'     |   ...   |     '---- start->end line
             |         |
             '---------'
               hairpin

  * Legs are straight and run at right angles to the start->end line,
    hairpins are half circles, and the road enters and leaves with a
    quarter turn so both ends meet the edges square.
  * The grade is the same everywhere you can drive: on curves the climb
    is slowed so the INSIDE edge of a hairpin is no steeper than the max.
  * Heights use half-slab steps (shared with the bridge/road generators).
  * Optional guard rails of iron or copper bars.

Needs road_generator.py, bridge_generator.py and schem_writer.py in the
same folder (or on the path).

Layout of this file:
  1. Constants / SwitchbackConfig
  2. Path building (turtle of straights and arcs)
  3. Planning: direct road or zig-zag, how many hairpins, leg length
  4. Heights along the path
  5. generate_switchback() and summary
  6. Preview drawing
  7. Tkinter GUI and main()
"""

import math
from dataclasses import dataclass

import bridge_generator as bg
import road_generator as rg
from schem_writer import write_schem

# ============================================================== 1. constants
DEFAULT_WIDTH = 5
DEFAULT_GRADE = 12.0         # percent
MAX_HAIRPINS = 40
ALIGN_TOLERANCE = math.radians(2)   # end headings this close to the main line need no lead-in curve

BAR_MATERIALS = rg.BAR_MATERIALS


@dataclass
class SwitchbackConfig:
    start_a: tuple
    start_b: tuple
    end_a: tuple
    end_b: tuple
    width: int = DEFAULT_WIDTH
    max_grade: float = DEFAULT_GRADE     # percent
    hairpin_radius: float = None         # centerline radius; None = auto (= width)
    hairpins: int = None                 # None = auto
    first_turn: str = "right"            # "right" or "left"
    guard_rails: bool = False
    rail_block: str = "minecraft:iron_bars"


# ============================================================== 2. path building
class Turtle:
    """Walks forward laying down rg.Segment pieces (straights and arcs)."""

    def __init__(self, point, heading):
        self.point, self.heading = point, heading
        self.segments = []

    def _add(self, seg):
        if seg.length > 1e-6:
            self.segments.append(seg)
            self.point, self.heading = seg.at(seg.length)

    def straight(self, length):
        self._add(rg.Segment(self.point, self.heading, None, length))

    def arc(self, signed_radius, angle):
        """Turn `angle` radians; signed_radius > 0 turns right, < 0 turns left."""
        self._add(rg.Segment(self.point, self.heading, signed_radius, abs(signed_radius) * angle))

    def join(self, point, heading):
        """Smooth biarc to `point`, arriving along `heading`."""
        for seg in rg.biarc(self.point, self.heading, point, heading):
            self._add(seg)


def inner_edge(width):
    """Distance from the centerline to the middle of the outermost road block."""
    return (width - 1) / 2


def climb_weight(seg, width):
    """How fast the centerline may climb here, relative to a straight.
    On a curve the inside edge is shorter, so the centerline climbs slower
    to keep that edge at the max grade."""
    if seg.radius is None:
        return 1.0
    r = abs(seg.radius)
    return max(r - inner_edge(width), 0.25) / r


def equivalent_length(segments, width):
    """Path length counted at straight-road climbing speed."""
    return sum(seg.length * climb_weight(seg, width) for seg in segments)


# ============================================================== 3. planning
def min_hairpin_radius(width):
    """Smallest centerline radius: inside edge still curves round (>= 1.5 blocks)
    and neighbouring legs keep at least a 1 block gap."""
    return max(inner_edge(width) + 1.5, (width + 1) / 2)


def angle_between(a, b):
    return abs(math.atan2(rg.cross(a, b), rg.dot(a, b)))


def ends(cfg):
    """Centre, heading and height of both ends, from rg.end_frames."""
    f = rg.end_frames(rg.RoadConfig(cfg.start_a, cfg.start_b, cfg.end_a, cfg.end_b))
    return f["p0"], f["t0"], sum(f["h0"]) / 2, f["p1"], f["t1"], sum(f["h1"]) / 2


def zigzag(p0, t0, p1, t1, radius, legs, half_span, side, width):
    """
    The full path for `legs` legs whose centerlines run from -half_span to
    +half_span across the start->end line. Returns segments, or raises
    ValueError if the layout doesn't fit between the ends.
    """
    axis = rg.v_sub(p1, p0)
    dist = rg.length(axis)
    u = rg.unit(axis)
    lead_in = 0.0 if angle_between(t0, u) < ALIGN_TOLERANCE else max(2 * radius, width)
    lead_out = 0.0 if angle_between(t1, u) < ALIGN_TOLERANCE else max(2 * radius, width)
    core = dist - lead_in - lead_out
    spare = core - 2 * legs * radius
    if spare < -1e-6:
        raise ValueError("doesn't fit")
    sigma = 1 if side == "right" else -1

    t = Turtle(p0, t0)
    if lead_in:
        t.join(rg.v_add(p0, rg.v_scale(u, lead_in)), u)
    t.straight(spare / 2)
    t.arc(sigma * radius, math.pi / 2)                 # quarter turn into the first leg
    t.straight(half_span - radius)
    for k in range(legs - 1):
        t.arc(-sigma * (-1) ** k * radius, math.pi)    # hairpin
        t.straight(2 * half_span if k < legs - 2 else half_span - radius)
    t.arc(-sigma * (-1) ** (legs - 1) * radius, math.pi / 2)   # quarter turn back onto the line
    t.straight(spare / 2)
    if lead_out:
        t.join(p1, t1)
    return t.segments


def plan(cfg):
    """
    Decide the layout. Returns (segments, details) where details describes
    the choice (for the summary).
    """
    p0, t0, y0, p1, t1, y1 = ends(cfg)
    rise = abs(y1 - y0)
    grade = cfg.max_grade / 100
    needed = rise / grade                                  # straight-road length needed
    width = cfg.width
    dist = rg.length(rg.v_sub(p1, p0))

    # 1. A plain road is enough?
    if cfg.hairpins in (None, 0):
        direct = rg.biarc(p0, t0, p1, t1)
        if equivalent_length(direct, width) >= needed - 1e-6:
            return direct, {"y0": y0, "y1": y1, "radius": 0, "hairpins": 0, "half_span": 0}
        if cfg.hairpins == 0:
            raise ValueError(f"A road with no hairpins would be too steep - it needs about "
                             f"{needed:.0f} blocks of road for {rise:.1f} blocks of climb at "
                             f"{cfg.max_grade:g}%. Set Hairpins to Auto.")

    # 2. Zig-zag. With an auto radius, start at the road width and only go
    # tighter if the ends are too close together to fit a sensible layout.
    if cfg.hairpin_radius:
        radii = [cfg.hairpin_radius]
    else:
        smallest = min_hairpin_radius(width)
        radii = [r for r in range(max(width, math.ceil(smallest)), math.ceil(smallest) - 1, -1)] or [smallest]
    fallback, err = None, None
    for radius in radii:
        try:
            segments, info = layout_with_radius(cfg, p0, t0, p1, t1, radius, dist, needed)
        except ValueError as e:
            err = e
            continue
        info.update(y0=y0, y1=y1)
        if info["compact"] or cfg.hairpin_radius:
            return segments, info
        if fallback is None or info["half_span"] < fallback[1]["half_span"]:
            fallback = (segments, info)
    if fallback:
        return fallback
    raise err


def layout_with_radius(cfg, p0, t0, p1, t1, radius, dist, needed):
    width = cfg.width
    base = {"radius": radius}
    if cfg.hairpins:
        choices = [cfg.hairpins + 1]
    else:
        choices = range(2, MAX_HAIRPINS + 2)

    best = None
    for legs in choices:
        try:
            short = zigzag(p0, t0, p1, t1, radius, legs, radius, cfg.first_turn, width)
        except ValueError:
            break                                          # more legs won't fit either
        # Every extra block of half-span adds 2*(legs-1) blocks of straight leg.
        extra = max(0.0, needed - equivalent_length(short, width)) / (2 * (legs - 1))
        half_span = math.ceil(radius + extra)
        segments = zigzag(p0, t0, p1, t1, radius, legs, half_span, cfg.first_turn, width)
        # Auto: as few hairpins as possible while the zig-zag stays about as
        # wide as the distance between the ends.
        compact = 2 * (half_span + radius) <= max(dist, 4 * radius)
        best = (segments, {**base, "hairpins": legs - 1, "half_span": half_span, "compact": compact})
        if cfg.hairpins or compact:
            break

    if best is None:
        hp = cfg.hairpins or 1
        need = 2 * (hp + 1) * radius
        raise ValueError(f"The start and end are only {dist:.0f} blocks apart horizontally. "
                         f"{hp} hairpin{'s' if hp != 1 else ''} with radius {radius:g} need about "
                         f"{need:.0f}. Move the ends further apart, use a smaller hairpin radius or narrower road, "
                         f"or fewer hairpins.")
    return best


# ============================================================== 4. heights
def height_profile(segments, width, y0, y1):
    """Returns y(s) and the climb rate on straights (= the grade everywhere)."""
    equiv = equivalent_length(segments, width)
    rate = (y1 - y0) / equiv if equiv > 0 else 0.0
    starts, acc_s, acc_y = [], 0.0, y0
    for seg in segments:
        starts.append((acc_s, acc_y, seg))
        acc_s += seg.length
        acc_y += seg.length * climb_weight(seg, width) * rate

    def y_at(s):
        for s0, ys, seg in reversed(starts):
            if s >= s0:
                return ys + min(s - s0, seg.length) * climb_weight(seg, width) * rate
        return y0

    return y_at, abs(rate)


def sample_path(segments, width, y_at):
    total = sum(seg.length for seg in segments)
    n = max(2, math.ceil(total / rg.SAMPLE_STEP))
    samples = []
    for i in range(n + 1):
        s = total * i / n
        point, heading = rg.centerline_at(segments, s)
        samples.append(rg.Sample(s=s, point=point, heading=heading, y=y_at(s),
                                 half_width=width / 2, tilt=0.0))
    return samples, total


# ============================================================== 5. orchestration
def validate(cfg):
    errors = []
    pts = [cfg.start_a, cfg.start_b, cfg.end_a, cfg.end_b]
    if any(not bg.MIN_Y <= p[1] <= bg.MAX_Y for p in pts):
        errors.append(f"All Y values must be between {bg.MIN_Y} and {bg.MAX_Y}.")
    if rg.xz(cfg.start_a) == rg.xz(cfg.start_b) or rg.xz(cfg.end_a) == rg.xz(cfg.end_b):
        errors.append("Start A / Start B (and End A / End B) must be different columns.")
    elif bg.horizontal_distance(bg.midpoint(cfg.start_a, cfg.start_b),
                                bg.midpoint(cfg.end_a, cfg.end_b)) < 3:
        errors.append("The start and end need to be at least 3 blocks apart.")
    if not 1 <= cfg.width <= 64:
        errors.append("Width must be between 1 and 64 blocks.")
    if not 1 <= cfg.max_grade <= 100:
        errors.append("Max grade must be between 1% and 100%.")
    if cfg.hairpin_radius is not None and cfg.hairpin_radius < min_hairpin_radius(cfg.width):
        errors.append(f"Hairpin radius must be at least {min_hairpin_radius(cfg.width):g} "
                      f"for a {cfg.width}-wide road.")
    if cfg.hairpins is not None and not 0 <= cfg.hairpins <= MAX_HAIRPINS:
        errors.append(f"Hairpins must be between 0 and {MAX_HAIRPINS}.")
    return errors


def generate_switchback(cfg):
    errors = validate(cfg)
    if errors:
        raise ValueError("\n".join(errors))
    segments, info = plan(cfg)

    if info["hairpins"] == 0:          # plain road: same tight-curve check as the road app
        tightest = min((abs(s.radius) for s in segments if s.radius is not None), default=None)
        if tightest is not None and tightest < cfg.width / 2:
            raise ValueError(f"The curve is too tight for this road width (radius {tightest:.1f}). "
                             "Move the start and end further apart, or narrow the road.")

    y_at, grade = height_profile(segments, cfg.width, info["y0"], info["y1"])
    samples, total = sample_path(segments, cfg.width, y_at)
    nearest = rg.nearest_samples(samples)
    road = rg.compute_road_cells(samples, nearest)
    grid = {}
    bg.build_deck(grid, road)
    if cfg.guard_rails:
        rg.build_rails(grid, cfg, road, samples, nearest)

    info.update(length=total, grade=grade, blocks=len(grid), width=cfg.width,
                max_grade=cfg.max_grade, y_at=y_at)
    return grid, info


def summarize_switchback(info, origin=None, size=None):
    rise = info["y1"] - info["y0"]
    if info["hairpins"]:
        layout = (f"Hairpins: {info['hairpins']}   Leg length: {2 * info['half_span']:.0f}   "
                  f"Hairpin radius: {info['radius']:g}")
    else:
        layout = "No hairpins needed - a direct road stays under the max grade"
    lines = [
        layout,
        f"Length: {info['length']:.1f} blocks   Height change: {rise:+.1f}",
        f"Grade: {info['grade'] * 100:.1f}% (max {info['max_grade']:g}%)",
        f"Blocks placed: {info['blocks']}",
    ]
    if origin and size:
        lines += [f"Size (W x H x L): {size[0]} x {size[1]} x {size[2]}",
                  f"Paste min corner at: {origin[0]}, {origin[1]}, {origin[2]}"]
    return "\n".join(lines)


# ============================================================== 6. preview
plan_rects = rg.plan_rects


def height_color(t):
    """0 = low (blue) ... 0.5 = middle (light) ... 1 = high (red)."""
    lo, mid, hi = (49, 99, 189), (235, 235, 225), (196, 58, 49)
    a, b, k = (lo, mid, t * 2) if t < 0.5 else (mid, hi, (t - 0.5) * 2)
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * k) for i in range(3))


def height_rects(grid):
    """Top view shaded by height (rails in grey)."""
    highest = {}
    for (x, y, z), block in grid.items():
        if block.split("[")[0] in (bg.ROAD_BLOCK, bg.ROAD_SLAB):
            top = y + (0.5 if "type=bottom" in block else 1.0)
            highest[(x, z)] = max(highest.get((x, z), top), top)
    if not highest:
        return []
    lo, hi = min(highest.values()), max(highest.values())
    span = (hi - lo) or 1
    rects = [(x, z, x + 1, z + 1, "#9a9a9a") for (x, _, z) in grid if (x, z) not in highest]
    rects += [(x, z, x + 1, z + 1, height_color((h - lo) / span)) for (x, z), h in highest.items()]
    return rects


def profile_rects(info):
    """Height along the road, unrolled into a straight line."""
    rects = []
    slab, full = bg.block_color(bg.ROAD_SLAB), bg.block_color(bg.ROAD_BLOCK)
    for k in range(int(math.floor(info["length"])) + 1):
        level = bg.round_half(info["y_at"](min(k, info["length"])))
        n = math.floor(level)
        if level == n:
            rects.append((k, n, k + 1, n + 1, full))
        else:
            rects.append((k, n + 0.5, k + 1, n + 1, slab))
            rects.append((k, n + 1, k + 1, n + 1.5, slab))
    return rects


# ============================================================== 7. GUI
def run_gui():
    import os
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    PREVIEW_W, PREVIEW_MAX_H, PROFILE_MAX_H = 900, 520, 200
    TITLE = "Switchback Generator"

    class PreviewWindow(tk.Toplevel):
        def __init__(self, master, grid, info):
            super().__init__(master)
            self.title("Switchback preview")
            self.resizable(False, False)
            self.grid_blocks, self.info = grid, info
            ttk.Label(self, text=summarize_switchback(info), justify="left").pack(anchor="w", padx=10, pady=(10, 4))
            for label, rects, max_h, flip in (
                    ("Heights from above, north up (blue low, red high)", height_rects(grid), PREVIEW_MAX_H, False),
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
                                                initialfile="switchback.schem")
            if not path:
                return
            name = os.path.splitext(os.path.basename(path))[0]
            try:
                origin, size = write_schem(self.grid_blocks, os.path.dirname(path), name)
            except Exception as err:
                messagebox.showerror(TITLE, str(err), parent=self)
                return
            messagebox.showinfo(TITLE, f"Saved {name}.schem\n\n{summarize_switchback(self.info, origin, size)}",
                                parent=self)

    class SwitchbackApp(tk.Tk):
        POINT_NAMES = ("Start A", "Start B", "End A", "End B")

        def __init__(self):
            super().__init__()
            self.title("Minecraft " + TITLE)
            self.resizable(False, False)
            self.point_vars = {}

            frame = ttk.LabelFrame(self, text="Road edges (block coordinates)")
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

            opts = ttk.LabelFrame(self, text="Options (blank = auto)")
            opts.grid(row=1, column=0, padx=10, pady=5, sticky="ew")
            self.fields = {}
            for row, (key, label, default) in enumerate((
                    ("width", "Road width", str(DEFAULT_WIDTH)),
                    ("grade", "Max grade (%)", f"{DEFAULT_GRADE:g}"),
                    ("radius", "Hairpin radius", ""),
                    ("hairpins", "Hairpins", ""))):
                ttk.Label(opts, text=label).grid(row=row, column=0, sticky="w")
                var = tk.StringVar(value=default)
                ttk.Entry(opts, textvariable=var, width=8).grid(row=row, column=1, padx=5, pady=2, sticky="w")
                self.fields[key] = var
            ttk.Label(opts, text="First turn").grid(row=4, column=0, sticky="w")
            self.turn = ttk.Combobox(opts, values=["right", "left"], state="readonly", width=8)
            self.turn.set("right")
            self.turn.grid(row=4, column=1, padx=5, pady=2, sticky="w")
            self.rails = tk.BooleanVar()
            ttk.Checkbutton(opts, text="Guard rails", variable=self.rails,
                            command=self._on_option_change).grid(row=5, column=0, sticky="w")
            self.bars = ttk.Combobox(opts, values=list(BAR_MATERIALS), state="readonly", width=20)
            self.bars.set("Iron Bars")
            self.bars.grid(row=5, column=1, padx=5, pady=2)

            ttk.Button(self, text="Generate preview", command=self._on_generate).grid(
                row=2, column=0, padx=10, pady=(5, 10), sticky="ew")
            self._on_option_change()

        def _on_option_change(self):
            self.bars.configure(state="readonly" if self.rails.get() else "disabled")

        def _number(self, key, label, cast, required=False):
            text = self.fields[key].get().strip()
            if not text:
                if required:
                    raise ValueError(f"{label} is required.")
                return None
            try:
                return cast(text)
            except ValueError:
                raise ValueError(f"{label} must be a number.")

        def _read_config(self):
            points = []
            for name in self.POINT_NAMES:
                try:
                    points.append(tuple(int(v.get()) for v in self.point_vars[name]))
                except ValueError:
                    raise ValueError(f"{name} needs whole-number X, Y and Z values.")
            return SwitchbackConfig(
                *points,
                width=self._number("width", "Road width", int, True),
                max_grade=self._number("grade", "Max grade", float, True),
                hairpin_radius=self._number("radius", "Hairpin radius", float),
                hairpins=self._number("hairpins", "Hairpins", int),
                first_turn=self.turn.get(),
                guard_rails=self.rails.get(),
                rail_block=BAR_MATERIALS[self.bars.get()],
            )

        def _on_generate(self):
            try:
                grid, info = generate_switchback(self._read_config())
            except ValueError as err:
                messagebox.showerror(TITLE, str(err))
                return
            PreviewWindow(self, grid, info)

    SwitchbackApp().mainloop()


def main():
    run_gui()


if __name__ == "__main__":
    main()
