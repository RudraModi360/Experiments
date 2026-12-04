from chess_engine.board import START_FEN, parse_fen
from chess_engine.movegen import best_move, legal_moves, perft

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"


def test_start_perft_1():
    assert perft(parse_fen(START_FEN), 1) == 20


def test_start_perft_2():
    assert perft(parse_fen(START_FEN), 2) == 400


def test_start_perft_3():
    assert perft(parse_fen(START_FEN), 3) == 8902


def test_kiwipete_perft_1():
    assert perft(parse_fen(KIWIPETE), 1) == 48


def test_kiwipete_perft_2():
    assert perft(parse_fen(KIWIPETE), 2) == 2039


def test_legal_moves_are_uci():
    moves = legal_moves(parse_fen(START_FEN))
    assert len(moves) == 20
    assert "e2e4" in moves
    assert "g1f3" in moves
    assert all(len(move) in (4, 5) for move in moves)


def test_black_to_move():
    board = parse_fen("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1")
    assert perft(board, 1) == 20


def test_king_cannot_move_into_check():
    board = parse_fen("4r3/8/8/8/8/8/8/4K3 w - - 0 1")
    moves = legal_moves(board)
    assert "e1e2" not in moves
    assert "e1d1" in moves
    assert "e1f1" in moves


def test_castling_is_generated_when_legal():
    board = parse_fen("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    moves = legal_moves(board)
    assert "e1g1" in moves
    assert "e1c1" in moves


def test_castling_blocked_by_attack():
    board = parse_fen("4r3/8/8/8/8/8/8/R3K2R w KQ - 0 1")
    moves = legal_moves(board)
    assert "e1g1" not in moves


def test_best_move_is_legal():
    board = parse_fen(START_FEN)
    move = best_move(board, depth=2)
    assert move in legal_moves(board)
