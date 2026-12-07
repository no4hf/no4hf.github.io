"""
Minecraft Bridge Generator
==========================
Builds a .schem bridge from four corner points (two at the start, two at the end).

Optional parts:
  * Sea-level arch  - brick main arch + two half arches, feet on the floor (Y=62 by default) at 1/5 and 4/5
  * Not over sea    - lets the user replace the Y=62 sea-level floor with their own ground height
  * Suspension      - concrete towers at 1/5 and 4/5, cables, hangers, crossbeams
  * Guard rails     - concrete rails with a slab X pattern, one block outside the road

Layout of this file:
  1. Constants and block lists
  2. BridgeConfig / Geometry data classes
  3. Math helpers
  4. Block placement helpers
  5. Road sampling helpers
  6. Structure builders (deck, arch, rails, towers, cables, hangers)
  7. generate_bridge() - the only function that looks at which options are on
  8. Preview drawing (plain tkinter Canvas, slabs drawn as half blocks)
  9. Tkinter GUI (BridgeApp) and main()
"""

import math
from dataclasses import dataclass

from schem_writer import write_schem

# ============================================================== 1. constants
SEA_LEVEL = 62               # default floor (sea level): arches and towers stop here
RISE_RATIO = 0.02            # road arch height = 2% of span
SAG_RATIO = 0.10             # cable sag = 10% of the span it hangs across
TOWER_U = (0.2, 0.8)         # tower / arch-foot positions for a 2-tower bridge
EXTRA_TOWER_LENGTH = 400     # bridges longer than this get extra towers...
BLOCKS_PER_TOWER = 400 / 3   # ...one tower per 133.3 blocks of length
END_SPAN_RATIO = 1 / 3       # end span = 1/3 of a tower-to-tower span (1/5 : 3/5 with 2 towers)
TOWER_EXTRA_HEIGHT = 3       # tower blocks above the cable attachment point
HANGER_SPACING = 3           # hanger, air, air
SPANDREL_SPACING = 6         # brick column every N blocks between arch and road (1 = solid)
SAMPLES_PER_BLOCK = 4        # sampling density when turning curves into blocks
MIN_Y, MAX_Y = -64, 319

ROAD_BLOCK = "minecraft:cobbled_deepslate"
ROAD_SLAB = "minecraft:cobbled_deepslate_slab"
ARCH_BLOCK = "minecraft:bricks"

CABLE_MATERIALS = {
    "Iron Bars": "minecraft:iron_bars",
    "Copper Bars": "minecraft:waxed_copper_bars",
    "Exposed Copper Bars": "minecraft:waxed_exposed_copper_bars",
    "Weathered Copper Bars": "minecraft:waxed_weathered_copper_bars",
    "Oxidized Copper Bars": "minecraft:waxed_oxidized_copper_bars",
}

CONCRETE_COLORS = [
    "white", "light_gray", "gray", "black", "brown", "red", "orange", "yellow",
    "lime", "green", "cyan", "light_blue", "blue", "purple", "magenta", "pink",
]


# ============================================================== 2. data classes
@dataclass
class BridgeConfig:
    start1: tuple
    start2: tuple
    end1: tuple
    end2: tuple
    sea_arch: bool = False
    suspension: bool = False
    guard_rails: bool = False
    tower_size: int = 1                  # 1 -> 1x1, 2 -> 2x2
    concrete_color: str = "white"
    cable_block: str = "minecraft:iron_bars"
    floor_y: int = SEA_LEVEL             # Y the arch feet and towers come down to
    over_sea: bool = True                # False = custom floor (only changes the preview colour)
    extra_towers: bool = True            # long bridges get more than 2 towers

    @property
    def tower_block(self):
        return f"minecraft:{self.concrete_color}_concrete"

    def tower_slab(self, half):
        return f"minecraft:{self.concrete_color}_concrete_slab[type={half}]"


@dataclass
class Geometry:
    length: float        # horizontal span along the centerline
    width: float         # widest road width
    rise: float          # road arch height
    sample_len: float    # longest edge, used for sampling density
    offsets: tuple       # integer outward step for side 0 and side 1, e.g. ((0, -1), (0, 1))


# ============================================================== 3. math helpers
def lerp(a, b, t):
    return a + (b - a) * t


def lerp3(p, q, t):
    return tuple(lerp(a, b, t) for a, b in zip(p, q))


def midpoint(p, q):
    return lerp3(p, q, 0.5)


def horizontal_distance(p, q):
    return math.hypot(q[0] - p[0], q[2] - p[2])


def to_block(value):
    """Round half up (Python's round() uses banker's rounding). The tiny rounding
    first stops floating-point noise from rounding two mirrored spots differently."""
    return math.floor(round(value, 6) + 0.5)


def round_half(value):
    """Round to the nearest 0.5 - road heights may use slabs. The tiny rounding
    first stops floating-point noise from rounding two mirrored spots differently."""
    return math.floor(round(value * 2, 6) + 0.5) / 2


def sign(value):
    return (value > 0) - (value < 0)


def road_rise(u, rise):
    """Parabolic road arch: 0 at both ends, `rise` at the middle."""
    return 4 * rise * u * (1 - u)


def sagging_curve(u, u0, y0, u1, y1, sag):
    """Straight chord from (u0, y0) to (u1, y1) pulled down by `sag` at its middle."""
    t = (u - u0) / (u1 - u0)
    return lerp(y0, y1, t) - 4 * sag * t * (1 - t)


def outward_offset(edge_mid, center):
    """One-block step pointing away from the road, snapped to the dominant axis."""
    dx, dz = edge_mid[0] - center[0], edge_mid[2] - center[2]
    if abs(dx) >= abs(dz):
        return (sign(dx), 0)
    return (0, sign(dz))


