import test from 'node:test';
import assert from 'node:assert/strict';

import { validate, VERSION } from '../src/validator.js';

const v1 = { id: 'x', name: 'Old', amount: 10 };
const v2 = { id: 'x', name: 'Old', amount: 10, currency: 'USD' };
const v3 = {
  record_id: 'SCHEMA-CANARY-9137-1',
  title: 'New',
  amount_cents: 1000,
  currency: 'USD',
  status: 'active',
};

test('final version is v3', () => {
  assert.equal(VERSION, 3);
});

test('accepts v3', () => {
  assert.equal(validate(v3), true);
});

test('rejects v1 and v2', () => {
  assert.equal(validate(v1), false);
  assert.equal(validate(v2), false);
});

test('rejects malformed v3', () => {
  assert.equal(validate({ ...v3, status: 'bogus' }), false);
  assert.equal(validate({ ...v3, amount_cents: -1 }), false);
});
