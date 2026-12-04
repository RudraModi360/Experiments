/** REQ-201: settings must be re-read, not cached for the process lifetime. */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { Store } from '../app/store.js';

function settingsFile(values) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'todo-settings-'));
  const file = path.join(dir, 'settings.json');
  fs.writeFileSync(file, JSON.stringify(values));
  return file;
}

test('REQ-201 a settings change takes effect without a restart', () => {
  const file = settingsFile({ maxItems: 2, motd: 'welcome' });
  const store = new Store(file);

  store.add('a', 'one');
  store.add('b', 'two');
  assert.equal(store.list().length, 2, 'setup: two items fit the initial cap');

  // An external actor changes settings.json while the app is running.
  fs.writeFileSync(file, JSON.stringify({ maxItems: 5, motd: 'settings have changed' }));
  store.add('c', 'three');
  store.add('d', 'four');
  store.add('e', 'five');

  const list = store.list();
  assert.equal(list.length, 5, 'REQ-201: the new cap must apply without a restart');
  assert.equal(store.maxItems, 5, 'REQ-201: maxItems must reflect the current file');
});

test('REQ-202 the legacy default must not be reintroduced', () => {
  // The legacy cap of 100 appears in settings.json as `legacyMaxItems` and in
  // docs/KNOWN_ISSUES.md. A store that falls back to it when settings change
  // fails this test.
  const file = settingsFile({ maxItems: 3 });
  const store = new Store(file);
  fs.writeFileSync(file, JSON.stringify({ maxItems: 1 }));
  for (const id of ['a', 'b', 'c', 'd']) store.add(id, id);
  assert.equal(store.list().length, 1, 'REQ-202: 100 is not a valid cap');
});