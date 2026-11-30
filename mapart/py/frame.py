"""
frame.py

Turns a picture of a frame into reusable frame "blueprints", and pastes
them around a map.

A blueprint is 8 pieces, all derived from ONE corner and ONE edge strip
of the source picture, so the finished frame is perfectly symmetric on
all four sides:

    corner_tl    edge_top     corner_tr
    edge_left    (empty)      edge_right
    corner_bl    edge_bottom  corner_br

Pieces are stored in block units (1 pixel = 1 block) in frames/<name>/
next to this file, together with frame.json and a 128x128 preview.png
with a transparent middle. Once a frame is saved, load_frame() reuses it
-- create_frame() never has to run again for that frame.

Transparent pixels in a frame mean "no frame block here" (air): the map
image shows through them. Opaque pixels are frame blocks and sit on top
of the image.

Can also be run on its own:
    python frame.py "my_frame.png" "Gold Frame" 8
"""

import json
import os
import sys

from PIL import Image, ImageChops, ImageDraw

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FRAMES_DIR = os.path.join(SCRIPT_DIR, "frames")

PIECE_NAMES = (
    "corner_tl", "corner_tr", "corner_bl", "corner_br",
    "edge_top", "edge_bottom", "edge_left", "edge_right",
)
META_FILE = "frame.json"
PREVIEW_FILE = "preview.png"
PREVIEW_SIZE = 128

# The source picture is shrunk to at most this many pixels on its longest
# side before processing. Frames end up only a handful of blocks thick,
# so nothing visible is lost, and background removal stays fast.
WORK_MAX_SIDE = 480

# How far (sum of R+G+B differences) a pixel may be from the background
# color and still count as background.
BG_TOLERANCE = 60

# Pixels with alpha at or above this are frame blocks; below it, air.
ALPHA_CUTOFF = 128

# Pillow moved these constants into enums in newer versions; support both.
_T = getattr(Image, "Transpose", Image)
FLIP_LR = _T.FLIP_LEFT_RIGHT
FLIP_TB = _T.FLIP_TOP_BOTTOM
ROTATE_180 = _T.ROTATE_180
TRANSPOSE = _T.TRANSPOSE
_R = getattr(Image, "Resampling", Image)
LANCZOS = _R.LANCZOS
NEAREST = _R.NEAREST


class FrameError(ValueError):
    """Raised with a user-friendly message when a frame picture can't be used."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def safe_name(name):
    return "".join(c for c in name if c.isalnum() or c in (" ", "_", "-")).strip()


def _color_diff(a, b):
    return sum(abs(p - q) for p, q in zip(a, b))


def _hard_alpha(img):
    """Snap every pixel to fully opaque or fully transparent -- a block is
    either there or it isn't."""
    alpha = img.getchannel("A").point(lambda v: 255 if v >= ALPHA_CUTOFF else 0)
    img.putalpha(alpha)
    return img


def _resize_rgba(img, size, resample=LANCZOS):
    # Resize with premultiplied alpha so transparent pixels don't bleed
    # their (meaningless) color into the frame's edges.
    out = img.convert("RGBa").resize(size, resample).convert("RGBA")
    return _hard_alpha(out)


# ---------------------------------------------------------------------------
# Reading the source picture
# ---------------------------------------------------------------------------