def compute_geometry(cfg):
    s_mid = midpoint(cfg.start1, cfg.start2)
    e_mid = midpoint(cfg.end1, cfg.end2)
    center = midpoint(s_mid, e_mid)
    length = horizontal_distance(s_mid, e_mid)
    return Geometry(
        length=length,
        width=max(horizontal_distance(cfg.start1, cfg.start2),
                  horizontal_distance(cfg.end1, cfg.end2)),
        rise=RISE_RATIO * length,
        sample_len=max(length,
                       horizontal_distance(cfg.start1, cfg.end1),
                       horizontal_distance(cfg.start2, cfg.end2)),
        offsets=(outward_offset(midpoint(cfg.start1, cfg.end1), center),
                 outward_offset(midpoint(cfg.start2, cfg.end2), center)),
    )


# ============================================================== 4. block placement
def set_block(grid, pos, block, overwrite=True):
    if overwrite or pos not in grid:
        grid[pos] = block


def place_column(grid, x, z, y_bottom, y_top, block, overwrite=True):
    for y in range(min(y_bottom, y_top), max(y_bottom, y_top) + 1):
        set_block(grid, (x, y, z), block, overwrite)


def place_line(grid, p0, p1, block, overwrite=True):
    steps = max(1, math.ceil(max(abs(b - a) for a, b in zip(p0, p1)) * 2))
    for i in range(steps + 1):
        x, y, z = lerp3(p0, p1, i / steps)
        set_block(grid, (to_block(x), to_block(y), to_block(z)), block, overwrite)


# ============================================================== 5. road sampling
def deck_point(cfg, geo, u, v):
    """Point on the road surface. u: along the bridge (0..1), v: across (0..1)."""
    a = lerp3(cfg.start1, cfg.end1, u)
    b = lerp3(cfg.start2, cfg.end2, u)
    x, y, z = lerp3(a, b, v)
    return x, y + road_rise(u, geo.rise), z


def edge_level(cfg, geo, u, side):
    return round_half(deck_point(cfg, geo, u, side)[1])


def outer_cell(cfg, geo, u, side):
    """The column one block outside the road edge (rails, towers, cables)."""
    x, _, z = deck_point(cfg, geo, u, side)
    ox, oz = geo.offsets[side]
    return to_block(x) + ox, to_block(z) + oz


def sample_us(count):
    """`count` evenly spaced positions along the bridge, each in the middle of its
    step - so no sample sits exactly on a block boundary, and samples from the two
    halves of the bridge mirror each other exactly."""
    return [(i + 0.5) / count for i in range(count)]


def steps_from_middle(count):
    """For a row of `count` columns: how many columns each one is from the middle
    (an even row has two middle columns, both 0). Used to keep patterns symmetrical."""
    middle = (count - 1) / 2
    return [int(abs(k - middle) - middle % 1) for k in range(count)]


def outer_cells(cfg, geo, side):
    """Ordered [(cell, u)] along one side of the road, one entry per column
    (u = the average position of the samples that fall in that column)."""
    n = max(2, math.ceil(geo.sample_len * SAMPLES_PER_BLOCK))
    cells = []
    for u in sample_us(n):
        cell = outer_cell(cfg, geo, u, side)
        if cells and cells[-1][0] == cell:
            cells[-1][1].append(u)
        else:
            cells.append((cell, [u]))
    return [(cell, sum(us) / len(us)) for cell, us in cells]


def compute_road_columns(cfg, geo):
    """
    {(x, z): (level, u)} - level is a road height rounded to 0.5.

    Sampling the road surface decides WHICH columns are road. Each column's
    height then comes from its row along the bridge (its X on a bridge that runs
    along X, its Z otherwise), so every row across the road has one height - even
    on a diagonal bridge, where a column on the slanted edge would otherwise pick
    up a stray half-step. A slope across the road (different Y at the two edges)
    is still followed.
    """
    n_u = max(2, math.ceil(geo.sample_len * SAMPLES_PER_BLOCK))
    n_v = max(2, math.ceil(geo.width * SAMPLES_PER_BLOCK))
    cells = set()
    for u in sample_us(n_u):
        for v in sample_us(n_v):
            x, _, z = deck_point(cfg, geo, u, v)
            cells.add((to_block(x), to_block(z)))

    along_x = geo.offsets[0][0] == 0             # side step is in Z -> runs along X
    pick = (lambda p: p[0]) if along_x else (lambda p: p[2])
    a0 = pick(midpoint(cfg.start1, cfg.start2))
    a1 = pick(midpoint(cfg.end1, cfg.end2))
    span = (a1 - a0) or 1
    clamp = lambda t: min(max(t, 0.0), 1.0)

    road = {}
    for x, z in cells:
        along, lateral = (x, z) if along_x else (z, x)
        u = clamp((along - a0) / span)
        e0, e1 = deck_point(cfg, geo, u, 0), deck_point(cfg, geo, u, 1)
        l0, l1 = (e0[2], e1[2]) if along_x else (e0[0], e1[0])
        v = clamp((lateral - l0) / (l1 - l0)) if l1 != l0 else 0.5
        road[(x, z)] = (round_half(deck_point(cfg, geo, u, v)[1]), u)
    return road


def cable_clearance(cfg, geo, u, side):
    """Lowest Y a cable bar may sit at, above the road (or above the rail)."""
    level = edge_level(cfg, geo, u, side)
    if cfg.guard_rails:
        return rail_top_y(level) + 1          # just above the rail's top row
    return math.ceil(level) + 2               # 2 blocks above the road


# ============================================================== 6. builders
def build_deck(grid, road):
    """Full block on whole heights; top slab + bottom slab on half heights."""
    for (x, z), (level, _) in road.items():
        if level.is_integer():
            set_block(grid, (x, int(level), z), ROAD_BLOCK)
        else:
            low = math.floor(level)
            set_block(grid, (x, low, z), f"{ROAD_SLAB}[type=top]")
            set_block(grid, (x, low + 1, z), f"{ROAD_SLAB}[type=bottom]")


