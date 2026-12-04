"""
schem_writer.py

Same approach as the Map Art Generator's build_schem.py: collect every
block in a {(x, y, z): block_id} dict first, then hand it to mcschematic.
Java block ids are used; Amulet translates them for Bedrock on paste.

Works with both:
  * the real package on Windows   (pip install mcschematic)
  * the web app's mcschematic.py stand-in (runs in the browser)
"""

import re

import mcschematic

# None = use the newest release version mcschematic knows.
# Set e.g. mcschematic.Version.JE_1_20_1 to force a specific one.
SCHEM_VERSION = None

_RELEASE = re.compile(r"JE_1_\d+(_\d+)?")


def newest_release_version():
    versions = mcschematic.Version
    try:
        # Real package: an Enum listed newest-first; skip snapshots/pre-releases.
        for version in versions:
            if _RELEASE.fullmatch(version.name):
                return version
    except TypeError:
        # Web stand-in: a plain class of data-version numbers - take the highest.
        releases = [getattr(versions, n) for n in vars(versions) if _RELEASE.fullmatch(n)]
        if releases:
            return max(releases)
    return versions.JE_1_20_1


def write_schem(blocks, folder, name):
    """
    Write `blocks` ({(x, y, z): "minecraft:id[state]"}, world coordinates)
    to folder/name.schem. Returns (min corner, (width, height, length)).
    """
    if not blocks:
        raise ValueError("No blocks to write.")

    schem = mcschematic.MCSchematic()
    for pos, block_id in blocks.items():
        schem.setBlock(pos, block_id)
    schem.save(folder, name, SCHEM_VERSION or newest_release_version())

    xs, ys, zs = zip(*blocks)
    origin = (min(xs), min(ys), min(zs))
    size = (max(xs) - origin[0] + 1, max(ys) - origin[1] + 1, max(zs) - origin[2] + 1)
    return origin, size
