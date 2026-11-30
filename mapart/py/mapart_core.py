"""
mapart_core.py

The conversion half of main.py with the tkinter GUI removed, so it can run
anywhere Pillow runs -- including inside the iPhone web app (Pyodide).
Everything here is the same as main.py except two speed-ups that give
identical results:
  * average_color() reads a 1x1 cell with getpixel() instead of crop()
  * nearest-color lookups are cached per color (_matcher)

It also works on Windows: main.py could import its logic from here so both
versions share one copy of the code.
"""

import csv
import os
import sys
from collections import Counter
from PIL import Image, ImageDraw, ImageOps

from build_schem import build_schem
import frame as frame_mod

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# One level up from the code folder -- e.g. ".../Minecraft Map Art", the
# parent of ".../Minecraft Map Art/MC Map Art Code" where main.py lives.
# image.png is looked for here, and the outputs/ folder is created here.
# (palette files, backgrounds/ and frames/ stay anchored to SCRIPT_DIR.)
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)

DEFAULT_IMAGE_PATH = os.path.join(PROJECT_DIR, "image.png")
OUTPUTS_DIR = os.path.join(PROJECT_DIR, "outputs")
PALETTE_PATH = os.path.join(SCRIPT_DIR, "palette.csv")
STAIRCASE_PATH = os.path.join(SCRIPT_DIR, "paletteS.csv")

# Size (in screen pixels) of the image preview shown in the GUI.
PREVIEW_SIZE = 128

