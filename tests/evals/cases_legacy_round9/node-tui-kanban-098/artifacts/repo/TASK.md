# Terminal kanban board (Node.js, no dependencies)

Build a small kanban board that persists to JSON and renders as an ANSI
terminal UI. Use only the Node.js standard library.

## `src/board.js`

Export:

- `createBoard()` -> `{ columns: { todo: [], doing: [], done: [] }, nextId: 1 }`.
- `addCard(board, title, priority = 2)` -> card
  `{ id: "c1", title, priority, column: "todo" }`. The id is `"c" + nextId`,
  and `nextId` is incremented. Throw `Error` for an empty title or a priority
  outside 1..3.
- `moveCard(board, id, column)` -> the moved card. Throw `Error` for an unknown
  id or a column outside todo/doing/done.
- `removeCard(board, id)` -> the removed card. Throw for an unknown id.
- `saveBoard(board, path)` / `loadBoard(path)` using `node:fs`.
- `renderBoard(board, width = 80)` -> a string with ANSI colour codes. It must
  contain the uppercase headers `TODO`, `DOING`, `DONE`, every card title, and
  a `|` separator between columns. After stripping ANSI escapes, every line
  must be at most `width` characters.

## CLI (`src/cli.js`)

```
node src/cli.js --file data/seed.json list
node src/cli.js --file data/seed.json add "Title" --priority 1
node src/cli.js --file data/seed.json move c1 doing
node src/cli.js --file data/seed.json remove c1
```

Every mutation must save the board back to `--file`. `list` prints
`renderBoard`. Unknown commands exit non-zero with a message on stderr.

Run `node --test tests/*.test.mjs`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
