"""Generate coin-face relief textures (height, normal, roughness) from real
Natural Earth 50m land/lake polygon data, using an orthographic (globe-seen-
from-space) projection centered on a chosen point for each coin face, plus
an embossed circular legend and "SIXC" wordmark baked into the same relief.

No hand-drawn geometry: every land/ocean/lake pixel comes from rasterizing
real Natural Earth vector polygons (public domain, no permission/attribution
required: https://www.naturalearthdata.com/about/terms-of-use/).

Deliberately monochromatic output (height/relief + roughness only) so the
Three.js coin material stays a uniform titanium/platinum metal — no
satellite-photo colors baked onto the medal.
"""
import json
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SIZE = 1536
MARGIN = 0.03          # flat outer lip reserved for the 3D bevel geometry
GLOBE_FRAC = 0.72       # globe relief occupies this fraction of the face radius
LAND_HEIGHT = 1.0
LAKE_HEIGHT = -0.25
OCEAN_HEIGHT = -0.55
TEXT_HEIGHT = 1.0

FONT_PATH = "C:/Windows/Fonts/bahnschrift.ttf"


def load_rings(path):
    with open(path, encoding="utf-8") as f:
        gj = json.load(f)
    rings = []
    for feat in gj["features"]:
        geom = feat["geometry"]
        polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
        for poly in polys:
            rings.append(poly[0])
    return rings


def project_ring(ring, lon0, lat0):
    lon0r, lat0r = math.radians(lon0), math.radians(lat0)
    pts, visible = [], 0
    for lon, lat in ring:
        lonr, latr = math.radians(lon), math.radians(lat)
        cosc = math.sin(lat0r) * math.sin(latr) + math.cos(lat0r) * math.cos(latr) * math.cos(lonr - lon0r)
        x = math.cos(latr) * math.sin(lonr - lon0r)
        y = math.cos(lat0r) * math.sin(latr) - math.sin(lat0r) * math.cos(latr) * math.cos(lonr - lon0r)
        pts.append((x, y))
        if cosc > 0:
            visible += 1
    return pts, visible


def draw_circular_legend(mask_img, text, cx, cy, radius, font, letter_spacing_deg=0.9, center_deg=0.0):
    """Draw `text` arced over the top, centered on `center_deg` (0 = 12 o'clock,
    clockwise positive). Letters stay upright with their base toward the circle."""
    draw_tmp = ImageDraw.Draw(Image.new("L", (1, 1)))
    widths = []
    for ch in text:
        bbox = draw_tmp.textbbox((0, 0), ch, font=font)
        widths.append(bbox[2] - bbox[0])
    total_deg = sum((w / radius) * (180 / math.pi) for w in widths) + letter_spacing_deg * (len(text) - 1)
    angle = center_deg - total_deg / 2

    for ch, w in zip(text, widths):
        char_deg = (w / radius) * (180 / math.pi)
        mid_deg = angle + char_deg / 2
        theta = math.radians(mid_deg)
        if ch != " ":
            glyph = Image.new("LA", (w + 8, int(radius * 0.26)), (0, 0))
            gdraw = ImageDraw.Draw(glyph)
            gdraw.text((4, 0), ch, font=font, fill=(255, 255))
            rotated = glyph.rotate(-mid_deg, resample=Image.BICUBIC, expand=True)
            px = cx + radius * math.sin(theta) - rotated.width / 2
            py = cy - radius * math.cos(theta) - rotated.height / 2
            mask_img.paste(rotated, (int(px), int(py)), rotated)
        angle += char_deg + letter_spacing_deg


