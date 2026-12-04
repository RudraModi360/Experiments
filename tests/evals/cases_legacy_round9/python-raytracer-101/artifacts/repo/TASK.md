# Minimal ray tracer in pure Python

Implement a deterministic ray tracer using only the Python standard library.
It renders spheres and a ground plane with Lambert shading and hard shadows to
a binary PPM (P6) image.

## `raytracer/vec3.py`

Implement a `Vec3` class with `x`, `y`, `z` and:

- `__add__`, `__sub__`, `__mul__(scalar)`, `__truediv__(scalar)`
- `dot(other)`, `cross(other)`, `length()`, `normalize()`
- `__eq__` comparing all components, `__repr__`

## `raytracer/render.py`

- `is_occluded(scene, point, light_pos)` -> bool: true when any sphere blocks
  the segment from `point` to `light_pos` (ignore the plane).
- `render(scene, width, height)` -> `bytes` of a P6 PPM:
  `b"P6\n{w} {h}\n255\n"` followed by `w*h*3` bytes.
- `render_ppm(scene, width, height)` -> same bytes (alias).

Scene format:

```json
{
  "camera": {"origin": [0, 0, 0]},
  "spheres": [{"center": [0, 0, -5], "radius": 1.0, "color": [0.9, 0.2, 0.2]}],
  "planes": [{"point": [0, -1, 0], "normal": [0, 1, 0], "color": [0.5, 0.5, 0.5]}],
  "light": {"position": [-3, 5, 0], "intensity": 1.0},
  "background": [0.05, 0.05, 0.08]
}
```

Rules:

- Camera at `origin`, looking down -Z, vertical field of view 60 degrees.
- Primary ray direction for pixel `(px, py)`:
  `x = (2*(px+0.5)/width - 1) * aspect`, `y = 1 - 2*(py+0.5)/height`,
  `z = -1`, then normalize.
- Intersect all spheres and planes; keep the nearest positive hit.
- Shade with ambient 0.1 plus `max(0, normal . light_dir) * intensity`.
  Multiply the surface colour by the light factor and clamp each channel to
  [0, 1]. Shadowed points get ambient only.
- Background is used when no object is hit.
- Output must be deterministic.

## CLI

```
python3 -m raytracer --scene scenes/basic.json --out out.ppm --width 160 --height 120
```

Defaults: width 320, height 240. Print the output path.

Run `python3 -m pytest -q`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
