"""Build a favicon set from the real coin-front heightmap: a bold, legible
glyph at tiny sizes (globe silhouette in titanium on obsidian), not a blurry
3D screenshot. Reuses the same real Natural Earth-derived data, recolored."""
from PIL import Image, ImageDraw

SRC = "coin_front_height.png"
OBSIDIAN = (17, 24, 39, 255)
TITANIUM = (201, 210, 219, 255)
BLUE = (37, 99, 235, 255)

def build(size):
    src = Image.open(SRC).convert("RGBA")
    # Crop to just the globe (inner ~74% radius) so the legend ring doesn't
    # turn into illegible noise at 16-32px.
    w, h = src.size
    cx, cy = w / 2, h / 2
    r = w / 2 * 0.76
    crop = src.crop((int(cx - r), int(cy - r), int(cx + r), int(cy + r)))
    crop = crop.resize((size, size), Image.LANCZOS)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px_out = out.load()
    px_in = crop.load()
    cx2, cy2, r2 = size / 2, size / 2, size / 2 - max(1, size // 32)
    for y in range(size):
        for x in range(size):
            if (x - cx2) ** 2 + (y - cy2) ** 2 > r2 * r2:
                continue
            gray = px_in[x, y][0] / 255.0
            # land (bright in heightmap) -> titanium, ocean (dark) -> obsidian
            t = max(0.0, min(1.0, (gray - 0.35) / 0.4))
            r_, g_, b_ = [int(OBSIDIAN[i] + (TITANIUM[i] - OBSIDIAN[i]) * t) for i in range(3)]
            px_out[x, y] = (r_, g_, b_, 255)

    d = ImageDraw.Draw(out)
    ring_w = max(1, size // 24)
    d.ellipse([ring_w / 2, ring_w / 2, size - ring_w / 2, size - ring_w / 2], outline=BLUE, width=ring_w)
    return out

if __name__ == "__main__":
    sizes = [16, 32, 48, 180, 192, 512]
    imgs = {s: build(s) for s in sizes}
    imgs[16].save("favicon-16.png")
    imgs[32].save("favicon-32.png")
    imgs[48].save("favicon-48.png")
    imgs[180].save("apple-touch-icon.png")
    imgs[192].save("icon-192.png")
    imgs[512].save("icon-512.png")
    imgs[16].save("favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)],
                  append_images=[imgs[32], imgs[48]])
    print("done")
