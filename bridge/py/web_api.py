"""
web_api.py

What the bridge web app calls into (from worker.js, running in Pyodide).
Takes and returns JSON strings. All real work is done by bridge_generator.py
and schem_writer.py -- the same files the Windows app uses.
"""

import json
import os

import bridge_generator as bg
from schem_writer import write_schem

WORK_DIR = "/app/work"
os.makedirs(WORK_DIR, exist_ok=True)

_last_grid = None   # the most recent bridge, kept until it's sent


def options():
    """Dropdown contents for the page."""
    return json.dumps({
        "colors": bg.CONCRETE_COLORS,
        "cables": list(bg.CABLE_MATERIALS),
        "sea_level": bg.SEA_LEVEL,
    })


def generate(params_json):
    """Build the bridge and return the preview data (no file is written yet)."""
    global _last_grid
    p = json.loads(params_json)
    cfg = bg.BridgeConfig(
        tuple(p["start1"]), tuple(p["start2"]), tuple(p["end1"]), tuple(p["end2"]),
        sea_arch=p["sea_arch"],
        suspension=p["suspension"],
        guard_rails=p["guard_rails"],
        tower_size=2 if p["tower_size"] == "2x2" else 1,
        concrete_color=p["color"],
        cable_block=bg.CABLE_MATERIALS[p["cable"]],
        floor_y=int(p["floor_y"]),
        over_sea=p["over_sea"],
    )
    grid, info = bg.generate_bridge(cfg)
    geo = bg.compute_geometry(cfg)
    _last_grid = grid
    return json.dumps({
        "summary": bg.summarize(info),
        "side": bg.side_view_rects(grid, geo),
        "top": bg.top_view_rects(grid, geo),
        "floor_y": cfg.floor_y,
        "over_sea": cfg.over_sea,
    })


def save(name):
    """Write the last generated bridge to WORK_DIR/name.schem."""
    if _last_grid is None:
        raise ValueError("Generate a bridge first.")
    origin, size = write_schem(_last_grid, WORK_DIR, name)
    return json.dumps({
        "path": os.path.join(WORK_DIR, name + ".schem"),
        "origin": origin,
        "size": size,
    })
