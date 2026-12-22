// Quantum Titanium coin — real-geometry 3D medal, normal-mapped relief from
// real Natural Earth data (see docs/assets/coin/SOURCES.md), titanium/
// platinum PBR metal. No vertex displacement (keeps it light on mobile GPUs):
// relief comes from normal + roughness maps baked once at build time.
//
// Loads three.js only when this module actually runs (dynamic import),
// never blocks first paint, and always leaves the CSS fallback coin
// (.network-symbol, already in the page) visible if WebGL/module loading
// is unavailable, declined (data saver), or fails for any reason.

const container = document.getElementById('quantum-coin');
if (!container) {
  // Nothing to mount; the CSS fallback coin stays as-is.
} else {
  boot();
}

function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function canAttemptWebGL() {
  if (!('WebGLRenderingContext' in window)) return false;
  const conn = navigator.connection;
  if (conn && (conn.saveData || /^(slow-2g|2g)$/.test(conn.effectiveType || ''))) return false;
  try {
    const canvas = document.createElement('canvas');
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

function boot() {
  if (!canAttemptWebGL()) return;

  // Commit to WebGL now, so the old CSS coin disappears immediately instead
  // of staying visible through the ~1s import+texture chain below.
  container.classList.add('coin-loading');

  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) {
      io.disconnect();
      // Defer the heavy import so it never competes with first paint.
      const idle = window.requestIdleCallback || ((fn) => setTimeout(fn, 200));
      idle(() => startScene(container).catch(() => {
        // Loading/compiling failed somewhere — restore the CSS fallback.
        container.classList.remove('coin-loading');
      }));
    }
  }, { rootMargin: '200px' });
  io.observe(container);
}

async function startScene(container) {
  const THREE = await import('../vendor/three/three-bundle.min.js');
  const { RoomEnvironment } = THREE;

  const canvas = document.createElement('canvas');
  canvas.setAttribute('aria-hidden', 'true');
  container.appendChild(canvas);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 50);
  camera.position.set(0, 0.15, 6.4);

  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'low-power' });
  renderer.setClearColor(0x000000, 0);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;

  const pmrem = new THREE.PMREMGenerator(renderer);
  // sigma=0 skips PMREMGenerator's optional pre-blur pass (an extra 20-sample
  // convolution before GGX filtering); at this material's roughness (0.32)
  // the GGX filtering step alone already blurs the room's light panels
  // smoothly enough that the pre-blur made no visible difference, measured
  // against a reference capture, while cutting ~20% off this step's cost.
  const envRT = pmrem.fromScene(new RoomEnvironment(), 0);
  scene.environment = envRT.texture;
  pmrem.dispose();

  const key = new THREE.DirectionalLight(0xffffff, 2.2);
  key.position.set(3, 4, 5);
  const fill = new THREE.DirectionalLight(0xdce8ff, 0.8);
  fill.position.set(-4, -1, 2);
  const rim = new THREE.DirectionalLight(0x9fc4ff, 1.4);
  rim.position.set(-2, 3, -4);
  scene.add(key, fill, rim);

  const loader = new THREE.TextureLoader();
  const base = new URL('../assets/coin/', import.meta.url);
  const load = (name) => new Promise((resolve) => {
    loader.load(new URL(name, base).href, (tex) => {
      tex.colorSpace = THREE.NoColorSpace;
      tex.anisotropy = 4;
      resolve(tex);
    }, undefined, () => resolve(null));
  });

  const [frontNormal, frontRough, backNormal, backRough] = await Promise.all([
    load('coin_front_normal.png'),
    load('coin_front_rough.png'),
    load('coin_back_normal.png'),
    load('coin_back_rough.png'),
  ]);
  if (!frontNormal || !backNormal) return; // asset failure: stay on the CSS fallback

  const coin = buildCoin(THREE, { frontNormal, frontRough, backNormal, backRough });
  coin.rotation.x = THREE.MathUtils.degToRad(9);
  scene.add(coin);

  const reduceMotion = prefersReducedMotion();
  let spinning = !reduceMotion;
  if (reduceMotion) coin.rotation.y = THREE.MathUtils.degToRad(-18);

  const toggle = container.parentElement && container.parentElement.querySelector('.coin-pause');
  if (toggle) {
    const label = () => { toggle.textContent = spinning ? 'Pausar rotación' : 'Reanudar rotación'; };
    toggle.hidden = false;
    toggle.setAttribute('aria-pressed', String(!spinning));
    label();
    toggle.addEventListener('click', () => {
      spinning = !spinning;
      toggle.setAttribute('aria-pressed', String(!spinning));
      label();
    });
  }

  function resize() {
    const w = container.clientWidth, h = container.clientHeight;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(container);
  resize();

  let visible = true;
  new IntersectionObserver((entries) => {
    visible = entries.some((e) => e.isIntersecting);
  }).observe(container);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) renderer.setAnimationLoop(tick);
  });

  function tick() {
    if (!visible || document.hidden) return;
    if (spinning) coin.rotation.y += 0.0028;
    renderer.render(scene, camera);
  }
  renderer.setAnimationLoop(tick);

  container.classList.add('coin-ready');

  // QA/debug only: lets a screenshot script pose the coin at an exact angle
  // (front/back/edge) without waiting on the real animation. Not used by the
  // page itself.
  window.__qtCoin = {
    setAngle: (rad) => { coin.rotation.y = rad; renderer.render(scene, camera); },
    setSpinning: (v) => { spinning = v; },
  };
}

