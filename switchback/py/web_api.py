"""
web_api.py (switchback)

What the switchback web app calls into (from worker.js, running in Pyodide).
The real work is done by switchback_generator.py, which shares
road_generator.py (from ../road/py/) and bridge_generator.py /
schem_writer.py / mcschematic.py (from ../bridge/py/) with the other apps.
"""

import json
import os

import switchback_generator as sg
from schem_writer import write_schem

WORK_DIR = "/app/work"
os.makedirs(WORK_DIR, exist_ok=True)

_last_grid = None


def options():
    return json.dumps({"bars": list(sg.BAR_MATERIALS), "width": sg.DEFAULT_WIDTH,
                       "grade": sg.DEFAULT_GRADE, "max_hairpins": sg.MAX_HAIRPINS})


def generate(params_json):
    """Build the switchback and return the preview data (no file is written yet)."""
    global _last_grid
    p = json.loads(params_json)
    cfg = sg.SwitchbackConfig(
        tuple(p["start_a"]), tuple(p["start_b"]), tuple(p["end_a"]), tuple(p["end_b"]),
        width=p["width"],
        max_grade=p["max_grade"],
        hairpin_radius=p.get("hairpin_radius"),
        hairpins=p.get("hairpins"),
        first_turn=p["first_turn"],
        guard_rails=p["guard_rails"],
        rail_block=sg.BAR_MATERIALS[p["bars"]],
    )
    grid, info = sg.generate_switchback(cfg)
    _last_grid = grid
    return json.dumps({
        "summary": sg.summarize_switchback(info),
        "plan": sg.plan_rects(grid),
        "heights": sg.height_rects(grid),
        "profile": sg.profile_rects(info),
    })


def save(name):
    if _last_grid is None:
        raise ValueError("Generate a switchback first.")
    origin, size = write_schem(_last_grid, WORK_DIR, name)
    return json.dumps({"path": os.path.join(WORK_DIR, name + ".schem"),
                       "origin": origin, "size": size})
