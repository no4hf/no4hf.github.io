"""
web_api.py

What the web app calls into. Each function takes/returns plain JSON-able
values; files are passed through the in-browser filesystem (paths under
/app), which lives in memory only -- nothing is kept on the device.

Backgrounds and frames come from the GitHub repo: worker.js downloads the
ones in use into backgrounds/ and frames/ before calling in here. All real
work is done by mapart_core.py and frame.py -- the same code the Windows
app uses.
"""

import json
import os
import shutil

from PIL import Image

import mapart_core as core
import frame as frame_mod

WORK_DIR = os.path.join(core.PROJECT_DIR, "work")
os.makedirs(WORK_DIR, exist_ok=True)

_flat_rgb = {name: rgb for rgb, name in core.load_palette(core.PALETTE_PATH)}
_stair_rgb = {(name, elev): rgb for name, rgb, elev in core.load_staircase_palette(core.STAIRCASE_PATH)}
_source_cache = {}   # image path -> downscaled copy for previews
_bg_tile_cache = {}


def _png_path(img, name):
    path = os.path.join(WORK_DIR, name)
    img.save(path, "PNG")
    return path


def _bg_path(display_name):
    return dict(core.list_background_files()).get(display_name)


def background_tile(display_name, staircase):
    """128x128 picture of a background's block colors (same as the
    Windows app's preview)."""
    path = _bg_path(display_name)
    if not path:
        return None
    key = (path, os.path.getmtime(path), bool(staircase))
    if key not in _bg_tile_cache:
        tile = None
        grid = core.load_background_grid(path)
        if grid:
            tile = Image.new("RGBA", (128, 128), (0, 0, 0, 255))
            px = tile.load()
            for (x, y), (block_name, delta) in grid.items():
                if not (0 <= x < 128 and 0 <= y < 128):
                    continue
                rgb = _stair_rgb.get((block_name, delta)) if staircase else None
                rgb = rgb or _flat_rgb.get(block_name) or (0, 0, 0)
                px[x, y] = (*rgb, 255)
        _bg_tile_cache[key] = tile
    return _bg_tile_cache[key]


def thumbnail(kind, name):
    """PNG path of a small picture for the library list."""
    if kind == "background":
        tile = background_tile(name, False)
        if tile is None:
            return ""
        return _png_path(tile.resize((256, 256), Image.NEAREST), "thumb.png")
    prev = os.path.join(frame_mod.frame_folder(name), frame_mod.PREVIEW_FILE)
    if not os.path.isfile(prev):
        return ""
    with Image.open(prev) as im:
        checker = Image.new("RGBA", im.size, (60, 60, 60, 255))
        checker.alpha_composite(im.convert("RGBA"))
        return _png_path(checker.resize((256, 256), Image.NEAREST), "thumb.png")


def create_background(image_path, name, staircase):
    """Makes the background exactly like the Windows app does. Returns the
    paths of its .txt and preview .png, for uploading to GitHub."""
    txt = core.create_background_file(image_path, core.safe_filename(name), bool(staircase))
    return json.dumps({"txt": txt, "png": os.path.splitext(txt)[0] + ".png"})


def _source_img(path):
    if path not in _source_cache:
        with Image.open(path) as im:
            img = im.convert("RGB")
        img.thumbnail((1024, 1024), Image.LANCZOS)
        _source_cache.clear()
        _source_cache[path] = img
    return _source_cache[path]


def preview(opts_json):
    """Mock-up of the finished map, same rules as the Windows preview."""
    o = json.loads(opts_json)
    cols = min(5, max(1, int(o["cols"])))
    rows = min(5, max(1, int(o["rows"])))
    total_w, total_h = cols * 128, rows * 128
    canvas = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 255))

    bg_tile = background_tile(o["background"], o["staircase"]) if o.get("background") else None
    if bg_tile is not None:
        for ty in range(0, total_h, 128):
            for tx in range(0, total_w, 128):
                canvas.paste(bg_tile, (tx, ty))

    photo_rect = None
    if o.get("image_path"):
        src = _source_img(o["image_path"])
        x0, y0, x1, y1 = photo_rect = core.fit_image_rect(src.size, total_w, total_h)
        canvas.paste(src.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))

    if o.get("frame"):
        pieces = frame_mod.load_frame(o["frame"])
        rect = (0, 0, total_w, total_h)
        if photo_rect is not None and bg_tile is not None:
            rect = frame_mod.rect_around(photo_rect, frame_mod.frame_thickness(pieces),
                                         (total_w, total_h))
        canvas.alpha_composite(frame_mod.build_frame_overlay(pieces, (total_w, total_h), rect))

    size = 512
    scale = size / max(total_w, total_h)
    small = canvas.resize((max(1, round(total_w * scale)), max(1, round(total_h * scale))),
                          Image.LANCZOS)
    return _png_path(small, "preview.png")


def run(params_json, log):
    p = json.loads(params_json)
    background_file_path = _bg_path(p["background"]) if p.get("background") else None
    params = {
        "map_name": core.safe_filename(p["map_name"]),
        "cols": int(p["cols"]),
        "rows": int(p["rows"]),
        "staircase": bool(p["staircase"]),
        "schematic": True,      # the .schem is what gets emailed
        "full_preview": True,   # the full PNG is what gets saved to Photos
        "background_enabled": background_file_path is not None,
        "background_file_path": background_file_path,
        "background_only": p.get("image_path") is None,
        "image_path": p.get("image_path"),
        "frame_name": p.get("frame") or None,
    }
    shutil.rmtree(core.OUTPUTS_DIR, ignore_errors=True)  # only the latest run is kept, in memory
    out_dir = core.run_pipeline(params, log=log)

    base = os.path.basename(os.path.normpath(out_dir))
    mode = "stair" if params["staircase"] else "flat"
    return json.dumps({
        "schem": os.path.join(out_dir, base + ".schem"),
        "png": os.path.join(out_dir, f"map_{mode}_full.png"),
        "name": base,
    })
