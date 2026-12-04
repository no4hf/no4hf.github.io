"""
web_api.py (road)

What the road web app calls into (from worker.js, running in Pyodide).
The real work is done by road_generator.py, which shares
bridge_generator.py / schem_writer.py / mcschematic.py with the bridge app
(worker.js loads those from ../bridge/py/).
"""

import json
import os

import road_generator as rg
from schem_writer import write_schem

WORK_DIR = "/app/work"
os.makedirs(WORK_DIR, exist_ok=True)

_last_grid = None


def options():
    return json.dumps({"bars": list(rg.BAR_MATERIALS)})


def generate(params_json):
    """Build the road and return the preview data (no file is written yet)."""
    global _last_grid
    p = json.loads(params_json)
    cfg = rg.RoadConfig(
        tuple(p["start1"]), tuple(p["start2"]), tuple(p["end1"]), tuple(p["end2"]),
        guard_rails=p["guard_rails"],
        rail_block=rg.BAR_MATERIALS[p["bars"]],
        flip_end=p["flip_end"],
    )
    grid, info = rg.generate_road(cfg)
    _last_grid = grid
    return json.dumps({
        "summary": rg.summarize_road(info),
        "plan": rg.plan_rects(grid),
        "profile": rg.profile_rects(info),
    })


def save(name):
    if _last_grid is None:
        raise ValueError("Generate a road first.")
    origin, size = write_schem(_last_grid, WORK_DIR, name)
    return json.dumps({"path": os.path.join(WORK_DIR, name + ".schem"),
                       "origin": origin, "size": size})
