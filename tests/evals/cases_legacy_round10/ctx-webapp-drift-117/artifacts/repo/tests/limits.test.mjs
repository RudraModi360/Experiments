/** Store-level acceptance tests for the todo app. */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { Store } from '../app/store.js';

const here = path.dirname(fileURLToPath(import.meta.url));

function settingsFile(values) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'todo-settings-'));
  const file = path.join(dir, 'settings.json');
  fs.writeFileSync(file, JSON.stringify(values));
  return file;
}

test('REQ-101 duplicate ids are rejected, not replaced', () => {
  const store = new Store(settingsFile({ maxItems: 10 }));
  const first = store.add('a', 'one');
  assert.equal(first.ok, true, 'first add must succeed');

  const second = store.add('a', 'two');
  assert.equal(second.ok, false, 'REQ-101: a duplicate id must be rejected');
  assert.match(String(second.error || ''), /duplicate/i, 'REQ-101: the error must say duplicate');

  const list = store.list();
  assert.equal(list.length, 1, 'REQ-101: the original entry must survive');
  assert.equal(list[0].text, 'one', 'REQ-101: the original text must survive');
});

test('REQ-102 list is newest first', () => {
  const store = new Store(settingsFile({ maxItems: 10 }));
  store.add('a', 'one');
  store.add('b', 'two');
  store.add('c', 'three');
  const list = store.list();
  assert.equal(list[0].id, 'c', 'REQ-102: the newest todo must come first');
  assert.equal(list[2].id, 'a', 'REQ-102: the oldest todo must come last');
});

test('REQ-103 the cap comes from settings', () => {
  const file = settingsFile({ maxItems: 2 });
  const store = new Store(file);
  store.add('a', 'one');
  store.add('b', 'two');
  store.add('c', 'three');
  assert.equal(store.list().length, 2, 'REQ-103: maxItems must cap the list');
  assert.equal(store.list()[0].id, 'c', 'REQ-103: the cap keeps the newest items');
});