"""
build_schem.py

Reads the per-tile .txt files produced by main.py (map_flat_R_C.txt or
map_stair_R_C.txt) inside an output folder and builds a single .schem
file covering the whole map, ready to import into Amulet Editor and
paste into a Bedrock world.

Usage:
    python build_schem.py "outputs\\Athens4x3_stair_4x3"

Or just run it with no arguments and it will prompt you for the folder.

Requires: pip install mcschematic --break-system-packages
(drop --break-system-packages if you're not on that kind of Python install)
"""

import os
import re
import sys
import mcschematic

# ---------------------------------------------------------------------------
# Friendly block name -> Java Edition block id.
# The palette stores display names (e.g. "White Wool"); mcschematic/.schem
# files use Java block ids. Amulet translates Java ids to whatever Bedrock
# version your world uses when you paste, so you don't need Bedrock ids here.
#
# If you add new rows to palette.csv/paletteS.csv, add the matching entry
# here too -- anything missing will fall back to minecraft:stone and get
# printed as a warning at the end of the run.
# ---------------------------------------------------------------------------
BLOCK_MAP = {
    "Slime Block": "minecraft:slime_block",
    "Sandstone": "minecraft:sandstone",
    "Mushroom Stem": "minecraft:mushroom_stem",
    "Redstone Block": "minecraft:redstone_block",
    "Packed Ice": "minecraft:packed_ice",
    "Block of Iron": "minecraft:iron_block",
    "Flowering Azalea": "minecraft:flowering_azalea",
    "White Wool": "minecraft:white_wool",
    "Clay": "minecraft:clay",
    "Granite": "minecraft:granite",
    "Stone": "minecraft:stone",
    "Oak Planks": "minecraft:oak_planks",
    "Diorite": "minecraft:diorite",
    "Orange Wool": "minecraft:orange_wool",
    "Magenta Wool": "minecraft:magenta_wool",
    "Light Blue Wool": "minecraft:light_blue_wool",
    "Yellow Wool": "minecraft:yellow_wool",
    "Lime Wool": "minecraft:lime_wool",
    "Pink Wool": "minecraft:pink_wool",
    "Gray Wool": "minecraft:gray_wool",
    "Light Gray Wool": "minecraft:light_gray_wool",
    "Cyan Wool": "minecraft:cyan_wool",
    "Purple Wool": "minecraft:purple_wool",
    "Blue Wool": "minecraft:blue_wool",
    "Brown Wool": "minecraft:brown_wool",
    "Green Wool": "minecraft:green_wool",
    "Red Wool": "minecraft:red_wool",
    "Black Wool": "minecraft:black_wool",
    "Block of Gold": "minecraft:gold_block",
    "Lapis Lazuli": "minecraft:lapis_block",
    "Block of Emerald": "minecraft:emerald_block",
    "Spruce Planks": "minecraft:spruce_planks",
    "Netherrack": "minecraft:netherrack",
    "Cherry Planks": "minecraft:cherry_planks",
    "Orange Terracotta": "minecraft:orange_terracotta",
    "Magenta Terracotta": "minecraft:magenta_terracotta",
    "Light Blue Terracotta": "minecraft:light_blue_terracotta",
    "Yellow Terracotta": "minecraft:yellow_terracotta",
    "Lime Terracotta": "minecraft:lime_terracotta",
    "Pink Terracotta": "minecraft:pink_terracotta",
    "Tuff": "minecraft:tuff",
    "Mud Bricks": "minecraft:mud_bricks",
    "Mud": "minecraft:mud",
    "Purple Terracotta": "minecraft:purple_terracotta",
    "Blue Terracotta": "minecraft:blue_terracotta",
    "Brown Terracotta": "minecraft:brown_terracotta",
    "Green Terracotta": "minecraft:green_terracotta",
    "Red Terracotta": "minecraft:red_terracotta",
    "Black Terracotta": "minecraft:black_terracotta",
    "Crimson Nylium": "minecraft:crimson_nylium",
    "Crimson Planks": "minecraft:crimson_planks",
    "Crimson Log": "minecraft:crimson_hyphae",
    "Warped Nylium": "minecraft:warped_nylium",
    "Warped Planks": "minecraft:warped_planks",
    "Warped Log": "minecraft:warped_hyphae",
    "Warped Wart Block": "minecraft:warped_wart_block",
    "Deepslate": "minecraft:deepslate",
    "Raw Iron": "minecraft:raw_iron_block",
    # Verdant Froglight shares the exact same map color as Glow Lichen, so
    # it's a drop-in visual replacement -- and unlike lichen, it's a full,
    # self-supporting block that needs no special placement handling.
    "Glow Lichen": "minecraft:verdant_froglight",
    "Prismarine": "minecraft:prismarine",
}