def render_face(land_rings, lake_rings, lon0, lat0, legend, out_prefix):
    img = Image.new("L", (SIZE, SIZE), int(255 * (OCEAN_HEIGHT + 1) / 2))
    draw = ImageDraw.Draw(img)
    cx = cy = SIZE / 2
    R_total = SIZE / 2 * (1 - MARGIN)
    R_globe = R_total * GLOBE_FRAC

    def to_px(pts):
        return [(cx + x * R_globe, cy - y * R_globe) for x, y in pts]

    def h2g(h):
        return int(round(255 * (h + 1) / 2))

    for ring in land_rings:
        pts, vis = project_ring(ring, lon0, lat0)
        if vis < max(3, len(pts) * 0.6):
            continue
        poly = to_px(pts)
        if len(poly) >= 3:
            draw.polygon(poly, fill=h2g(LAND_HEIGHT))

    for ring in lake_rings:
        pts, vis = project_ring(ring, lon0, lat0)
        if vis < max(3, len(pts) * 0.6):
            continue
        poly = to_px(pts)
        if len(poly) >= 3:
            draw.polygon(poly, fill=h2g(LAKE_HEIGHT))

    img = img.filter(ImageFilter.GaussianBlur(0.6))

    # --- embossed legend + wordmark in the rim band (pure ocean height there) ---
    text_mask = Image.new("LA", (SIZE, SIZE), (0, 0))
    legend_font = ImageFont.truetype(FONT_PATH, int(SIZE * 0.028))
    word_font = ImageFont.truetype(FONT_PATH, int(SIZE * 0.05))
    band_r = (R_globe + R_total) / 2
    draw_circular_legend(text_mask, legend, cx, cy, band_r, legend_font, center_deg=0.0)
    wdraw = ImageDraw.Draw(text_mask)
    word = "SIXC"
    bbox = wdraw.textbbox((0, 0), word, font=word_font)
    ww, wh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    wdraw.text((cx - ww / 2 - bbox[0], cy + band_r - wh / 2 - bbox[1]), word, font=word_font, fill=(255, 255))

    height = np.array(img, dtype=np.float32) / 255.0
    text_alpha = np.array(text_mask.split()[1], dtype=np.float32) / 255.0
    height = np.maximum(height, text_alpha * ((TEXT_HEIGHT + 1) / 2))

    # circular face mask
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).ellipse([cx - R_total, cy - R_total, cx + R_total, cy + R_total], fill=255)

    strength = 9.0
    gy, gx = np.gradient(height)
    nx, ny = -gx * strength, -gy * strength
    nz = np.ones_like(height)
    norm = np.sqrt(nx * nx + ny * ny + nz * nz)
    nx, ny, nz = nx / norm, ny / norm, nz / norm
    normal_rgb = np.stack([
        (nx * 0.5 + 0.5) * 255,
        (ny * 0.5 + 0.5) * 255,
        (nz * 0.5 + 0.5) * 255,
    ], axis=-1).astype(np.uint8)
    normal_img = Image.fromarray(normal_rgb, "RGB")

    land_like = height > (LAKE_HEIGHT + 1) / 2 + 0.02
    roughness = np.where(land_like, 0.22, 0.52).astype(np.float32)
    roughness_img = Image.fromarray((roughness * 255).astype(np.uint8), "L")
    height_img = Image.fromarray((height * 255).astype(np.uint8), "L")

    for im, suffix in ((height_img, "height"), (normal_img, "normal"), (roughness_img, "rough")):
        out = Image.new(im.mode, im.size)
        out.paste(im, (0, 0))
        out.putalpha(mask)
        out.save(f"{out_prefix}_{suffix}.png", optimize=True)


if __name__ == "__main__":
    land = load_rings("ne_50m_land.geojson")
    lakes = load_rings("ne_50m_lakes.geojson")
    print(f"land rings: {len(land)}, lake rings: {len(lakes)}")
    render_face(land, lakes, lon0=-30, lat0=15, legend="FREEDOM WITHOUT BORDERS", out_prefix="coin_front")
    render_face(land, lakes, lon0=150, lat0=-8, legend="ONE PLANET · ONE NETWORK", out_prefix="coin_back")
    print("done")