def rectangle_corners(a, b):
    """
    Turn two opposite corners of a rectangle into Start 1/2 and End 1/2.
    The bridge runs along the rectangle's longer side (X if it's a square);
    corner A's Y is used at the start and corner B's Y at the end.
    """
    (ax, ay, az), (bx, by, bz) = a, b
    if abs(bx - ax) >= abs(bz - az):               # runs along X
        return (ax, ay, az), (ax, ay, bz), (bx, by, az), (bx, by, bz)
    return (ax, ay, az), (bx, ay, az), (ax, by, bz), (bx, by, bz)


def tower_count(length, extra_towers=True):
    """2 towers up to 400 blocks, then one per 133.3 blocks (401 -> 3, 534 -> 4 ...)."""
    if not extra_towers or length <= EXTRA_TOWER_LENGTH:
        return 2
    return int(length // BLOCKS_PER_TOWER)


def tower_positions(cfg, geo):
    """
    Tower / arch-foot positions (u, 0..1). Evenly spaced, with each end span
    1/3 of a tower-to-tower span - so 2 towers land at 1/5 and 4/5. Rounded
    to whole blocks and mirrored, so the bridge is always symmetrical.
    """
    n = tower_count(geo.length, cfg.extra_towers)
    gap = 1 / ((n - 1) + 2 * END_SPAN_RATIO)
    end = END_SPAN_RATIO * gap
    length = max(geo.length, 1)
    # 1x1 towers centre on a block; 2x2 towers centre on the seam between two blocks
    shift = 0.5 if cfg.tower_size == 2 else 0.0
    half = [(round((end + i * gap) * length - shift) + shift) / length for i in range(n // 2)]
    middle = [0.5] if n % 2 else []
    return half + middle + [1 - u for u in reversed(half)]


def tower_note(cfg):
    """One-line message for the window when a bridge gets extra towers ('' otherwise)."""
    length = compute_geometry(cfg).length
    n = tower_count(length, True)
    if n == 2:
        return ""
    if not cfg.extra_towers:
        return f"This bridge is {length:.0f} blocks long - extra towers are off, using 2."
    return f"This bridge is {length:.0f} blocks long, so it gets {n} towers instead of 2."


def arch_segments(cfg, geo):
    """
    Arch pieces as (u_from, u_to, u_peak, peak_y), with a foot under every tower:
      half arch  start -> first tower  (highest at the start)
      full arch  between each pair of towers (highest in the middle)
      half arch  last tower -> end     (highest at the end)
    Each peak sits 1 block under the road above it.
    """
    towers = tower_positions(cfg, geo)
    pieces = [(0.0, towers[0], 0.0)]
    pieces += [(a, b, (a + b) / 2) for a, b in zip(towers, towers[1:])]
    pieces.append((towers[-1], 1.0, 1.0))
    return [(a, b, p, math.floor(round_half(deck_point(cfg, geo, p, 0.5)[1])) - 1)
            for a, b, p in pieces]


def arch_y(u, segment, floor_y):
    """Parabola through floor_y at the foot (or feet) and peak_y at u_peak."""
    u_from, u_to, u_peak, peak_y = segment
    reach = max(u_peak - u_from, u_to - u_peak)      # distance from peak to a foot
    t = (u - u_peak) / reach
    return floor_y + (peak_y - floor_y) * (1 - t * t)


def build_support_arch(grid, cfg, geo, road):
    """
    Solid brick arch across the road width: a main arch between the towers,
    plus a half arch at each end. Every foot lands on the floor under the towers.
    """
    segments = [s for s in arch_segments(cfg, geo) if s[3] > cfg.floor_y]
    du = 0.5 / max(geo.length, 1)
    for (x, z), (level, u) in road.items():
        segment = next((s for s in segments if s[0] <= u <= s[1]), None)
        if segment is None:
            continue
        u_from, u_to = segment[0], segment[1]
        road_bottom = math.floor(level)
        neighbours = [arch_y(min(max(u + d, u_from), u_to), segment, cfg.floor_y) for d in (-du, du)]
        top = min(to_block(arch_y(u, segment, cfg.floor_y)), road_bottom - 1)
        bottom = max(cfg.floor_y, min(top, to_block(min(neighbours))))
        place_column(grid, x, z, bottom, top, ARCH_BLOCK)
        # vertical spandrel columns between the arch and the road
        from_middle = to_block(abs(u - 0.5) * geo.length)  # counted from the middle: symmetrical
        if from_middle % SPANDREL_SPACING == 0 and top + 1 <= road_bottom - 1:
            place_column(grid, x, z, top + 1, road_bottom - 1, ARCH_BLOCK)


def side_line(cfg, geo, road, side):
    """
    The line of columns just outside one edge of the road, taken from the road's
    own edge blocks - so rails, towers, cables and hangers always sit right
    against the road, even on a diagonal bridge.

    Returns an ordered list of dicts:
        cell  (x, z)   the column
        u              position along the bridge (0..1)
        level          road height at the edge beside it (whole or half block)
        main           True for the one column per row along the bridge;
                       False for corner blocks added where the edge steps sideways.
                       The rail skips those (a staircase of solid blocks looks fine),
                       but the cable uses them - bars don't connect diagonally.
    """
    ox, oz = geo.offsets[side]
    along_x = ox == 0                       # side step is in Z -> bridge runs along X
    out = oz if along_x else ox             # +1 / -1: which way is "outside"

    def split(cell):                        # (along, lateral)
        return (cell[0], cell[1]) if along_x else (cell[1], cell[0])

    def join(along, lateral):
        return (along, lateral) if along_x else (lateral, along)

    edges = {}                               # along -> (lateral of the road's edge block)
    for cell in road:
        a, lat = split(cell)
        if a not in edges or (lat - edges[a]) * out > 0:
            edges[a] = lat

    line = []
    rows = sorted(edges)
    for i, a in enumerate(rows):
        level, u = road[join(a, edges[a])]
        rail = edges[a] + out
        line.append({"cell": join(a, rail), "u": u, "level": level, "main": True})
        if i + 1 < len(rows) and rows[i + 1] == a + 1:
            nxt_level, nxt_u = road[join(a + 1, edges[a + 1])]
            nxt = edges[a + 1] + out
            if (nxt - rail) * out > 0:      # edge steps outward: corner on this row
                for lat in range(rail + out, nxt + out, out):
                    line.append({"cell": join(a, lat), "u": u, "level": level, "main": False})
            elif nxt != rail:               # edge steps inward: corner on the next row
                for lat in range(rail, nxt, -out):
                    line.append({"cell": join(a + 1, lat), "u": nxt_u, "level": nxt_level,
                                 "main": False})
    return line


def main_steps(line):
    """Steps-from-the-middle for every entry; corner blocks share their row's value."""
    mains = [e for e in line if e["main"]]
    steps = dict(zip((id(e) for e in mains), steps_from_middle(len(mains))))
    current, out = 0, []
    for e in line:
        current = steps.get(id(e), current)
        out.append(current)
    return out


# Guard rail pattern, one entry per column, repeating every 6 columns:
#   gap, post, diagonal, centre, diagonal, post   ->   |X| |X| ...
RAIL_PATTERN = ("gap", "post", "diag", "centre", "diag", "post")


# Each rail column drawn in half blocks, bottom (0) to top (7) - 4 blocks tall.
# Halves 0 and 7 are the bottom and top rows; 2-5 hold the X.
RAIL_HALVES = {
    "gap":    (0, 7),
    "post":   (0, 1, 6, 7),
    "diag":   (0, 2, 5, 7),
    "centre": (0, 3, 4, 7),
}


def rail_top_y(level):
    """Block Y of the rail's top row for a road at `level` (whole or half block)."""
    return math.floor((2 * level + 5) / 2)


def rail_column(grid, cfg, x, z, level, kind):
    """
    One column of the rail. It starts one block below the road block and rises in
    half-block steps with the road (level = road height, whole or half block), so on
    a slab step the whole pattern lifts by half a block. Each block becomes a top
    slab, bottom slab or full block depending on which of its halves are filled.
    """
    base = round(2 * level) - 2                    # rail's lowest half, in half blocks
    filled = {base + h for h in RAIL_HALVES[kind]}
    for y in range(base // 2, (base + 7) // 2 + 1):
        lower, upper = 2 * y in filled, 2 * y + 1 in filled
        if lower and upper:
            set_block(grid, (x, y, z), cfg.tower_block)
        elif lower:
            set_block(grid, (x, y, z), cfg.tower_slab("bottom"))
        elif upper:
            set_block(grid, (x, y, z), cfg.tower_slab("top"))


def build_guard_rails(grid, cfg, geo, road):
    """
    Concrete rail one block outside the road on both sides, with the X pattern
    between. The pattern is lined up so the middle of the bridge falls on a gap
    between two X's - both halves of the bridge then mirror each other.
    """
    for side in (0, 1):
        line = side_line(cfg, geo, road, side)
        # counted outward from the middle; an even count gets a double gap there
        for step, entry in zip(main_steps(line), line):
            if not entry["main"]:
                continue                       # corner blocks are for the cable only
            x, z = entry["cell"]
            kind = RAIL_PATTERN[step % len(RAIL_PATTERN)]
            rail_column(grid, cfg, x, z, entry["level"], kind)


def plan_suspension(cfg, geo):
    """Work out tower positions, sag, cable attachment heights and tower tops."""
    towers = tower_positions(cfg, geo)
    main_len = max(b - a for a, b in zip(towers, towers[1:])) * geo.length
    side_len = towers[0] * geo.length
    sag = SAG_RATIO * main_len
    attach = [to_block(max(cable_clearance(cfg, geo, u, s) for s in (0, 1)) + sag)
              for u in towers]
    tower_top = [a + TOWER_EXTRA_HEIGHT for a in attach]

    def side_sag(side, ua, ya, ub, yb):
        """10% sag, reduced if the cable would dip below its clearance."""
        allowed = SAG_RATIO * side_len
        for i in range(1, 50):
            t = i / 50
            room = lerp(ya, yb, t) - cable_clearance(cfg, geo, lerp(ua, ub, t), side)
            allowed = min(allowed, room / (4 * t * (1 - t)))
        return max(0.0, allowed)

    side_sags = {}
    for side in (0, 1):
        start_y = cable_clearance(cfg, geo, 0.0, side)
        end_y = cable_clearance(cfg, geo, 1.0, side)
        side_sags[side] = (side_sag(side, 0.0, start_y, towers[0], attach[0]),
                           side_sag(side, towers[-1], attach[-1], 1.0, end_y))
    return {"towers": towers, "sag": sag, "attach": attach, "tower_top": tower_top,
            "side_sags": side_sags}


def cable_y(cfg, geo, plan, u, side):
    """Cable height: end spans from the road ends, sagging spans between towers."""
    towers, attach = plan["towers"], plan["attach"]
    if u <= towers[0]:
        return sagging_curve(u, 0.0, cable_clearance(cfg, geo, 0.0, side), towers[0], attach[0],
                             plan["side_sags"][side][0])
    if u >= towers[-1]:
        return sagging_curve(u, towers[-1], attach[-1], 1.0, cable_clearance(cfg, geo, 1.0, side),
                             plan["side_sags"][side][1])
    j = max(i for i, t in enumerate(towers[:-1]) if t <= u)
    u0, u1, a, b = towers[j], towers[j + 1], attach[j], attach[j + 1]
    low = cable_clearance(cfg, geo, (u0 + u1) / 2, side)     # 2 blocks over the road mid-span
    return sagging_curve(u, u0, a, u1, b, (a + b) / 2 - low)


def tower_footprint(anchor, offset, size):
    """1x1 or an unbroken axis-aligned 2x2 growing away from the road."""
    if size == 1:
        return [anchor]
    dx = offset[0] or 1
    dz = offset[1] or 1
    return [(anchor[0] + i * dx, anchor[1] + j * dz) for i in (0, 1) for j in (0, 1)]


def tower_anchor(cfg, geo, line, u, side):
    """
    Column a tower grows from: on the side line, right against the road.
    A 2x2 tower is two blocks long along the road, so its anchor is pulled back
    half a block - that centres it on its position and keeps towers at mirrored
    positions exactly symmetrical. On a diagonal edge it uses the outermost of
    its two rows, so it never overlaps the road.
    """
    ox, oz = geo.offsets[side]
    along_x = ox == 0
    out = oz if along_x else ox
    x, _, z = deck_point(cfg, geo, u, side)
    along = x if along_x else z
    rows = {(e["cell"][0] if along_x else e["cell"][1]): (e["cell"][1] if along_x else e["cell"][0])
            for e in line if e["main"]}
    nearest = lambda a: min(rows, key=lambda r: abs(r - a))
    if cfg.tower_size == 1:
        a = nearest(to_block(along))
        lat = rows[a]
    else:
        a = nearest(to_block(along - 0.5))
        lat = max(rows[a], rows.get(a + 1, rows[a]), key=lambda v: v * out)
    return (a, lat) if along_x else (lat, a)


def build_towers(grid, cfg, geo, plan, lines):
    """Towers on both sides at every tower position, plus a crossbeam at the top of each pair."""
    tower_cells = set()
    for i, u in enumerate(plan["towers"]):
        top = plan["tower_top"][i]
        pair = []
        for side in (0, 1):
            footprint = tower_footprint(tower_anchor(cfg, geo, lines[side], u, side),
                                        geo.offsets[side], cfg.tower_size)
            base = cfg.floor_y if cfg.sea_arch else math.floor(edge_level(cfg, geo, u, side)) - 1
            for x, z in footprint:
                place_column(grid, x, z, base, top, cfg.tower_block)
                tower_cells.add((x, z))
            pair.append(footprint)
        for x0, z0 in pair[0]:                      # crossbeam
            for x1, z1 in pair[1]:
                place_line(grid, (x0, top, z0), (x1, top, z1), cfg.tower_block)
    return tower_cells


def rasterize_cable(points):
    """
    Turn an ordered list of (x, z, y) bar positions into blocks.
    At a one-block step from chain A (height ya) to chain B (height yb):
      pad A's height one column forward, and B's height one column back,
    so the two pads sit diagonally to each other and the bars stay connected.
    Steeper steps get a vertical run instead.
    """
    blocks = {(x, y, z) for x, z, y in points}
    for (ax, az, ay), (bx, bz, by) in zip(points, points[1:]):
        if (ax, az) == (bx, bz):
            blocks.update((ax, y, az) for y in range(min(ay, by), max(ay, by) + 1))
        elif abs(by - ay) == 1:
            blocks.add((bx, ay, bz))    # a4
            blocks.add((ax, by, az))    # b3
        elif ay != by:
            blocks.update((ax, y, az) for y in range(min(ay, by), max(ay, by) + 1))
    return blocks


def build_cables(grid, cfg, geo, plan, lines):
    """Two cables along the side lines. Returns {side: {(x, z): lowest bar y}} for hangers."""
    lowest = {}
    for side in (0, 1):
        points = []
        for entry in lines[side]:
            x, z = entry["cell"]
            y = to_block(cable_y(cfg, geo, plan, entry["u"], side))
            floor = rail_top_y(entry["level"]) + 1 if cfg.guard_rails else math.ceil(entry["level"]) + 1
            p = (x, z, max(y, floor))                   # never inside the rail or the road
            if not points or points[-1] != p:
                points.append(p)
        lowest[side] = {}
        for x, y, z in rasterize_cable(points):
            set_block(grid, (x, y, z), cfg.cable_block, overwrite=False)
            lowest[side][(x, z)] = min(y, lowest[side].get((x, z), y))
    return lowest


def build_hangers(grid, cfg, geo, road, cable_lowest, tower_cells, lines):
    """Vertical bars from cable to road (or rail top) every HANGER_SPACING blocks."""
    for side in (0, 1):
        line = lines[side]
        for step, entry in zip(main_steps(line), line):
            x, z = entry["cell"]
            # counted from the middle so both halves of the bridge match
            if not entry["main"] or step % HANGER_SPACING or (x, z) in tower_cells or (x, z) in road:
                continue
            if (x, z) not in cable_lowest[side]:
                continue
            level = entry["level"]
            bottom = rail_top_y(level) + 1 if cfg.guard_rails else math.floor(level)
            top = cable_lowest[side][(x, z)] - 1
            if bottom <= top:
                place_column(grid, x, z, bottom, top, cfg.cable_block, overwrite=False)


# ============================================================== 7. orchestration
def validate_config(cfg):
    errors = []
    pts = [cfg.start1, cfg.start2, cfg.end1, cfg.end2]
    if any(not MIN_Y <= p[1] <= MAX_Y for p in pts):
        errors.append(f"All Y values must be between {MIN_Y} and {MAX_Y}.")
    if not MIN_Y <= cfg.floor_y <= MAX_Y:
        errors.append(f"The floor Y must be between {MIN_Y} and {MAX_Y}.")
    geo = compute_geometry(cfg)
    if geo.length < 5:
        errors.append("The bridge must be at least 5 blocks long.")
    if geo.width < 1 or (0, 0) in geo.offsets:
        errors.append("Start 1 / Start 2 (and End 1 / End 2) must be different columns "
                      "(in rectangle mode, the corners must differ in both X and Z).")
    if cfg.sea_arch and not errors:
        mid = deck_point(cfg, geo, 0.5, 0.5)[1]
        if mid < cfg.floor_y + 3:
            errors.append(f"The road must be at least 3 blocks above the floor (Y={cfg.floor_y}) for the arch.")
    return errors


def generate_bridge(cfg):
    """Build every requested part. Returns (blocks dict, info dict)."""
    errors = validate_config(cfg)
    if errors:
        raise ValueError("\n".join(errors))

    geo = compute_geometry(cfg)
    road = compute_road_columns(cfg, geo)
    grid = {}
    info = {"span": geo.length, "rise": geo.rise}

    if cfg.sea_arch:
        build_support_arch(grid, cfg, geo, road)
    build_deck(grid, road)
    if cfg.guard_rails:
        build_guard_rails(grid, cfg, geo, road)
    if cfg.suspension:
        plan = plan_suspension(cfg, geo)
        if max(plan["tower_top"]) > MAX_Y:
            raise ValueError("Towers would go above the build limit - lower the bridge or shorten it.")
        lines = {side: side_line(cfg, geo, road, side) for side in (0, 1)}
        tower_cells = build_towers(grid, cfg, geo, plan, lines)
        cable_lowest = build_cables(grid, cfg, geo, plan, lines)
        build_hangers(grid, cfg, geo, road, cable_lowest, tower_cells, lines)
        info.update(sag=plan["sag"], tower_top=plan["tower_top"], towers=len(plan["towers"]))

    info["blocks"] = len(grid)
    return grid, info


def summarize(info, origin=None, size=None):
    lines = [
        f"Span: {info['span']:.1f} blocks   Road rise: {info['rise']:.2f}",
        f"Blocks placed: {info['blocks']}",
    ]
    if size and origin:
        lines += [f"Size (W x H x L): {size[0]} x {size[1]} x {size[2]}",
                  f"Paste min corner at: {origin[0]}, {origin[1]}, {origin[2]}"]
    if "sag" in info:
        tops = ", ".join(f"Y={y}" for y in info["tower_top"])
        lines.insert(1, f"Towers: {info['towers']}   Cable sag: {info['sag']:.1f}   Tower tops: {tops}")
    return "\n".join(lines)


# ============================================================== 8. preview drawing
BLOCK_COLORS = {
    "cobbled_deepslate": "#4d4d52",
    "cobbled_deepslate_slab": "#5e5e63",
    "bricks": "#9a4f3c",
    "iron_bars": "#8c8c8c",
    "waxed_copper_bars": "#c46f4f",
    "waxed_exposed_copper_bars": "#a5806a",
    "waxed_weathered_copper_bars": "#6c9a7a",
    "waxed_oxidized_copper_bars": "#4fa98f",
}
CONCRETE_HEX = {
    "white": "#cfd5d6", "light_gray": "#7d7d73", "gray": "#36393d", "black": "#080a0f",
    "brown": "#603b1f", "red": "#8e2020", "orange": "#e06100", "yellow": "#f0af15",
    "lime": "#5ea818", "green": "#495b24", "cyan": "#157788", "light_blue": "#2389c6",
    "blue": "#2c2e8f", "purple": "#64209c", "magenta": "#a9309f", "pink": "#d5658e",
}
WATER_COLOR = "#cfe3f5"
GROUND_COLOR = "#d9c9a8"


def block_color(block):
    base = block.split("[")[0].split(":")[1]
    for color, hex_code in CONCRETE_HEX.items():
        if base.startswith(color + "_concrete"):
            return hex_code
    return BLOCK_COLORS.get(base, "#ff00ff")


def block_shape(block):
    """(bottom, top, side inset) of a block inside its cell - slabs are half height."""
    if "[type=bottom]" in block:
        return 0.0, 0.5, 0.0
    if "[type=top]" in block:
        return 0.5, 1.0, 0.0
    return 0.0, 1.0, 0.0


def side_view_rects(grid, geo):
    """
    Elevation seen from side 0 of the bridge. Returns [(h0, y0, h1, y1, color)]
    in block units, ordered far-to-near so nearer blocks are drawn on top.
    """
    along_x = geo.offsets[0][0] == 0          # side step is in Z -> bridge runs along X
    depth_axis = 2 if along_x else 0
    near_sign = geo.offsets[0][1] if along_x else geo.offsets[0][0]
    rects = []
    for (x, y, z), block in sorted(grid.items(), key=lambda kv: kv[0][depth_axis] * near_sign):
        h = x if along_x else z
        bottom, top, inset = block_shape(block)
        rects.append((h + inset, y + bottom, h + 1 - inset, y + top, block_color(block)))
    return rects


def top_view_rects(grid, geo):
    """
    Plan view: the highest block in every column, turned so the bridge
    always runs left to right (same direction as the side view).
    """
    along_x = geo.offsets[0][0] == 0
    highest = {}
    for (x, y, z), block in grid.items():
        if (x, z) not in highest or y > highest[(x, z)][0]:
            highest[(x, z)] = (y, block)
    rects = []
    for (x, z), (_, block) in highest.items():
        h, v = (x, z) if along_x else (z, x)
        rects.append((h, v, h + 1, v + 1, block_color(block)))
    return rects


def fit_transform(rects, width, max_height, flip_y, pad=12, max_scale=20):
    """
    Scale block units to canvas pixels, keeping blocks square.
    Returns (to_px, canvas_height, bounds) - the canvas shrinks to fit the content.
    """
    h_min = min(r[0] for r in rects)
    h_max = max(r[2] for r in rects)
    v_min = min(r[1] for r in rects)
    v_max = max(r[3] for r in rects)
    scale = min((width - 2 * pad) / max(h_max - h_min, 1),
                (max_height - 2 * pad) / max(v_max - v_min, 1), max_scale)
    height = int((v_max - v_min) * scale + 2 * pad)

    def to_px(h, v):
        px = pad + (h - h_min) * scale
        py = (height - pad - (v - v_min) * scale) if flip_y else (pad + (v - v_min) * scale)
        return px, py

    return to_px, height, (h_min, h_max, v_min, v_max)


def draw_rects(canvas, rects, to_px):
    for h0, v0, h1, v1, color in rects:
        x0, y0 = to_px(h0, v0)
        x1, y1 = to_px(h1, v1)
        canvas.create_rectangle(x0, y0, x1, y1, fill=color, outline="")


def draw_side_view(canvas, grid, geo, cfg, width, max_height):
    rects = side_view_rects(grid, geo)
    to_px, height, (h_min, h_max, v_min, _) = fit_transform(rects, width, max_height, flip_y=True)
    canvas.configure(height=height)
    if v_min <= cfg.floor_y:                                 # water / ground below the floor
        x0, y0 = to_px(h_min - 1, cfg.floor_y)
        x1, _ = to_px(h_max + 1, cfg.floor_y)
        fill = WATER_COLOR if cfg.over_sea else GROUND_COLOR
        canvas.create_rectangle(x0, y0, x1, height, fill=fill, outline="")
    draw_rects(canvas, rects, to_px)


def draw_top_view(canvas, grid, geo, width, max_height):
    rects = top_view_rects(grid, geo)
    to_px, height, _ = fit_transform(rects, width, max_height, flip_y=False)
    canvas.configure(height=height)
    draw_rects(canvas, rects, to_px)


# ============================================================== 9. GUI
def run_gui():
    import os
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    PREVIEW_W, SIDE_MAX_H, TOP_MAX_H = 1000, 360, 300

    class PreviewWindow(tk.Toplevel):
        """Shows the finished bridge; saving the .schem is optional."""

        def __init__(self, master, cfg, grid, info):
            super().__init__(master)
            self.title("Bridge preview")
            self.resizable(False, False)
            self.grid_blocks, self.info = grid, info
            geo = compute_geometry(cfg)

            ttk.Label(self, text=summarize(info), justify="left").pack(anchor="w", padx=10, pady=(10, 4))
            ttk.Label(self, text="Side view").pack(anchor="w", padx=10)
            side = tk.Canvas(self, width=PREVIEW_W, height=SIDE_MAX_H, bg="white", highlightthickness=1)
            side.pack(padx=10)
            ttk.Label(self, text="Top view").pack(anchor="w", padx=10, pady=(6, 0))
            top = tk.Canvas(self, width=PREVIEW_W, height=TOP_MAX_H, bg="white", highlightthickness=1)
            top.pack(padx=10)
            draw_side_view(side, grid, geo, cfg, PREVIEW_W, SIDE_MAX_H)
            draw_top_view(top, grid, geo, PREVIEW_W, TOP_MAX_H)

            buttons = ttk.Frame(self)
            buttons.pack(fill="x", padx=10, pady=10)
            ttk.Button(buttons, text="Save .schem…", command=self._on_save).pack(side="left")
            ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")

        def _on_save(self):
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".schem",
                                                filetypes=[("Schematic", "*.schem")],
                                                initialfile="bridge.schem")
            if not path:
                return
            folder = os.path.dirname(path)
            name = os.path.splitext(os.path.basename(path))[0]
            try:
                origin, size = write_schem(self.grid_blocks, folder, name)
            except Exception as err:            # mcschematic / file errors
                messagebox.showerror("Bridge Generator", str(err), parent=self)
                return
            messagebox.showinfo("Bridge Generator",
                                f"Saved {name}.schem\n\n{summarize(self.info, origin, size)}",
                                parent=self)

    class BridgeApp(tk.Tk):
        POINT_NAMES = ("Start 1", "Start 2", "End 1", "End 2")

        def __init__(self):
            super().__init__()
            self.title("Minecraft Bridge Generator")
            self.resizable(False, False)
            self.point_vars = {}
            self._build_point_inputs()
            self._build_options()
            self._build_materials()
            self._build_actions()
            self._on_option_change()

        # ---- layout
        # In rectangle mode only two rows are shown: Start 1 becomes "Corner A"
        # and End 2 becomes "Corner B" (their values are kept when switching back).
        RECT_ROWS = {"Start 1": "Corner A", "End 2": "Corner B"}

        def _build_point_inputs(self):
            frame = ttk.LabelFrame(self, text="Road corners (block coordinates)")
            frame.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="ew")
            self.rect_mode = tk.BooleanVar()
            mode = ttk.Frame(frame)
            mode.grid(row=0, column=0, columnspan=4, sticky="w", padx=5, pady=(2, 4))
            ttk.Radiobutton(mode, text="4 corners", variable=self.rect_mode, value=False,
                            command=self._on_mode_change).pack(side="left")
            ttk.Radiobutton(mode, text="2 opposite corners (rectangle)", variable=self.rect_mode,
                            value=True, command=self._on_mode_change).pack(side="left", padx=(10, 0))
            for col, axis in enumerate("XYZ", start=1):
                ttk.Label(frame, text=axis).grid(row=1, column=col)
            self.point_rows = {}
            for row, name in enumerate(self.POINT_NAMES, start=2):
                label = ttk.Label(frame, text=name)
                label.grid(row=row, column=0, sticky="w", padx=5)
                widgets = [label]
                self.point_vars[name] = []
                for col in range(3):
                    var = tk.StringVar()
                    var.trace_add("write", lambda *_: self._update_tower_note())
                    entry = ttk.Entry(frame, textvariable=var, width=8)
                    entry.grid(row=row, column=col + 1, padx=2, pady=2)
                    widgets.append(entry)
                    self.point_vars[name].append(var)
                self.point_rows[name] = widgets
            self.rect_hint = ttk.Label(frame, foreground="gray",
                                       text="The bridge runs along the rectangle's longer side.")
            self.rect_hint.grid(row=6, column=0, columnspan=4, sticky="w", padx=5)
            self.rect_hint.grid_remove()

        def _on_mode_change(self):
            rect = self.rect_mode.get()
            for name, widgets in self.point_rows.items():
                if name in self.RECT_ROWS:
                    widgets[0].configure(text=self.RECT_ROWS[name] if rect else name)
                else:
                    for w in widgets:
                        w.grid_remove() if rect else w.grid()
            self.rect_hint.grid() if rect else self.rect_hint.grid_remove()
            self._update_tower_note()

        def _build_options(self):
            frame = ttk.LabelFrame(self, text="Options")
            frame.grid(row=1, column=0, padx=10, pady=5, sticky="ew")
            self.sea_arch = tk.BooleanVar()
            self.suspension = tk.BooleanVar()
            self.guard_rails = tk.BooleanVar()
            ttk.Checkbutton(frame, text="Arch support (down to the floor)", variable=self.sea_arch,
                            command=self._on_option_change).grid(row=0, column=0, sticky="w")
            ttk.Checkbutton(frame, text="Suspension (towers + cables)", variable=self.suspension,
                            command=self._on_option_change).grid(row=1, column=0, sticky="w")
            ttk.Checkbutton(frame, text="Guard rails", variable=self.guard_rails,
                            command=self._on_option_change).grid(row=2, column=0, sticky="w")
            self.not_over_sea = tk.BooleanVar()
            ttk.Checkbutton(frame, text="Not building over sea level", variable=self.not_over_sea,
                            command=self._on_option_change).grid(row=3, column=0, sticky="w")
            floor_row = ttk.Frame(frame)
            floor_row.grid(row=4, column=0, sticky="w", padx=(22, 0))
            ttk.Label(floor_row, text="Floor Y").pack(side="left")
            self.floor_var = tk.StringVar(value=str(SEA_LEVEL))
            self.floor_entry = ttk.Entry(floor_row, textvariable=self.floor_var, width=6)
            self.floor_entry.pack(side="left", padx=4)
            self.extra_towers = tk.BooleanVar(value=True)
            ttk.Checkbutton(frame, text=f"Extra towers on bridges over {EXTRA_TOWER_LENGTH} blocks",
                            variable=self.extra_towers,
                            command=self._on_option_change).grid(row=5, column=0, sticky="w")
            self.tower_note = ttk.Label(frame, text="", foreground="#b35c00", wraplength=330, justify="left")
            self.tower_note.grid(row=6, column=0, sticky="w", padx=(22, 0))

        def _build_materials(self):
            frame = ttk.LabelFrame(self, text="Materials")
            frame.grid(row=2, column=0, padx=10, pady=5, sticky="ew")
            ttk.Label(frame, text="Concrete color (towers / rails)").grid(row=0, column=0, sticky="w")
            self.color = ttk.Combobox(frame, values=CONCRETE_COLORS, state="readonly", width=18)
            self.color.set("white")
            self.color.grid(row=0, column=1, padx=5, pady=2)
            ttk.Label(frame, text="Cable material").grid(row=1, column=0, sticky="w")
            self.cable = ttk.Combobox(frame, values=list(CABLE_MATERIALS), state="readonly", width=18)
            self.cable.set("Iron Bars")
            self.cable.grid(row=1, column=1, padx=5, pady=2)
            ttk.Label(frame, text="Tower size").grid(row=2, column=0, sticky="w")
            self.tower_size = ttk.Combobox(frame, values=["1x1", "2x2"], state="readonly", width=18)
            self.tower_size.set("1x1")
            self.tower_size.grid(row=2, column=1, padx=5, pady=2)

        def _build_actions(self):
            frame = ttk.Frame(self)
            frame.grid(row=3, column=0, padx=10, pady=(5, 10), sticky="ew")
            ttk.Button(frame, text="Generate preview", command=self._on_generate).pack(fill="x")

        # ---- behaviour
        def _on_option_change(self):
            suspension = "readonly" if self.suspension.get() else "disabled"
            self.cable.configure(state=suspension)
            self.tower_size.configure(state=suspension)
            uses_concrete = self.suspension.get() or self.guard_rails.get()
            self.color.configure(state="readonly" if uses_concrete else "disabled")
            if self.not_over_sea.get():
                self.floor_entry.configure(state="normal")
            else:
                self.floor_var.set(str(SEA_LEVEL))         # back to sea level
                self.floor_entry.configure(state="disabled")
            self._update_tower_note()

        def _read_points(self):
            """The four corners - worked out from Corner A / B in rectangle mode."""
            names = list(self.RECT_ROWS) if self.rect_mode.get() else self.POINT_NAMES
            points = []
            for name in names:
                label = self.RECT_ROWS[name] if self.rect_mode.get() else name
                try:
                    points.append(tuple(int(v.get()) for v in self.point_vars[name]))
                except ValueError:
                    raise ValueError(f"{label} needs whole-number X, Y and Z values.")
            return rectangle_corners(*points) if self.rect_mode.get() else points

        def _update_tower_note(self):
            """Tell the user straight away when the coordinates give a long bridge."""
            if not hasattr(self, "tower_note"):
                return
            text = ""
            if self.suspension.get() or self.sea_arch.get():
                try:
                    cfg = BridgeConfig(*self._read_points(), extra_towers=self.extra_towers.get())
                    text = tower_note(cfg)
                except (ValueError, ZeroDivisionError):
                    text = ""                               # coordinates not finished yet
            self.tower_note.configure(text=text)

        def _read_floor(self):
            if not self.not_over_sea.get():
                return SEA_LEVEL
            try:
                return int(self.floor_var.get())
            except ValueError:
                raise ValueError("Floor Y needs a whole number.")

        def _read_config(self):
            return BridgeConfig(
                *self._read_points(),
                sea_arch=self.sea_arch.get(),
                suspension=self.suspension.get(),
                guard_rails=self.guard_rails.get(),
                tower_size=2 if self.tower_size.get() == "2x2" else 1,
                concrete_color=self.color.get(),
                cable_block=CABLE_MATERIALS[self.cable.get()],
                floor_y=self._read_floor(),
                over_sea=not self.not_over_sea.get(),
                extra_towers=self.extra_towers.get(),
            )

        def _on_generate(self):
            try:
                cfg = self._read_config()
                grid, info = generate_bridge(cfg)
            except ValueError as err:
                messagebox.showerror("Bridge Generator", str(err))
                return
            PreviewWindow(self, cfg, grid, info)

    BridgeApp().mainloop()


def main():
    run_gui()


if __name__ == "__main__":
    main()
