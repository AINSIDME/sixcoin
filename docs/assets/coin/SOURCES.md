# Coin relief textures — data sources and generation

These textures drive the 3D "Quantum Titanium" coin on the homepage
(`docs/js/quantum-coin.js`). They are **not** satellite photography and
carry **no color** — only relief (height → normal map) and a roughness
mask, so the coin stays a uniform titanium/platinum metal.

## Geographic data

- Source: [Natural Earth](https://www.naturalearthdata.com/), 1:50m
  scale, "Land" and "Lakes" physical vector datasets.
- Files used: `ne_50m_land.geojson`, `ne_50m_lakes.geojson`, fetched from
  the public-domain mirror
  `github.com/nvkelso/natural-earth-vector` (nvkelso is a Natural Earth
  core maintainer; the mirror re-publishes the same public-domain data
  as plain GeoJSON).
- License: Natural Earth is public domain. Per the project's own terms
  of use: "No permission is needed to use Natural Earth. Crediting the
  authors is unnecessary." (https://www.naturalearthdata.com/about/terms-of-use/)
- No political borders, country labels or satellite colors are present
  in the source layers used (land/lake extents only).

## Generation

Script: `make_coin_textures.py` (run once, output committed here; not
part of the website runtime). For each coin face it:

1. Projects every land/lake polygon vertex with a real orthographic
   (globe-from-space) projection centered on a chosen longitude/latitude
   — no hand-drawn or approximated coastlines.
   - `coin_front_*`: centered on 30°W, 15°N (Americas · Europe · Africa).
   - `coin_back_*`: centered on 150°E, 8°S (Asia · Australia · Pacific —
     the complementary hemisphere, per the brief).
2. Rasterizes land as raised / lakes as recessed within a circular
   (coin-face) mask.
3. Derives a normal map from the height field (Sobel gradient) for the
   relief lighting, and a roughness mask (continents polished / oceans
   satin).

Outputs: `coin_{front,back}_height.png`, `coin_{front,back}_normal.png`,
`coin_{front,back}_rough.png`. All four-channel PNG with alpha matching
the circular face (transparent outside the disc).

## Static placeholder (`coin-static.png` / `coin-static.webp`)

Not hand-drawn: a real frame captured directly from the live Three.js
scene in `docs/js/quantum-coin.js`, so it is pixel-for-pixel the same
materials, lighting and geometry as the interactive coin. Captured at
818×818 with the renderer's `preserveDrawingBuffer` temporarily enabled,
posed at a fixed angle showing the front face with the reeded edge, then
exported with a transparent background. Used as the `<img>` inside the
`.network-art` markup — it is what shows before the WebGL coin finishes
loading, and what browsers without WebGL see permanently.
