import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import {
  createBoard,
  addCard,
  moveCard,
  removeCard,
  saveBoard,
  loadBoard,
  renderBoard,
} from '../src/board.js';

const stripAnsi = (text) => text.replace(/\x1b\[[0-9;]*m/g, '');

test('createBoard starts empty', () => {
  const board = createBoard();
  assert.deepEqual(board.columns, { todo: [], doing: [], done: [] });
  assert.equal(board.nextId, 1);
});

test('addCard creates ids and validates input', () => {
  const board = createBoard();
  const first = addCard(board, 'First');
  const second = addCard(board, 'Second', 3);
  assert.equal(first.id, 'c1');
  assert.equal(first.priority, 2);
  assert.equal(second.id, 'c2');
  assert.equal(board.columns.todo.length, 2);
  assert.throws(() => addCard(board, '  '), /title/i);
  assert.throws(() => addCard(board, 'Bad', 9), /priority/i);
});

test('moveCard moves between columns and validates', () => {
  const board = createBoard();
  const card = addCard(board, 'Move me', 1);
  const moved = moveCard(board, card.id, 'doing');
  assert.equal(moved.column, 'doing');
  assert.equal(board.columns.todo.length, 0);
  assert.equal(board.columns.doing.length, 1);
  assert.throws(() => moveCard(board, card.id, 'archive'), /column/i);
  assert.throws(() => moveCard(board, 'nope', 'done'), /unknown/i);
});

test('removeCard deletes a card', () => {
  const board = createBoard();
  const card = addCard(board, 'Delete me');
  const removed = removeCard(board, card.id);
  assert.equal(removed.id, card.id);
  assert.equal(board.columns.todo.length, 0);
  assert.throws(() => removeCard(board, card.id), /unknown/i);
});

test('saveBoard and loadBoard round-trip', () => {
  const board = createBoard();
  addCard(board, 'Persist', 3);
  moveCard(board, 'c1', 'done');
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'kanban-')), 'board.json');
  saveBoard(board, file);
  const loaded = loadBoard(file);
  assert.deepEqual(loaded, board);
});

test('renderBoard contains headers, cards and separators within width', () => {
  const board = createBoard();
  addCard(board, 'Alpha', 1);
  addCard(board, 'Beta', 2);
  moveCard(board, 'c2', 'doing');
  const rendered = renderBoard(board, 72);
  const plain = stripAnsi(rendered);
  for (const token of ['TODO', 'DOING', 'DONE', 'Alpha', 'Beta', '|']) {
    assert.ok(plain.includes(token), `missing ${token}`);
  }
  assert.ok(rendered.includes('\x1b['), 'expected ANSI colour codes');
  for (const line of plain.split('\n')) {
    assert.ok(line.length <= 72, `line too long (${line.length}): ${line}`);
  }
});
