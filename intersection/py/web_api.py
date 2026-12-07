"""
web_api.py (intersection)

What the intersection web app calls into (from worker.js, running in Pyodide).
The real work is done by intersection_generator.py, which shares
road_generator.py (from ../road/py/) and bridge_generator.py /
schem_writer.py / mcschematic.py (from ../bridge/py/) with the other apps.
"""

import json
import os

import intersection_generator as ig
from schem_writer import write_schem

WORK_DIR = "/app/work"
os.makedirs(WORK_DIR, exist_ok=True)

_last_grid = None


def options():
    return json.dumps({"min_roads": ig.MIN_ROADS, "max_roads": ig.MAX_ROADS})


def generate(params_json):
    """Build the junction and return the preview data (no file is written yet)."""
    global _last_grid
    p = json.loads(params_json)
    cfg = ig.IntersectionConfig(
        [(tuple(a), tuple(b)) for a, b in p["roads"]],
        roundabout=p["roundabout"],
        radius=p.get("radius"),
        corner_radius=p.get("corner_radius"),
    )
    grid, info = ig.generate_intersection(cfg)
    _last_grid = grid
    return json.dumps({
        "summary": ig.summarize_intersection(info),
        "plan": ig.plan_rects(grid),
        "heights": ig.height_rects(grid, info),
    })


def save(name):
    if _last_grid is None:
        raise ValueError("Generate an intersection first.")
    origin, size = write_schem(_last_grid, WORK_DIR, name)
    return json.dumps({"path": os.path.join(WORK_DIR, name + ".schem"),
                       "origin": origin, "size": size})