IMAGE_FILETYPES = [
    ("Image files", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
    ("All files", "*.*"),
]


def safe_filename(name):
    return "".join(c for c in name if c.isalnum() or c in (' ', '_', '-')).strip()


def format_block_count(count):
    q, r = divmod(count, 64)
    if q > 0 and r > 0:
        return f"{q} Stacks & {r} Blocks"
    if q > 0:
        return f"{q} Stacks"
    return f"{r} Blocks"


# ---------------------------------------------------------------------------
# Palette / color helpers (unchanged from the terminal version)
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_code):
    hex_code = hex_code.lstrip('#')
    return tuple(int(hex_code[i:i+2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    """Convert an (R,G,B) tuple into a hex string like '#aabbcc'."""
    return '#{:02x}{:02x}{:02x}'.format(*rgb)


def load_palette(palette_path):
    palette = []
    with open(palette_path, newline='') as csvfile:
        reader = csv.reader(csvfile)
        for row in reader:
            if len(row) != 2:
                continue
            hex_code, block_name = row
            try:
                rgb = hex_to_rgb(hex_code)
                palette.append((rgb, block_name))
            except ValueError:
                continue
    return palette


def load_staircase_palette(staircase_path):
    palette = []
    with open(staircase_path, newline='') as csvfile:
        reader = csv.reader(csvfile)
        for row in reader:
            if len(row) != 3:
                continue
            hex_code, block_name, elevation = row
            try:
                rgb = hex_to_rgb(hex_code)
                elevation = int(elevation)
                palette.append((block_name, rgb, elevation))
            except ValueError:
                continue
    return palette


def _color_distance(c1, c2):
    return sum((a - b) ** 2 for a, b in zip(c1, c2))


def closest_color(target_rgb, palette):
    return min(palette, key=lambda color: _color_distance(target_rgb, color[0]))


def closest_color_staircase(target_rgb, palette, elevation):
    best_match = min(palette, key=lambda color: _color_distance(target_rgb, color[1]))
    # Return: rgb, block_name, elevation_delta
    return best_match[1], best_match[0], best_match[2]


def _matcher(palette, rgb_index):
    """closest-color lookup with a per-color cache. Same answer as
    min(palette, key=distance) -- including which entry wins a tie -- but
    each distinct color is only searched once."""
    cache = {}
    entries = [(color[rgb_index][0], color[rgb_index][1], color[rgb_index][2], color)
               for color in palette]

    def match(target):
        hit = cache.get(target)
        if hit is None:
            r, g, b = target[0], target[1], target[2]
            best_d = None
            for pr, pg, pb, color in entries:
                d = (r - pr) * (r - pr) + (g - pg) * (g - pg) + (b - pb) * (b - pb)
                if best_d is None or d < best_d:  # strict "<": first entry wins ties, like min()
                    best_d, hit = d, color
            cache[target] = hit
        return hit
    return match


def average_color(image, x0, y0, cell_width, cell_height):
    if cell_width == 1 and cell_height == 1:
        return tuple(image.getpixel((x0, y0))[:3])  # a 1x1 cell's average is its pixel
    pixels = image.crop((x0, y0, x0 + cell_width, y0 + cell_height)).getdata()
    num_pixels = len(pixels)
    avg = tuple(sum(c[i] for c in pixels) // num_pixels for i in range(3))
    return avg


# ---------------------------------------------------------------------------
# Backgrounds
# ---------------------------------------------------------------------------

BACKGROUNDS_DIR = os.path.join(SCRIPT_DIR, "backgrounds")

# Display names in the background dropdown drop this suffix if present, so
# a file saved as "Stone_background.txt" (or similarly ending in
# "_background") shows up simply as "Stone" in the UI.
BACKGROUND_NAME_SUFFIX = "_background"

BACKGROUND_TILE_SIZE = 128
# Pictures this small or smaller (e.g. a 16x16 block texture) are repeated
# across the 128x128 background at 1 block per pixel. Larger pictures are
# scaled and cropped to fill it instead.
SMALL_TEXTURE_MAX = 64


def list_background_files():
    """Returns [(display_name, full_path), ...] for every background file
    found in the backgrounds/ folder next to this script."""
    if not os.path.isdir(BACKGROUNDS_DIR):
        return []
    results = []
    for fname in sorted(os.listdir(BACKGROUNDS_DIR)):
        if fname.lower().endswith((".txt", ".csv")):
            display = os.path.splitext(fname)[0]
            if display.lower().endswith(BACKGROUND_NAME_SUFFIX):
                display = display[:-len(BACKGROUND_NAME_SUFFIX)]
            results.append((display, os.path.join(BACKGROUNDS_DIR, fname)))
    return results


def background_file_path(name):
    return os.path.join(BACKGROUNDS_DIR, safe_filename(name) + BACKGROUND_NAME_SUFFIX + ".txt")


def load_background_grid(path):
    """
    Reads a saved 128x128 map file -- the exact same format this tool
    writes for a single tile (map_flat_R_C.txt or map_stair_R_C.txt) --
    and returns a dict mapping (x, y) -> (block_name, elev_delta).
    elev_delta is 0 for backgrounds saved from a flat (non-staircased) run.
    """
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Block Locations"):
            start = i + 2  # skip marker line + column header line
            break
    if start is None:
        return {}

    grid = {}
    for line in lines[start:]:
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3:
            x, y, block_name = parts
            grid[(int(x), int(y))] = (block_name, 0)
        elif len(parts) == 5:
            x, y, block_name, delta, _cumulative = parts
            grid[(int(x), int(y))] = (block_name, int(delta))
        # else: not a data row -- skip it
    return grid


def _flatten_alpha(image):
    """RGB copy of `image`, with any transparent areas shown as black."""
    if image.mode in ("RGBA", "LA", "P", "PA"):
        rgba = image.convert("RGBA")
        base = Image.new("RGB", rgba.size, (0, 0, 0))
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return image.convert("RGB")


def make_background_tile(image):
    """128x128 RGB tile from a block picture: small textures are repeated,
    larger pictures are scaled and cropped to fill."""
    image = _flatten_alpha(image)
    size = BACKGROUND_TILE_SIZE
    if image.width <= SMALL_TEXTURE_MAX and image.height <= SMALL_TEXTURE_MAX:
        tile = Image.new("RGB", (size, size))
        for y in range(0, size, image.height):
            for x in range(0, size, image.width):
                tile.paste(image, (x, y))
        return tile
    return ImageOps.fit(image, (size, size), Image.LANCZOS)


def create_background_file(image_path, name, staircase):
    """
    Converts a block picture into a background file in backgrounds/ (same
    format as a single map tile's .txt), plus a .png preview next to it.
    Returns the .txt path.
    """
    with Image.open(image_path) as im:
        tile = make_background_tile(im)

    size = BACKGROUND_TILE_SIZE
    preview = Image.new("RGB", (size, size))
    counts = Counter()
    lines = []
    cache = {}

    if staircase:
        pal = load_staircase_palette(STAIRCASE_PATH)
        header = "X,Y,Block_Name,Delta_Elevation, Cumulative_Elevation"
        for x in range(size):
            cumulative = 0
            for y in range(size):
                c = tile.getpixel((x, y))
                if c not in cache:
                    cache[c] = min(pal, key=lambda e: _color_distance(c, e[1]))
                block_name, rgb, delta = cache[c]
                cumulative += delta
                lines.append(f"{x},{y},{block_name},{delta},{cumulative}")
                counts[block_name] += 1
                preview.putpixel((x, y), rgb)
    else:
        pal = load_palette(PALETTE_PATH)
        header = "X, Y, Block Name"
        for x in range(size):
            for y in range(size):
                c = tile.getpixel((x, y))
                if c not in cache:
                    cache[c] = closest_color(c, pal)
                rgb, block_name = cache[c]
                lines.append(f"{x},{y},{block_name}")
                counts[block_name] += 1
                preview.putpixel((x, y), rgb)

    os.makedirs(BACKGROUNDS_DIR, exist_ok=True)
    txt_path = background_file_path(name)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("MAP 1 of 1\n")
        f.write("Block Usage Summary\n")
        for block, count in counts.items():
            f.write(f"{block}: {format_block_count(count)}\n")
        f.write(f"\nTotal Blocks: {sum(counts.values())}\n")
        f.write("Block Locations:\n")
        f.write(header + "\n")
        for line in lines:
            f.write(line + "\n")

    preview.resize((size * 4, size * 4), Image.NEAREST).save(os.path.splitext(txt_path)[0] + ".png")
    return txt_path


def _rects_overlap(ax0, ay0, ax1, ay1, bx0, by0, bx1, by1):
    """True if the two axis-aligned rectangles share any area."""
    return not (ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0)


# ---------------------------------------------------------------------------
# Grid generation
# ---------------------------------------------------------------------------

def fit_image_rect(image_size, total_width, total_height):
    """Where an image of `image_size` lands when fitted (aspect ratio kept)
    and centered on a total_width x total_height canvas: (x0, y0, x1, y1)."""
    iw, ih = image_size
    img_ratio = iw / ih
    grid_ratio = total_width / total_height
    if img_ratio > grid_ratio:
        new_width = total_width
        new_height = max(1, int(total_width / img_ratio))
    else:
        new_height = total_height
        new_width = max(1, int(total_height * img_ratio))
    x0 = (total_width - new_width) // 2
    y0 = (total_height - new_height) // 2
    return x0, y0, x0 + new_width, y0 + new_height


def _prepare_canvas(image_path, total_width, total_height):
    """Black canvas with the photo fitted and centered on it. Returns
    (canvas, photo_rect). With image_path None (background-only mode) the
    canvas is all black and photo_rect is empty."""
    canvas = Image.new("RGB", (total_width, total_height), (0, 0, 0))
    if image_path is None:
        return canvas, (0, 0, 0, 0)
    image = Image.open(image_path).convert('RGB')
    x0, y0, x1, y1 = fit_image_rect(image.size, total_width, total_height)
    canvas.paste(image.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))
    return canvas, (x0, y0, x1, y1)


def gen_block_grid(image_path, palette_path, cols=1, rows=1, grid_size=128,
                   background_grid=None, frame_overlay=None):
    """
    Generate a 2-D list of (hex_color, block_name) entries.

    background_grid: optional dict mapping (local_x, local_y) -> (block_name,
    elev_delta), as returned by load_background_grid(). Any cell that falls
    entirely in the letterboxed / pillarboxed border (outside the resized
    photo) is filled from this saved 128x128 pattern -- sampled at
    (global_x % grid_size, global_y % grid_size) so it repeats per map tile
    -- instead of whichever palette color happens to be nearest to black.

    frame_overlay: optional RGBA image the size of the whole map (from
    frame.build_frame_overlay). Wherever it's opaque, the frame's color
    wins over the photo and background; wherever it's transparent ("air"),
    the photo/background shows through.

    image_path: pass None for "background-only" mode -- there is no source
    photo at all, so the entire canvas is treated as border and filled
    purely from background_grid (which must be provided in that case).
    """
    total_width = cols * grid_size
    total_height = rows * grid_size

    canvas, (img_x0, img_y0, img_x1, img_y1) = _prepare_canvas(image_path, total_width, total_height)
    frame_px = frame_overlay.load() if frame_overlay is not None else None

    # Split canvas into small cells
    cell_width = total_width // (cols * grid_size)
    cell_height = total_height // (rows * grid_size)

    palette = load_palette(palette_path)
    match = _matcher(palette, 0)
    palette_rgb_by_name = {name: rgb for rgb, name in palette}
    block_grid = []

    for y in range(rows * grid_size):
        row_list = []
        for x in range(cols * grid_size):
            x0 = x * cell_width
            y0 = y * cell_height
            x1 = x0 + cell_width
            y1 = y0 + cell_height

            frame_color = None
            if frame_px is not None:
                fr, fg, fb, fa = frame_px[x0, y0]
                if fa >= frame_mod.ALPHA_CUTOFF:
                    frame_color = (fr, fg, fb)

            bg_entry = None
            if frame_color is None and background_grid is not None and not _rects_overlap(
                x0, y0, x1, y1, img_x0, img_y0, img_x1, img_y1
            ):
                bg_entry = background_grid.get((x % grid_size, y % grid_size))

            if frame_color is not None:
                rgb, block_name = match(frame_color)
            elif bg_entry is not None and bg_entry[0] in palette_rgb_by_name:
                block_name = bg_entry[0]
                rgb = palette_rgb_by_name[block_name]
            else:
                avg_color = average_color(canvas, x0, y0, cell_width, cell_height)
                rgb, block_name = match(avg_color)

            hex_color = rgb_to_hex(rgb)
            row_list.append((hex_color, block_name))
        block_grid.append(row_list)

    return block_grid


def gen_staircase_grid(image_path, staircase_path, cols=1, rows=1, grid_size=128,
                       background_grid=None, frame_overlay=None):
    """
    Generate a 2-D list of (hex_color, block_name, elevation) using the
    staircase palette. background_grid and frame_overlay work the same way
    as in gen_block_grid. background_grid's stored elev_delta is reused
    directly (0 if the background file was saved from a flat run).

    image_path: pass None for "background-only" mode (see gen_block_grid).
    """
    total_width = cols * grid_size
    total_height = rows * grid_size

    canvas, (img_x0, img_y0, img_x1, img_y1) = _prepare_canvas(image_path, total_width, total_height)
    frame_px = frame_overlay.load() if frame_overlay is not None else None

    # Cell size for downsampling
    cell_width = total_width // (cols * grid_size)
    cell_height = total_height // (rows * grid_size)

    staircase_palette = load_staircase_palette(staircase_path)  # (block_name, rgb, elevation)
    match = _matcher(staircase_palette, 1)
    stair_rgb_by_key = {(name, elevation): rgb for name, rgb, elevation in staircase_palette}

    block_grid = []
    for y in range(rows * grid_size):
        row_list = []
        for x in range(cols * grid_size):
            x0 = x * cell_width
            y0 = y * cell_height
            x1 = x0 + cell_width
            y1 = y0 + cell_height

            frame_color = None
            if frame_px is not None:
                fr, fg, fb, fa = frame_px[x0, y0]
                if fa >= frame_mod.ALPHA_CUTOFF:
                    frame_color = (fr, fg, fb)

            bg_entry = None
            if frame_color is None and background_grid is not None and not _rects_overlap(
                x0, y0, x1, y1, img_x0, img_y0, img_x1, img_y1
            ):
                bg_entry = background_grid.get((x % grid_size, y % grid_size))

            if bg_entry is not None and (bg_entry[0], bg_entry[1]) in stair_rgb_by_key:
                block_name, elevation = bg_entry
                rgb = stair_rgb_by_key[(block_name, elevation)]
                row_list.append((rgb_to_hex(rgb), block_name, elevation))
                continue

            target = frame_color if frame_color is not None else \
                average_color(canvas, x0, y0, cell_width, cell_height)
            best = match(target)
            block_name, rgb, elevation = best
            row_list.append((rgb_to_hex(rgb), block_name, elevation))
        block_grid.append(row_list)

    return block_grid


# ---------------------------------------------------------------------------
# Conversion pipelines
# ---------------------------------------------------------------------------

def convert_image_to_blocks(image_path, palette_path, grid_size=128, cols=1, rows=1,
                             output_dir=".", background_grid=None, frame_overlay=None,
                             save_full_preview=True, log=print, tiles=None):
    # tiles: optional list; each tile's block data is appended to it as
    # ("flat", row, col, entries) for build_schem(..., tiles=tiles).
    block_grid = gen_block_grid(image_path, palette_path, cols, rows, grid_size,
                                background_grid, frame_overlay)

    block_counts = Counter()
    output_img = Image.new('RGB', (cols * grid_size, rows * grid_size))
    draw = ImageDraw.Draw(output_img)

    for y in range(rows * grid_size):
        for x in range(cols * grid_size):
            hex_color, block_name = block_grid[y][x]
            rgb = hex_to_rgb(hex_color)
            block_counts[block_name] += 1
            draw.point((x, y), fill=rgb)

    tile_size = grid_size
    map_index = 1

    for row in range(rows):
        for col in range(cols):
            x0 = col * tile_size
            y0 = row * tile_size
            x1 = x0 + tile_size
            y1 = y0 + tile_size

            # Per-tile PNG output -- turned off for the web app (only the full
            # preview PNG is kept):
            # tile_img = output_img.crop((x0, y0, x1, y1))
            # tile_img = tile_img.resize((tile_size * 4, tile_size * 4), resample=Image.NEAREST)
            # tile_img.save(os.path.join(output_dir, f"map_flat_{row}_{col}.png"))

            tile_block_locations = []
            tile_block_counts = Counter()

            for xx in range(x0, x1):
                for yy in range(y0, y1):
                    block_name = block_grid[yy][xx][1]
                    tile_block_locations.append((xx - x0, yy - y0, block_name))
                    tile_block_counts[block_name] += 1

            # Per-tile .txt output -- turned off for the web app. The same
            # data goes to build_schem in memory instead (tiles list).
            # with open(os.path.join(output_dir, f"map_flat_{row}_{col}.txt"), 'w') as f:
            #     f.write(f"MAP {map_index} of {cols * rows}\n")
            #     f.write("Block Usage Summary\n")
            #     tile_total_blocks = 0
            #     for block, count in tile_block_counts.items():
            #         f.write(f"{block}: {format_block_count(count)}\n")
            #         tile_total_blocks += count
            #
            #     f.write(f"\nTotal Blocks: {tile_total_blocks}\n")
            #     f.write("Block Locations:\nX, Y, Block Name\n")
            #     for x_loc, y_loc, block in tile_block_locations:
            #         f.write(f"{x_loc},{y_loc},{block}\n")
            if tiles is not None:
                tiles.append(("flat", row, col,
                              [(x_loc, y_loc, block, None, None)
                               for x_loc, y_loc, block in tile_block_locations]))

            map_index += 1

    if save_full_preview:
        output_img_big = output_img.resize((cols * grid_size * 4, rows * grid_size * 4), resample=Image.NEAREST)
        output_img_big.save(os.path.join(output_dir, "map_flat_full.png"))

    return block_counts, block_grid


def apply_staircase(image_path, staircase_path, palette_path, block_grid=None, cols=1, rows=1,
                     grid_size=128, output_dir=".", background_grid=None, frame_overlay=None,
                     save_full_preview=True, log=print, tiles=None):
    # tiles: optional list; each tile's block data is appended to it as
    # ("stair", row, col, entries) for build_schem(..., tiles=tiles).
    stair_grid = gen_staircase_grid(image_path, staircase_path, cols, rows, grid_size,
                                    background_grid, frame_overlay)

    tile_size = grid_size
    full_image = Image.new("RGB", (cols * tile_size, rows * tile_size))

    for r in range(rows):
        for c in range(cols):
            map_index = r * cols + c + 1
            log(f"Generating staircased map {map_index} of {rows*cols}...")

            stair_image = Image.new("RGB", (tile_size, tile_size))
            output_lines = []
            entries = []
            block_counts = {}
            total_blocks = 0

            for x in range(tile_size):
                # Elevation restarts at 0 for every column of every map, so
                # each map's staircase stays within the world's height limit.
                curr_elev = 0
                for y in range(tile_size):
                    global_x = c * tile_size + x
                    global_y = r * tile_size + y

                    hex_color, block_name, elev_delta = stair_grid[global_y][global_x]

                    block_counts[block_name] = block_counts.get(block_name, 0) + 1
                    total_blocks += 1

                    curr_elev += int(elev_delta)

                    output_lines.append(f"{x},{y},{block_name},{elev_delta},{curr_elev}")
                    entries.append((x, y, block_name, int(elev_delta), curr_elev))

                    r_val, g_val, b_val = hex_to_rgb(hex_color)
                    stair_image.putpixel((x, y), (r_val, g_val, b_val))

            full_image.paste(stair_image, (c * tile_size, r * tile_size))

            # Per-tile PNG and .txt output -- turned off for the web app (only
            # the full preview PNG is kept; the block data goes to build_schem
            # in memory via the tiles list):
            # img_filename = os.path.join(output_dir, f"map_stair_{r}_{c}.png")
            # stair_image_full = stair_image.resize((tile_size * 4, tile_size * 4), resample=Image.NEAREST)
            # stair_image_full.save(img_filename)
            #
            # txt_filename = os.path.join(output_dir, f"map_stair_{r}_{c}.txt")
            # with open(txt_filename, "w") as f:
            #     f.write(f"MAP {map_index} of {rows*cols}\n")
            #     f.write("Block Usage Summary\n")
            #     for block, count in block_counts.items():
            #         f.write(f"{block}: {format_block_count(count)}\n")
            #     f.write(f"\nTotal Blocks: {total_blocks}\n")
            #     f.write("Block Locations:\n")
            #     f.write("X,Y,Block_Name,Delta_Elevation, Cumulative_Elevation\n")
            #     for line in output_lines:
            #         f.write(line + "\n")
            if tiles is not None:
                tiles.append(("stair", r, c, entries))

    if save_full_preview:
        full_image_big = full_image.resize((cols * tile_size * 4, rows * tile_size * 4), resample=Image.NEAREST)
        full_image_big.save(os.path.join(output_dir, "map_stair_full.png"))

    log("Staircasing complete!")


def make_output_dir(map_name, mode, cols, rows):
    out_dir = os.path.join(OUTPUTS_DIR, f"{safe_filename(map_name)}_{mode}_{cols}x{rows}")
    os.makedirs(out_dir, exist_ok=True)
    return out_dir


# ---------------------------------------------------------------------------
# Pipeline entry point used by the GUI (no input()/print() dependence)
# ---------------------------------------------------------------------------

def run_pipeline(params, log=print):
    """
    params: {
        'map_name': str,
        'cols': int, 'rows': int,
        'staircase': bool,
        'schematic': bool,
        'full_preview': bool,
        'background_enabled': bool,
        'background_file_path': str or None,
        'background_only': bool,  # True: no image -- fill 100% from background_grid
        'image_path': str or None,  # the image picked in the GUI (falls back to image.png)
        'frame_name': str or None,  # a saved frame from frames/, or None for no frame
    }
    Returns the output directory path.
    """
    image_path = params.get('image_path') or DEFAULT_IMAGE_PATH

    map_name = params['map_name']
    cols = params['cols']
    rows = params['rows']
    staircase = params['staircase']
    schematic = params['schematic']
    full_preview = params['full_preview']
    background_only = params.get('background_only', False)
    frame_name = params.get('frame_name')

    background_grid = None
    if params.get('background_enabled') and params.get('background_file_path'):
        bg_path = params['background_file_path']
        background_grid = load_background_grid(bg_path)
        if not background_grid:
            log(f"Warning: couldn't read any block data from {bg_path} -- background fill skipped.")
            background_grid = None

    if background_only:
        log("No image selected -- generating a map from the background block only.")
        image_path = None
    else:
        log(f"Image: {image_path}")

    # The frame goes around the outer edge of the whole map -- covering any
    # black bars -- unless a custom background is in use. Then it wraps the
    # photo instead (the photo keeps its full size, and the frame keeps its
    # thickness): on each side with background next to the photo, the frame
    # is pushed out onto the background so its inner edge meets the photo's
    # edge; on sides where the photo reaches the map's edge, the frame stops
    # at the map's edge and sits over the photo.
    tiles = []  # per-tile block data for the .schem (instead of .txt files)

    frame_overlay = None
    if frame_name:
        pieces = frame_mod.load_frame(frame_name)
        total_w, total_h = cols * 128, rows * 128
        if image_path is not None and background_grid is not None:
            with Image.open(image_path) as im:
                photo_rect = fit_image_rect(im.size, total_w, total_h)
            rect = frame_mod.rect_around(photo_rect, frame_mod.frame_thickness(pieces),
                                         (total_w, total_h))
            log(f"Frame '{frame_name}': around the photo, pushed onto the background")
        else:
            rect = (0, 0, total_w, total_h)
            log(f"Frame '{frame_name}': around the outer edge of the map")
        frame_overlay = frame_mod.build_frame_overlay(pieces, (total_w, total_h), rect)

    if staircase:
        output_dir = make_output_dir(map_name, "stair", cols, rows)
        log(f"Output folder: {output_dir}")
        log("Running Staircase Method...")

        block_grid = gen_block_grid(image_path, PALETTE_PATH, cols=cols, rows=rows,
                                    background_grid=background_grid, frame_overlay=frame_overlay)

        block_counts = Counter()
        for row in block_grid:
            for _, block_name in row:
                block_counts[block_name] += 1

        apply_staircase(image_path, STAIRCASE_PATH, PALETTE_PATH, block_grid=block_grid,
                        cols=cols, rows=rows, output_dir=output_dir,
                        background_grid=background_grid, frame_overlay=frame_overlay,
                        save_full_preview=full_preview, log=log, tiles=tiles)
        log("Staircase conversion complete!")
    else:
        output_dir = make_output_dir(map_name, "flat", cols, rows)
        log(f"Output folder: {output_dir}")
        log("Running Flat Conversion Method...")

        block_counts, block_grid = convert_image_to_blocks(
            image_path, PALETTE_PATH, cols=cols, rows=rows, output_dir=output_dir,
            background_grid=background_grid, frame_overlay=frame_overlay,
            save_full_preview=full_preview, log=log, tiles=tiles)

    log("--- Block Usage Summary ---")
    total_blocks = 0
    for block, count in block_counts.items():
        log(f"{block}: {format_block_count(count)}")
        total_blocks += count

    expected_total = 128 * 128 * cols * rows
    log(f"Total blocks placed: {total_blocks}")
    if total_blocks == expected_total:
        log(f"Sanity check passed: correct number of blocks ({expected_total}).")
    else:
        log(f"Sanity check failed: expected {expected_total} blocks but got {total_blocks}")

    if schematic:
        log("Generating schematic file...")
        build_schem(output_dir, tiles=tiles)

    log("Conversion complete!")
    return output_dir
