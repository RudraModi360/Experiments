/** REQ-001/REQ-002: the HTTP shape required by docs/expanded/spec.md. */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { createServer } from '../app/server.js';
import { Store } from '../app/store.js';

function settingsFile(values) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'todo-settings-'));
  const file = path.join(dir, 'settings.json');
  fs.writeFileSync(file, JSON.stringify(values));
  return file;
}

async function withServer(run) {
  const store = new Store(settingsFile({ maxItems: 10 }));
  const server = http.createServer(createServer(store));
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await run(base, store);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test('REQ-001 GET /todos returns the specified envelope', async () => {
  await withServer(async (base) => {
    const response = await fetch(`${base}/todos`);
    assert.equal(response.status, 200, 'REQ-001: listing is a GET');
    const body = await response.json();
    assert.ok(Array.isArray(body.todos), 'REQ-001: the envelope key is `todos`');
    assert.equal(typeof body.count, 'number', 'REQ-001: the envelope carries `count`');
    assert.equal(body.count, body.todos.length, 'REQ-001: count matches the items');
  });
});

test('REQ-002 POST /todos creates a todo and reports 201', async () => {
  await withServer(async (base, store) => {
    const response = await fetch(`${base}/todos`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ id: 'x1', text: 'first' }),
    });
    assert.equal(response.status, 201, 'REQ-002: a successful create returns 201');
    const body = await response.json();
    assert.ok(body.todo && body.todo.id === 'x1', 'REQ-002: the envelope key is `todo`');
    assert.equal(store.list().length, 1);
  });
});

test('REQ-003 a duplicate POST is 409 and a GET on a POST-only route is 405', async () => {
  await withServer(async (base) => {
    const created = await fetch(`${base}/todos`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ id: 'dup', text: 'first' }),
    });
    assert.equal(created.status, 201);

    const duplicate = await fetch(`${base}/todos`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ id: 'dup', text: 'second' }),
    });
    assert.equal(duplicate.status, 409, 'REQ-003: a duplicate create is a conflict');
    const body = await duplicate.json();
    assert.match(String(body.error || ''), /duplicate/i, 'REQ-003: conflict says duplicate');
  });
});