import test from 'node:test';
import assert from 'node:assert/strict';

import {
  identity,
  multiply,
  translation,
  rotationY,
  perspective,
  transformPoint,
} from '../src/geometry.js';

const close = (a, b, eps = 1e-6) => {
  assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);
};

test('identity is the multiplicative identity', () => {
  const m = translation(1, 2, 3);
  assert.deepEqual(multiply(identity(), m), m);
  assert.deepEqual(multiply(m, identity()), m);
});

test('translation moves a point', () => {
  const p = transformPoint(translation(1, 2, 3), [0, 0, 0]);
  close(p[0], 1);
  close(p[1], 2);
  close(p[2], 3);
});

test('rotationY is right handed', () => {
  const p = transformPoint(rotationY(Math.PI / 2), [1, 0, 0]);
  close(p[0], 0);
  close(p[1], 0);
  close(p[2], -1);
});

test('multiply applies the right matrix first', () => {
  const m = multiply(translation(1, 0, 0), rotationY(Math.PI / 2));
  const p = transformPoint(m, [1, 0, 0]);
  close(p[0], 1);
  close(p[1], 0);
  close(p[2], -1);
});

test('perspective uses the OpenGL column-major layout', () => {
  const m = perspective(Math.PI / 2, 1, 0.1, 100);
  close(m[0], 1);
  close(m[5], 1);
  close(m[11], -1);
  close(m[10], (100 + 0.1) / (0.1 - 100));
  close(m[14], (2 * 100 * 0.1) / (0.1 - 100));
});

test('transformPoint does not mutate its input', () => {
  const p = [1, 2, 3];
  transformPoint(translation(1, 1, 1), p);
  assert.deepEqual(p, [1, 2, 3]);
});