# In dimensions like the End, there's no floor -- just void. Minecraft's
# map shading reads a column's elevation relative to the block one step
# north (-Z) of it; if that neighbor is void (no block at all) rather than
# an actual block, the game treats it as far lower than it really is, and
# the entire northernmost row of every map gets an incorrect bright-shade
# edge. A guard block one step further north than the structure fixes it:
# it's a real, always-present neighbor for shading purposes. Placed at a
# per-column height (see below) so the map's own top row still gets its
# correct relative shade rather than reading as flat. It never actually
# shows up on the map itself (z=-1 is outside any map's own 128-deep
# capture), so its own appearance doesn't matter -- End Stone is used
# since it isn't on the enderman-holdable list.
NORTH_GUARD_BLOCK = "minecraft:end_stone"

# Purely cosmetic backing row, one step further north than the guard row.
# It has no bearing on map shading -- only the immediate z=-1 neighbor is
# read for that -- it's just glass to look at.
NORTH_GLASS_BACKING_BLOCK = "minecraft:glass"

# These block names are on Minecraft's enderman-holdable list, meaning an
# enderman can pick one up if it has an exposed top face -- which any
# relief in a staircased build creates plenty of. A glass cap placed
# directly above each occurrence blocks line-of-sight/access to the top
# face without changing the map's own visible color from above (glass
# doesn't get sampled into map rendering the way a solid block would).
ENDERMAN_VULNERABLE_BLOCKS = {"Clay", "Mud", "Crimson Nylium", "Warped Nylium"}
ENDERMAN_CAP_BLOCK = "minecraft:glass"

TILE_SIZE = 128

# Y level the flat (non-staircased) map is built at.
FLAT_Y = 0

# Y level that staircase elevation 0 maps to. Elevations then go up/down
# from here. Kept well above 0 so negative deltas don't go below bedrock
# on older worlds; adjust freely.
STAIR_BASE_Y = 64

FILENAME_RE = re.compile(r"map_(flat|stair)_(\d+)_(\d+)\.txt$")


def parse_tile_file(path):
    """Yields (x_loc, y_loc, block_name, delta_elevation_or_None,
    cumulative_elevation_or_None) for one tile file. The delta/cumulative
    fields are None for a flat (non-staircased) tile file."""
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    # Find the "Block Locations:" marker, then skip its header row.
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Block Locations"):
            start = i + 2  # skip marker line + column header line
            break
    if start is None:
        return

    for line in lines[start:]:
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3:
            x_loc, y_loc, block_name = parts
            yield int(x_loc), int(y_loc), block_name, None, None
        elif len(parts) == 5:
            x_loc, y_loc, block_name, delta, cumulative = parts
            yield int(x_loc), int(y_loc), block_name, int(delta), int(cumulative)
        # else: not a data row (stray blank/malformed line) -- skip it