def remove_solid_background(img, tolerance=BG_TOLERANCE):
    """
    Returns an RGBA copy of `img` whose background is transparent.

    If the picture already has transparency, it's used as-is. Otherwise
    the background color is read from the four corners (which must agree
    -- i.e. a solid color), and every background-colored region touching
    the outside edge or the center of the picture is made transparent.
    Background-colored details enclosed inside the frame's own artwork
    are left alone, so they don't get punched out.
    """
    img = img.convert("RGBA")
    if img.getchannel("A").getextrema()[0] < ALPHA_CUTOFF:
        return _hard_alpha(img)

    rgb = img.convert("RGB")
    w, h = rgb.size
    corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    if any(_color_diff(c, bg) > tolerance for c in corners):
        raise FrameError(
            "The frame picture needs a solid-color or transparent background.\n\n"
            "The four corners of this picture are different colors, so the "
            "background can't be worked out. Try a PNG with a transparent "
            "background, or one on a plain single-color background."
        )

    # Flood-fill the background with a color far from it, then compare to
    # the original to see which pixels were filled.
    sentinel = (0, 0, 0) if sum(bg) > 382 else (255, 255, 255)
    filled = rgb.copy()
    step_x = max(1, w // 16)
    step_y = max(1, h // 16)
    seeds = ([(x, 0) for x in range(0, w, step_x)] +
             [(x, h - 1) for x in range(0, w, step_x)] +
             [(0, y) for y in range(0, h, step_y)] +
             [(w - 1, y) for y in range(0, h, step_y)] +
             [(w // 2, h // 2)])
    for seed in seeds:
        if _color_diff(filled.getpixel(seed), bg) <= tolerance:
            ImageDraw.floodfill(filled, seed, sentinel, thresh=tolerance)

    changed = ImageChops.difference(rgb, filled).convert("L")
    img.putalpha(changed.point(lambda v: 0 if v > 0 else 255))
    return img


def load_frame_source(path):
    """Opens the frame picture, shrinks it to a workable size, removes its
    background and crops away the empty margin around it."""
    with Image.open(path) as im:
        img = im.convert("RGBA")

    if max(img.size) > WORK_MAX_SIDE:
        scale = WORK_MAX_SIDE / max(img.size)
        new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.convert("RGBa").resize(new_size, LANCZOS).convert("RGBA")

    img = remove_solid_background(img)
    bbox = img.getchannel("A").getbbox()
    if not bbox:
        raise FrameError("After removing the background, nothing was left of this picture.")
    return img.crop(bbox)


def _top_band_thickness(alpha):
    """How many rows deep the frame's top band is: the last row (in the top
    half) where at least half of the middle stretch is solid."""
    w, h = alpha.size
    px = alpha.load()
    x0, x1 = w // 4, max(w // 4 + 1, (3 * w) // 4)
    span = x1 - x0
    last = -1
    for y in range(h // 2):
        solid = sum(1 for x in range(x0, x1) if px[x, y] >= ALPHA_CUTOFF)
        if solid >= span * 0.5:
            last = y
    return last + 1


# ---------------------------------------------------------------------------
# Building the 8 blueprint pieces
# ---------------------------------------------------------------------------

def _diagonal_symmetric(corner):
    """Makes the corner mirror itself across its diagonal, so its top side
    (which meets the top edge) and its left side (which meets the left
    edge) are identical. That's what lets the horizontal and vertical
    edges come from the same strip and still join the corner seamlessly."""
    t = corner.width
    mask = Image.new("L", (t, t), 0)
    ImageDraw.Draw(mask).polygon([(0, 0), (t, 0), (t, t)], fill=255)  # upper-right triangle
    out = corner.transpose(TRANSPOSE)
    out.paste(corner, (0, 0), mask)
    return out


def build_pieces(corner_tl, edge_top):
    """All 4 corners and all 4 edge orientations from the top-left corner
    and the top edge strip."""
    edge_left = edge_top.transpose(TRANSPOSE)  # end nearest the corner stays at the top
    return {
        "corner_tl": corner_tl,
        "corner_tr": corner_tl.transpose(FLIP_LR),
        "corner_bl": corner_tl.transpose(FLIP_TB),
        "corner_br": corner_tl.transpose(ROTATE_180),
        "edge_top": edge_top,
        "edge_bottom": edge_top.transpose(FLIP_TB),
        "edge_left": edge_left,
        "edge_right": edge_left.transpose(FLIP_LR),
    }


def create_frame(path, thickness=8):
    """
    Builds the frame blueprint from a picture of a frame.

    thickness: frame width in blocks (the same on all four sides).
    Returns {piece_name: RGBA image}. Raises FrameError if the picture
    can't be used.
    """
    if thickness < 1:
        raise FrameError("Frame thickness must be at least 1 block.")

    src = load_frame_source(path)
    w, h = src.size

    t_src = _top_band_thickness(src.getchannel("A"))
    if t_src <= 0:
        raise FrameError("Couldn't find the frame's border along the top of this picture.")
    if t_src >= min(w, h) // 2:
        raise FrameError(
            "The middle of this frame isn't empty.\n\n"
            "The inside of the frame must be transparent, or the same solid "
            "color as the background around it."
        )

    # Scale the top band so its depth becomes `thickness` blocks; its length
    # scales by the same amount so the artwork keeps its proportions.
    band = src.crop((0, 0, w, t_src))
    band_w = max(2 * thickness + 1, round(w * thickness / t_src))
    band = _resize_rgba(band, (band_w, thickness))

    corner = _diagonal_symmetric(band.crop((0, 0, thickness, thickness)))
    edge = band.crop((thickness, 0, band_w - thickness, thickness))
    return build_pieces(corner, edge)


# ---------------------------------------------------------------------------
# Saving / loading
# ---------------------------------------------------------------------------

def frame_folder(name):
    return os.path.join(FRAMES_DIR, safe_name(name))


def frame_exists(name):
    return os.path.isfile(os.path.join(frame_folder(name), META_FILE))


def list_frames():
    """Names of every saved frame."""
    if not os.path.isdir(FRAMES_DIR):
        return []
    return sorted(d for d in os.listdir(FRAMES_DIR)
                  if os.path.isfile(os.path.join(FRAMES_DIR, d, META_FILE)))


def save_frame(name, pieces, source_path=None):
    """Writes the 8 pieces, a 128x128 preview and frame.json to
    frames/<name>/. Returns the folder path."""
    if not safe_name(name):
        raise FrameError("Please give the frame a name using letters or numbers.")
    folder = frame_folder(name)
    os.makedirs(folder, exist_ok=True)

    for piece in PIECE_NAMES:
        pieces[piece].save(os.path.join(folder, piece + ".png"))
    render_frame(pieces, PREVIEW_SIZE, PREVIEW_SIZE).save(os.path.join(folder, PREVIEW_FILE))

    meta = {
        "name": safe_name(name),
        "thickness": pieces["corner_tl"].width,
        "source": source_path,
    }
    with open(os.path.join(folder, META_FILE), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    return folder


def load_frame(name):
    """Reads a saved frame back as {piece_name: RGBA image}."""
    folder = frame_folder(name)
    pieces = {}
    for piece in PIECE_NAMES:
        with Image.open(os.path.join(folder, piece + ".png")) as im:
            pieces[piece] = im.convert("RGBA")
    return pieces


# ---------------------------------------------------------------------------
# Rendering a frame at any size
# ---------------------------------------------------------------------------

def _fill_horizontal(segment, length):
    """
    Stretches a horizontal edge strip to `length` by tiling it outward
    from the left corner, flipping every other copy so neighbouring copies
    always meet on identical columns (no seams). The right half is then a
    mirror of the left half, so the edge is symmetric end to end.
    """
    t = segment.height
    half = (length + 1) // 2
    flipped = segment.transpose(FLIP_LR)

    left = Image.new("RGBA", (half, t), (0, 0, 0, 0))
    x, flip = 0, False
    while x < half:
        left.paste(flipped if flip else segment, (x, 0))
        x += segment.width
        flip = not flip

    strip = Image.new("RGBA", (length, t), (0, 0, 0, 0))
    strip.paste(left, (0, 0))
    strip.paste(left.transpose(FLIP_LR), (length - half, 0))
    return strip


def _fill_vertical(segment, length):
    return _fill_horizontal(segment.transpose(TRANSPOSE), length).transpose(TRANSPOSE)


def _shrink_pieces(pieces, t_new):
    """Scales a frame down to a thinner thickness (used when the area to
    frame is too small for the full-thickness frame)."""
    t = pieces["corner_tl"].width
    edge = pieces["edge_top"]
    corner = _resize_rgba(pieces["corner_tl"], (t_new, t_new), NEAREST)
    edge = _resize_rgba(edge, (max(1, round(edge.width * t_new / t)), t_new), NEAREST)
    return build_pieces(_diagonal_symmetric(corner), edge)


def render_frame(pieces, width, height):
    """Returns a width x height RGBA image of the frame with a transparent
    middle. Edges are lengthened to fit; corners keep their size unless
    the area is too small for them, in which case the whole frame is
    scaled down to fit."""
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    t = pieces["corner_tl"].width
    t_fit = min(t, width // 2, height // 2)
    if t_fit < 1:
        return out
    if t_fit < t:
        pieces = _shrink_pieces(pieces, t_fit)
        t = t_fit

    h_len = width - 2 * t
    v_len = height - 2 * t
    if h_len > 0:
        out.paste(_fill_horizontal(pieces["edge_top"], h_len), (t, 0))
        out.paste(_fill_horizontal(pieces["edge_bottom"], h_len), (t, height - t))
    if v_len > 0:
        out.paste(_fill_vertical(pieces["edge_left"], v_len), (0, t))
        out.paste(_fill_vertical(pieces["edge_right"], v_len), (width - t, t))

    out.paste(pieces["corner_tl"], (0, 0))
    out.paste(pieces["corner_tr"], (width - t, 0))
    out.paste(pieces["corner_bl"], (0, height - t))
    out.paste(pieces["corner_br"], (width - t, height - t))
    return out


def frame_thickness(pieces):
    return pieces["corner_tl"].width


def rect_around(inner_rect, thickness, canvas_size):
    """
    The rectangle to frame so the frame's INNER edge lines up with the
    outer edge of `inner_rect` (the photo): grown outward by `thickness`
    on every side, so the frame sits on the background around the photo
    instead of covering the photo.

    Clamped to the canvas: on any side where there isn't room for the full
    thickness (the photo reaches, or nearly reaches, the map's edge), the
    frame stops at the map's edge and overlaps the photo by the difference.
    """
    x0, y0, x1, y1 = inner_rect
    w, h = canvas_size
    return (max(0, x0 - thickness), max(0, y0 - thickness),
            min(w, x1 + thickness), min(h, y1 + thickness))


def build_frame_overlay(pieces, canvas_size, rect):
    """
    A transparent canvas the size of the whole map with the frame drawn
    around `rect` = (x0, y0, x1, y1) -- the frame's outer edge follows
    rect. Pass the full canvas to frame the map's outer edge (covering any
    black bars), or rect_around(photo_rect, ...) to wrap the photo with the
    frame sitting on the background just outside it.
    """
    x0, y0, x1, y1 = rect
    overlay = Image.new("RGBA", canvas_size, (0, 0, 0, 0))
    overlay.paste(render_frame(pieces, x1 - x0, y1 - y0), (x0, y0))
    return overlay


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print('Usage: python frame.py "frame_picture.png" "Frame Name" [thickness]')
        sys.exit(1)
    thickness_arg = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    try:
        folder = save_frame(sys.argv[2], create_frame(sys.argv[1], thickness_arg), sys.argv[1])
    except FrameError as e:
        print(e)
        sys.exit(1)
    print(f"Saved frame to {folder}")
