# JSON parser in C11

Implement a small, strict JSON parser and compact serialiser in C11 with no
third-party libraries. `json.h` declares the API; `json.c` is the stub you must
implement. `tests/test_json.c` is the acceptance test and `make test` builds and
runs it.

## API (already declared in `json.h`)

- `JsonValue *json_parse(const char *text, char *error, size_t error_size)`
  returns a tree or `NULL`; on failure write a short message into `error`.
- `void json_free(JsonValue *value)` frees the whole tree.
- Type/accessor helpers: `json_type`, `json_bool`, `json_number`,
  `json_string`, `json_array_length`, `json_array_get`, `json_object_size`,
  `json_object_key_at`, `json_object_value_at`, `json_object_get`.
- `int json_stringify(const JsonValue *value, char *buffer, size_t size)`
  writes compact JSON (no spaces) and returns the number of bytes written, or
  `-1` when the buffer is too small.

## Requirements

- Support objects, arrays, strings, numbers, `true`, `false`, `null`.
- Strings: escapes `\" \\ \/ \b \f \n \r \t` and `\uXXXX` (encode the
  code point as UTF-8; reject lone surrogates).
- Numbers: optional sign, integer part, optional fraction and exponent;
  parse with `strtod` semantics.
- Reject trailing garbage, unclosed containers, bad escapes, and control
  characters inside strings.
- Object key order must be preserved by `json_object_key_at` and by
  `json_stringify`.
- No memory leaks (the tests run under normal execution; free everything).

Run `make test`; it must print `OK` and exit 0.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