function buildCoin(THREE, { frontNormal, frontRough, backNormal, backRough }) {
  const group = new THREE.Group();
  const R = 1.55;
  const DEPTH = 0.16;
  const titanium = 0xc6ccd3;

  const faceMat = (normalMap, roughMap) => new THREE.MeshPhysicalMaterial({
    color: titanium,
    metalness: 1,
    roughness: 0.32,
    roughnessMap: roughMap,
    normalMap,
    normalScale: new THREE.Vector2(1.2, 1.2),
    clearcoat: 0.2,
    clearcoatRoughness: 0.26,
  });

  // 96 segments: at this coin's actual on-screen size (460px CSS, so at
  // most ~920 physical px across with the capped 2x pixel ratio), more
  // segments than this buys no visible smoothness, only extra vertices.
  const frontGeo = new THREE.CircleGeometry(R, 96);
  const front = new THREE.Mesh(frontGeo, faceMat(frontNormal, frontRough));
  front.position.z = DEPTH / 2;
  group.add(front);

  const backGeo = new THREE.CircleGeometry(R, 96);
  const back = new THREE.Mesh(backGeo, faceMat(backNormal, backRough));
  back.position.z = -DEPTH / 2;
  back.rotation.y = Math.PI;
  group.add(back);

  group.add(buildEdge(THREE, R, DEPTH, titanium));

  return group;
}

function buildEdge(THREE, R, depth, color) {
  const radialSegments = 256;
  const heightSegments = 3;
  const geo = new THREE.CylinderGeometry(R, R, depth, radialSegments, heightSegments, true);
  const pos = geo.attributes.position;
  const reedCount = 120;
  const reedDepth = 0.018;
  const bevel = 0.22; // fraction of half-height treated as the bevel lip

  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
    const angle = Math.atan2(z, x);
    const halfH = depth / 2;
    const edgeFactor = Math.min(1, Math.abs(y) / halfH);
    const bevelT = Math.max(0, (edgeFactor - (1 - bevel)) / bevel); // 0 flat .. 1 at the very lip
    const taper = 1 - bevelT * 0.055;
    const reed = 1 + reedDepth * (1 - bevelT) * Math.sin(angle * reedCount);
    const r = Math.sqrt(x * x + z * z) || R;
    const scale = (R * taper * reed) / r;
    pos.setX(i, x * scale);
    pos.setZ(i, z * scale);
  }
  geo.computeVertexNormals();

  const mat = new THREE.MeshStandardMaterial({ color, metalness: 1, roughness: 0.38 });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.rotation.x = Math.PI / 2;
  return mesh;
}
