import test from 'node:test';
import assert from 'node:assert/strict';

import { run } from '../src/interpreter.js';

const out = (source) => run(source).output;

test('arithmetic precedence and parentheses', () => {
  assert.deepEqual(out('print(1 + 2 * 3);'), ['7']);
  assert.deepEqual(out('print((1 + 2) * 3);'), ['9']);
  assert.deepEqual(out('print(10 % 4);'), ['2']);
  assert.deepEqual(out('print(-5 + 2);'), ['-3']);
});

test('variables and reassignment', () => {
  assert.deepEqual(out('let x = 5; x = x + 2; print(x);'), ['7']);
  assert.deepEqual(run('let x = 1;').variables.x, 1);
});

test('strings and concatenation', () => {
  assert.deepEqual(out('print("a" + "b");'), ['ab']);
  assert.deepEqual(out('print("n=" + 3);'), ['n=3']);
});

test('comparisons and booleans', () => {
  assert.deepEqual(out('print(3 >= 3);'), ['true']);
  assert.deepEqual(out('print(2 != 2);'), ['false']);
  assert.deepEqual(out('print(true && false);'), ['false']);
  assert.deepEqual(out('print(!false);'), ['true']);
});

test('if and else', () => {
  const source = 'let x = 4; if (x > 3) { print("big"); } else { print("small"); }';
  assert.deepEqual(out(source), ['big']);
});

test('while loop', () => {
  const source = 'let i = 0; let s = 0; while (i < 5) { s = s + i; i = i + 1; } print(s);';
  assert.deepEqual(out(source), ['10']);
});

test('recursive functions', () => {
  const source =
    'fn fact(n) { if (n <= 1) { return 1; } return n * fact(n - 1); } print(fact(5));';
  assert.deepEqual(out(source), ['120']);
});

test('functions with several arguments', () => {
  const source = 'fn add(a, b) { return a + b; } print(add(2, 5));';
  assert.deepEqual(out(source), ['7']);
});

test('undefined variable throws', () => {
  assert.throws(() => run('print(nope);'), /undefined/i);
});

test('syntax error throws', () => {
  assert.throws(() => run('let x = ;'), /parse/i);
});

test('comments are ignored', () => {
  assert.deepEqual(out('// hello\nprint(1); // done'), ['1']);
});