def build_schem(output_dir, schem_name=None, tiles=None):
    """tiles (optional): [(mode, row, col, entries), ...] where entries are
    the same tuples parse_tile_file() yields. When given, the tile data is
    used directly and no map_*.txt files need to exist (the web app passes
    it this way). When omitted, the .txt files in output_dir are read, as
    before."""
    tile_files = []
    if tiles is not None:
        tile_files = [(mode, row, col, list(entries)) for mode, row, col, entries in tiles]
    else:
        for fname in os.listdir(output_dir):
            m = FILENAME_RE.match(fname)
            if m:
                mode, row, col = m.group(1), int(m.group(2)), int(m.group(3))
                tile_files.append((mode, row, col, fname))

    if not tile_files:
        print(f"No map_flat_*.txt or map_stair_*.txt files found in: {output_dir}")
        return

    mode = tile_files[0][0]
    if any(t[0] != mode for t in tile_files):
        print("Mix of flat and stair tile files found in this folder -- that shouldn't "
              "happen. Only processing the tiles that match the first file found.")
        tile_files = [t for t in tile_files if t[0] == mode]

    # Lay every tile out side by side along the X axis only, in reading
    # order (row-major), instead of a row/col grid. Two separate 128x128
    # map regions must never sit north-south of each other in the physical
    # build: Minecraft's in-game map shading is computed from real
    # elevation differences to the actual north neighbor, so stacking two
    # regions would corrupt the seam between them, and a staircase's
    # elevation range compounding across several stacked rows can blow
    # past a dimension's height limit (the End is capped at 256) long
    # before it should. This only affects the physical capture build --
    # the finished map items get arranged into whatever row/col grid you
    # want afterward, in item frames, independently of this.
    tile_files.sort(key=lambda t: (t[1], t[2]))  # (row, col) -> reading order

    placements = {}  # (x, y, z) -> block_id, built up before anything is written to the schem
    unmapped = set()
    vulnerable_positions = []  # positions of blocks on the enderman-holdable list

    for tile_index, (mode, row, col, fname) in enumerate(tile_files):
        if tiles is not None:
            entries = fname  # already the tile's entries
        else:
            path = os.path.join(output_dir, fname)
            entries = list(parse_tile_file(path))

        # Anchor every column's own z=0 (northernmost) row to the same Y,
        # rather than normalizing the tile as a whole. That guarantees the
        # entire front edge of the ribbon -- every column, every tile --
        # sits dead level, with only the relative deltas further south in
        # each column shifting it up or down from there.
        #
        # That anchoring necessarily throws away z=0's own delta (relative
        # to whatever real or virtual neighbor it would have had one step
        # further north), since it's defined as cumulative(0) minus itself.
        # Without a real north neighbor at the matching height, every
        # map's top row reads as the flat middle shade regardless of what
        # it should have been. So the raw delta for y=0 is captured
        # separately here and used only to position that column's guard
        # block -- it never affects real content placement.
        col_baseline = {}
        col_z0_delta = {}
        if mode == "stair":
            for x_loc, y_loc, _block_name, delta, cumulative in entries:
                if y_loc == 0:
                    col_baseline[x_loc] = cumulative or 0
                    col_z0_delta[x_loc] = delta or 0

        x_offset = tile_index * TILE_SIZE

        for x_loc, y_loc, block_name, _delta, cumulative in entries:
            global_x = x_offset + x_loc
            global_z = y_loc  # every tile shares the same 128-wide Z band

            if mode == "stair":
                baseline = col_baseline.get(x_loc, 0)
                y = STAIR_BASE_Y + ((cumulative or 0) - baseline)
            else:
                y = FLAT_Y

            block_id = BLOCK_MAP.get(block_name)
            if block_id is None:
                unmapped.add(block_name)
                block_id = "minecraft:stone"

            placements[(global_x, y, global_z)] = block_id
            if block_name in ENDERMAN_VULNERABLE_BLOCKS:
                vulnerable_positions.append((global_x, y, global_z))

        # One guard block per column along this tile's own northern edge
        # (z=-1), giving the map's northernmost row a real neighbor to
        # compare elevation against instead of void -- and, since that
        # neighbor's own true delta was discarded by the baseline
        # anchoring above, placed one step higher or lower per column so
        # the correct shade actually gets reproduced rather than the flat
        # middle one every column would otherwise share. In flat mode
        # there's no elevation concept at all, so every column's guard
        # just sits at the same flat baseline.
        guard_ys = []
        for x_loc in range(TILE_SIZE):
            if mode == "stair":
                guard_ys.append(STAIR_BASE_Y - col_z0_delta.get(x_loc, 0))
            else:
                guard_ys.append(FLAT_Y)

        # Purely cosmetic backing row one step further north (z=-2), at
        # one flat level for the whole tile -- the average of this tile's
        # own per-column guard heights -- rather than following the
        # per-column stepping. It has no effect on map shading at all;
        # only the immediate z=-1 neighbor is read for that.
        avg_guard_y = round(sum(guard_ys) / len(guard_ys))

        for x_loc in range(TILE_SIZE):
            global_x = x_offset + x_loc
            placements.setdefault((global_x, guard_ys[x_loc], -1), NORTH_GUARD_BLOCK)
            placements.setdefault((global_x, avg_guard_y, -2), NORTH_GLASS_BACKING_BLOCK)

    # Seal every exposed face of every enderman-vulnerable block. The build
    # is a thin relief shell, not a solid fill -- a block can have open air
    # on any of its 6 sides, not just the top, wherever a neighboring
    # column sits at a different height (or there's simply nothing behind,
    # below, or beside it at all). A face only needs sealing if nothing is
    # already placed there; a real neighboring block (including another
    # vulnerable block) already blocks line of sight on that side.
    NEIGHBOR_OFFSETS = [
        (1, 0, 0), (-1, 0, 0),   # east / west
        (0, 1, 0), (0, -1, 0),   # up / down
        (0, 0, 1), (0, 0, -1),   # south / north
    ]
    for (vx, vy, vz) in vulnerable_positions:
        for dx, dy, dz in NEIGHBOR_OFFSETS:
            neighbor = (vx + dx, vy + dy, vz + dz)
            placements.setdefault(neighbor, ENDERMAN_CAP_BLOCK)

    schem = mcschematic.MCSchematic()
    for (x, y, z), block_id in placements.items():
        schem.setBlock((x, y, z), block_id)
    block_count = len(placements)

    if schem_name is None:
        schem_name = os.path.basename(os.path.normpath(output_dir))

    schem.save(output_dir, schem_name, mcschematic.Version.JE_1_20_1)

    print(f"\n✅ Wrote {block_count} blocks to "
          f"{os.path.join(output_dir, schem_name + '.schem')}")

    if unmapped:
        print("\n⚠️  These block names weren't in BLOCK_MAP and were placed as "
              "minecraft:stone -- add them to BLOCK_MAP and re-run to fix:")
        for name in sorted(unmapped):
            print(f"   - {name}")


def main():
    if len(sys.argv) > 1:
        output_dir = sys.argv[1]
    else:
        output_dir = input("Path to the map's output folder: ").strip().strip('"')

    if not os.path.isdir(output_dir):
        print(f"Not a folder: {output_dir}")
        return

    build_schem(output_dir)


if __name__ == "__main__":
    main()
