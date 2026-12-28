# Matemortem

Matemortem reviews your chess games on your own machine and turns your
mistakes into puzzles you can replay. The name combines *mate* and
*postmortem*.

Other tools also fetch games and run Stockfish. Matemortem focuses on
classifying mistakes, with tests that pin each category to real games. It
puts missed and allowed mates in one first.

**Status:** phase 1 is done: the analysis core and a command-line tool. A
GUI, game fetching from Chess.com and an MCP server for Claude are planned.

## Mistake categories

Matemortem looks only at your own moves and checks the categories in
order. A move gets the first category that matches.

| # | Category | Rule |
|---|---|---|
| 1 | Missed mate in 1 | You had a mate in one and played something else |
| 2 | Allowed mate in 1 | After your move, the opponent has a mate in one |
| 3 | Allowed a short mate | After your move, the opponent has a forced mate in 2–3 that was not there before |
| 4 | Missed a short mate | You had a mate in 2–3, and your win chance dropped clearly |
| 5 | Hung material | Your win chance dropped clearly, and the opponent's best line wins material |
| 6 | Missed a tactic | Your win chance dropped clearly, and your best line would have won material |
| 7 | Other mistake | Your win chance dropped clearly, and no other category matches |

Categories 1 and 2 do not use the engine. They try every legal move with
[python-chess](https://python-chess.readthedocs.io/), so the results are
exact. The other categories compare your expected score, computed from the
engine evaluation with the logistic curve Lichess uses. A drop of 20
percentage points counts as clear. Comparing expected scores instead of
centipawns stops small swings in already-won positions from being flagged.

## Install

You need [uv](https://docs.astral.sh/uv/) and a
[Stockfish](https://stockfishchess.org/download/) binary.

```sh
git clone https://github.com/alan66603/Matemortem.git
cd Matemortem
uv sync
```

Point `STOCKFISH_PATH` at the Stockfish executable:

```powershell
# Windows (PowerShell)
$env:STOCKFISH_PATH = "C:\tools\stockfish\stockfish-windows-x86-64-universal.exe"
```

```sh
# Linux / macOS
export STOCKFISH_PATH=/usr/local/bin/stockfish
```

If `STOCKFISH_PATH` is not set, Matemortem looks for `stockfish` on your
`PATH`.

## Usage

```sh
uv run matemortem analyze game.pgn --color black
uv run matemortem analyze game.pgn --player your_name   # use the PGN's White/Black tags
uv run matemortem analyze game.pgn --color white --no-engine   # mate-in-1 checks only
```

Example output:

```text
Analyzing as Black, depth 18
16... Nd7           -5.99 -> +2.94        hung material (best Bxh2+)
17... Be2           +3.08 -> #1           allowed mate in 1: Qf7#
2 mistake(s)
```

Scores are from White's point of view. Add `--all` to print every move,
`--depth` to change the search depth, and `--threshold` to change the win
chance drop that counts as a mistake.

## Tests

```sh
uv run pytest
```

The test games in `tests/fixtures/` are real games with the opponents'
names removed. Tests marked `engine` need Stockfish and are skipped when
none is found. They check only that a mistake is flagged and its rough
category, not exact scores, because scores change between Stockfish
versions. CI runs every test, engine tests included, on Ubuntu and Windows.

## License

GPL-3.0-or-later. Matemortem builds on python-chess and Stockfish, which
are both GPL licensed.
