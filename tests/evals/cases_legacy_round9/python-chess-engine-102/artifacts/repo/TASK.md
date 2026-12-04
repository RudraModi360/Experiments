# Chess move generator and perft

Implement a legal chess move generator from FEN, plus perft and a tiny
material-search `best_move`. Use only the Python standard library.

## API

`chess_engine/board.py`:

- `parse_fen(fen)` -> a board object of your design holding at least the piece
  placement, side to move, castling rights and en-passant square.
- `START_FEN` constant for the standard starting position.

`chess_engine/movegen.py`:

- `legal_moves(board)` -> list of legal moves in UCI form (`"e2e4"`,
  `"e7e8q"`, `"e1g1"` for castling).
- `perft(board, depth)` -> number of leaf nodes at that depth.
- `best_move(board, depth=2)` -> one legal UCI move chosen by minimax with a
  simple material evaluation.

## Requirements

- Support all piece types, pawn double pushes, captures, promotions, en passant
  and castling.
- A move is legal only when it does not leave the mover's king in check.
- Castling is illegal while in check, through check, or into check.
- FEN fields: placement, side, castling, en-passant, halfmove, fullmove.
- Do not use third-party chess libraries.

## Acceptance

`tests/test_perft.py` checks standard perft counts:

- start position: 20 / 400 / 8902
- Kiwipete position: 48 / 2039

Run `python3 -m pytest -q`.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
