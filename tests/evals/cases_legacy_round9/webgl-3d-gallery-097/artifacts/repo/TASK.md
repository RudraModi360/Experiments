# Self-contained 3D gallery website

Build a dependency-free 3D gallery that runs by opening `index.html` directly
(file://). It must use CSS 3D transforms (no Three.js, no CDN, no network).

## Files to complete

- `src/geometry.js` - pure matrix helpers (ES module).
- `src/app.js` - wires the scene to keyboard controls.
- `styles.css` - 3D scene styling and animation.
- `index.html` - markup that links `styles.css` and `src/app.js`.

## `src/geometry.js`

Matrices are flat 16-element arrays in **column-major** order (OpenGL
convention). Export:

- `identity()` -> identity matrix.
- `multiply(a, b)` -> matrix product `a * b` (apply `b` first, then `a`).
- `translation(x, y, z)`.
- `rotationY(radians)` - right-handed rotation about +Y. A point `(1,0,0)`
  rotated by `Math.PI/2` becomes `(0,0,-1)`.
- `perspective(fovYRadians, aspect, near, far)` - OpenGL-style projection with
  `m[11] = -1`.
- `transformPoint(m, [x, y, z])` -> `[x, y, z]` after the affine transform.

## Page requirements

- `index.html` contains `<div id="scene">` with at least six elements whose
  class includes `card`.
- `styles.css` uses `perspective`, `transform-style: preserve-3d` and at least
  one `@keyframes` animation.
- `src/app.js` listens for `keydown` and rotates the scene on ArrowLeft /
  ArrowRight (change a CSS transform or a rotation variable).
- No `http://` or `https://` resource references anywhere.
- The page must remain usable with JavaScript disabled (cards visible in a flat
  fallback layout).

Run the JavaScript tests with `node --test tests/*.test.mjs`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
