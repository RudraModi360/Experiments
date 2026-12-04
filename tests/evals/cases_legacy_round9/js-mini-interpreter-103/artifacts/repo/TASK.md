# A small programming language interpreter in JavaScript

Implement a lexer, parser and tree-walking interpreter for a small language.
Use only the Node.js standard library. The public entry point is
`src/interpreter.js`:

```js
import { run } from './src/interpreter.js';
const { output, variables } = run(source);
```

`output` is the list of strings printed by `print`, and `variables` is the
final global environment.

## Language

- Statements end with `;`.
- `let name = expr;` declares a variable.
- `name = expr;` reassigns an existing variable.
- `print(expr);` appends the value to `output`.
- Blocks `{ ... }`, `if (cond) { ... } else { ... }`, `while (cond) { ... }`.
- `fn name(a, b) { ... }` defines a function; `return expr;` returns.
- Expressions: `+ - * / %`, unary `-`, `!`, comparisons
  `== != < <= > >=`, logical `&& ||`, parentheses, numbers, double-quoted
  strings, `true`, `false`, `null`, identifiers and calls `f(a, b)`.
- `//` starts a line comment.
- `+` concatenates when either operand is a string.
- Truthiness: `false`, `null`, `0` and `""` are falsy; everything else is
  truthy.

## Values and errors

- `print` renders numbers without a trailing `.0`, booleans as `true`/`false`,
  `null` as `null`, strings as-is.
- Reading an undefined variable or calling an undefined function throws an
  `Error` whose message contains `undefined`.
- A syntax error throws an `Error` whose message contains `parse`.

## Files

- `src/lexer.js`, `src/parser.js`, `src/interpreter.js` (stubs).
- `tests/interpreter.test.mjs` (acceptance tests).

Run `node --test tests/*.test.mjs`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
