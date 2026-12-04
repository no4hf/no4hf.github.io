"""
mcschematic.py  (web-app stand-in, copied from mapart/py)

A tiny, dependency-free replacement for the parts of the `mcschematic`
package that build_schem.py uses:

    schem = MCSchematic()
    schem.setBlock((x, y, z), "minecraft:stone")
    schem.save(folder, name, Version.JE_1_20_1)

The real package can't be installed in the browser's Python (Pyodide), so
this writes the same Sponge Schematic v2 file it does -- gzipped NBT with
the same tags, palette order and block layout -- using only the standard
library. Amulet reads it the same way.
"""

import gzip
import os
import struct


class Version:
    JE_1_20_1 = 3465   # Minecraft Java 1.20.1 data version
    JE_1_21_10 = 4556  # Java 1.21.10 (has copper bars). Add newer versions here as needed --
                       # schem_writer.py picks the highest number in this class.


# ---------------------------------------------------------------------------
# Minimal NBT writer
# ---------------------------------------------------------------------------
TAG_END, TAG_SHORT, TAG_INT, TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND = 0, 2, 3, 7, 8, 9, 10


class Short(int):
    pass


class ByteArray(bytes):
    pass


def _name(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _tag_type(value):
    if isinstance(value, Short):
        return TAG_SHORT
    if isinstance(value, bool):
        raise TypeError("bool not supported")
    if isinstance(value, int):
        return TAG_INT
    if isinstance(value, (ByteArray, bytearray)):
        return TAG_BYTE_ARRAY
    if isinstance(value, str):
        return TAG_STRING
    if isinstance(value, list):
        return TAG_LIST
    if isinstance(value, dict):
        return TAG_COMPOUND
    raise TypeError(f"Can't write {type(value)} as NBT")


def _payload(value, out):
    t = _tag_type(value)
    if t == TAG_SHORT:
        out += struct.pack(">h", value)
    elif t == TAG_INT:
        out += struct.pack(">i", value)
    elif t == TAG_BYTE_ARRAY:
        out += struct.pack(">i", len(value))
        out += value
    elif t == TAG_STRING:
        out += _name(value)
    elif t == TAG_LIST:
        elem_type = _tag_type(value[0]) if value else TAG_END
        out += struct.pack(">bi", elem_type, len(value))
        for v in value:
            _payload(v, out)
    elif t == TAG_COMPOUND:
        for k, v in value.items():
            out += struct.pack(">b", _tag_type(v))
            out += _name(k)
            _payload(v, out)
        out += b"\x00"


def write_nbt_file(path, root_name, root):
    out = bytearray()
    out += struct.pack(">b", TAG_COMPOUND)
    out += _name(root_name)
    _payload(root, out)
    with open(path, "wb") as f:
        f.write(gzip.compress(bytes(out), compresslevel=6))


def _varint(n):
    b = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            b.append(byte | 0x80)
        else:
            b.append(byte)
            return bytes(b)


# ---------------------------------------------------------------------------
# The MCSchematic subset build_schem.py needs
# ---------------------------------------------------------------------------
class MCSchematic:
    def __init__(self):
        self._palette = {"minecraft:air": 0}  # ids handed out in first-seen order
        self._blocks = {}                    # (x, y, z) -> palette id

    def setBlock(self, position, block_id):
        pid = self._palette.get(block_id)
        if pid is None:
            pid = self._palette[block_id] = len(self._palette)
        self._blocks[tuple(position)] = pid

    def save(self, output_folder, schem_name, version):
        version = getattr(version, "value", version)
        if self._blocks:
            xs, ys, zs = zip(*self._blocks)
            min_x, min_y, min_z = min(xs), min(ys), min(zs)
            width = max(xs) - min_x + 1
            height = max(ys) - min_y + 1
            length = max(zs) - min_z + 1
        else:
            min_x = min_y = min_z = 0
            width = height = length = 1

        area = width * length
        if len(self._palette) <= 128:
            # Every palette id fits in one varint byte: one byte per block,
            # air (0) everywhere nothing was placed.
            data = bytearray(width * height * length)
            for (x, y, z), pid in self._blocks.items():
                data[(y - min_y) * area + (z - min_z) * width + (x - min_x)] = pid
        else:
            enc = {pid: _varint(pid) for pid in self._palette.values()}
            air = enc[0]
            data = bytearray()
            blocks = self._blocks
            for y in range(height):
                for z in range(length):
                    for x in range(width):
                        pid = blocks.get((x + min_x, y + min_y, z + min_z))
                        data += air if pid is None else enc[pid]

        root = {
            "Version": 2,
            "DataVersion": int(version),
            "Metadata": {
                "WEOffsetX": min_x,
                "WEOffsetY": min_y,
                "WEOffsetZ": min_z,
                "MCSchematicMetadata": {
                    "Generated": "Generated by Noah's Apps web app "
                                 "(MCSchematic-compatible writer).",
                },
            },
            "Height": Short(height),
            "Length": Short(length),
            "Width": Short(width),
            "PaletteMax": len(self._palette),
            "Palette": dict(self._palette),
            "BlockData": ByteArray(data),
            "BlockEntities": [],
        }
        path = schem_name + ".schem" if output_folder == "" else \
            os.path.join(output_folder, schem_name + ".schem")
        write_nbt_file(path, "Schematic", root)
