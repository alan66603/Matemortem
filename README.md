# Matemortem

Matemortem reviews your chess games on your own machine and turns your
mistakes into puzzles you can replay. The name combines *mate* and
*postmortem*.

Other tools also fetch games and run Stockfish. Matemortem focuses on
classifying mistakes, with tests that pin each category to real games. It
puts missed and allowed mates in one first.

**Status:** phases 1 to 4 are done. Matemortem fetches games from
Chess.com or pasted PGN and analyzes them in the background. A local GUI
has three modes: review, drills built from your own mistakes, and a free
board. An [MCP server](#mcp-server-for-claude) lets Claude read your
analyzed games and weaknesses and write comments that the GUI shows.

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

You need [uv](https://docs.astral.sh/uv/) (it fetches Python 3.11 or newer
if you do not have it) and a [Stockfish](https://stockfishchess.org/download/)
binary.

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

## GUI

```sh
uv run matemortem serve          # opens http://127.0.0.1:8631/ in your browser
```

If port 8631 is taken, use `serve --port 9000`, or make it permanent with
`matemortem config set port 9000`.

The GUI comes in Traditional Chinese and English, in light and dark themes
(following the system by default); change either in Settings, behind the
gear at the top right. It runs only on your machine: the server listens on 127.0.0.1,
refuses requests from other sites, and analyzes queued games in the
background while it runs.

- **Games**: the games list (see below) and the review of each game: move
  list, evaluation bar and graph, mistake markers, and for each mistake the move played and the best move as arrows. Use ← and
  → to step through moves, ↑ and ↓ to jump between mistakes, B to show the
  best move, and F to flip the board. To try another move, drag a piece:
  this starts a what-if line from the position shown, where you play both
  sides and each move is graded as on the free board (below). The line
  shows under its branch point in the move list; ← and → step through it,
  and **Back to the game** (or Esc) drops it and returns to where it
  branched. What-if lines are not saved and never change the game.
- **Drills**: every mistake of yours becomes a puzzle. Drag a piece to
  answer. A wrong answer plays the opponent's refutation, then you can
  retry or see the solution. Mate-in-one drills are checked without the
  engine and come first. The other drills accept a move that keeps your
  win chance within 10 points of the best move; if the best move mates,
  your move must mate too, at most two moves slower. Drills are scheduled
  in boxes: a first-try correct answer brings a drill back after 1, 3, 7,
  14, then 30 days, and a miss brings it back in 10 minutes.
- **Free board**: play both sides and ask for an analysis, play Stockfish
  at levels 1 to 8, or set up a position piece by piece or from FEN. The
  lowest levels blunder on purpose, because Stockfish cannot limit its
  rating below about 1320.

### Games list, favourites and free-board games

The games list has three tabs: online games (fetched or pasted), local games
(sent from the free board) and favourites (click ☆ on any game). Each tab
can be filtered by result, sorted by date or number of mistakes, and
searched by Matemortem id (`12` or `#12`), Chess.com game id or link, or
player name.

On the free board, **Send for analysis** stores the current game, finished
or not, and opens its review. A game against the engine is analyzed for
your side; a game against yourself is analyzed for both sides, with each
side's mistakes counted apart. Local games never become drills.

While you play on the free board, Stockfish also grades each move (every
move against yourself, only yours against the engine) by how much it cut
the mover's chance of winning: ★ best (the engine's first choice), ✓ good
(under 10%), ?! inaccuracy (10–20%), ? mistake (20–30%) and ?? blunder (30%
or more). The mistake step is the same 20% that makes a drill in an
analyzed game. Unless the move was the best, a line names the best move and
its continuation; for anything worse than good an arrow shows it too. Against
the engine, the light-bulb button gives a hint for your own move. Grades are
saved with the game; the **Grade every move** switch turns them off.

## Command line

### Keep your games in a database

```sh
uv run matemortem config set username your_name
uv run matemortem fetch              # last 3 months the first time, then only new games
uv run matemortem fetch --all        # whole history
uv run matemortem import games.pgn   # a PGN file, may hold several games
uv run matemortem import -           # paste PGN, then end with Ctrl-D (Ctrl-Z Enter on Windows)
uv run matemortem worker             # analyze everything waiting in the queue
uv run matemortem games              # list games: id, date, status, your side, mistakes
uv run matemortem show 12            # mistakes in game 12
```

Matemortem fetches games through Chess.com's public API with your
username only. It never asks for a login. Requests are sent one at a
time, and months already fetched are checked with their ETag. The API can
lag up to about 12 hours, so use `import` for a game you just played.
Matemortem keeps standard chess only, and it recognizes a game that was
both fetched and pasted as the same game.

Requests to Chess.com carry the User-Agent `Matemortem/<version>`. To add
contact details, as Chess.com suggests, run
`matemortem config set contact <how to reach you>`.

`worker` saves each move as soon as it is analyzed. If you stop it with
Ctrl-C, the unfinished game goes back to the queue. Run
`worker --retry-failed` to retry games that failed, and
`worker --reanalyze ID ...` to analyze games again, for example after
changing `--depth`.

By default the database is stored in your user data folder
(`%LOCALAPPDATA%\Matemortem\matemortem.db` on Windows,
`~/.local/share/Matemortem/matemortem.db` on Linux). Set `MATEMORTEM_DB`
or pass `--db` to use another file.

### Analyze a single PGN without storing it

```sh
uv run matemortem analyze game.pgn --color black
uv run matemortem analyze game.pgn --player your_name          # use the PGN's White/Black tags
uv run matemortem analyze game.pgn --color white --no-engine   # mate-in-1 checks only
```

Example output:

```text
Analyzing as Black, depth 18
16... Nd7           -5.99 -> +2.94        hung material (best Bxh2+)
17... Be2           +3.08 -> #1           allowed mate in 1: Qf7#
2 mistake(s)
```

Scores are from White's point of view. `analyze` and `worker` take
`--depth` to change the search depth, `--threshold` to change the win
chance drop that counts as a mistake, and `--no-engine`. `analyze --all`
prints every move.

## MCP server for Claude

`matemortem mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io)
server over stdio, so Claude can review your games with you. Matemortem's
rule holds here too: the program works out every fact (legal moves,
evaluations, mistake categories, mates in one), and Claude only explains
them. Claude is told not to read positions from a FEN itself, because
language models misread boards.

| Tool | What it gives Claude |
|---|---|
| `list_games` | Your games, filtered and searched as in the GUI |
| `get_game` | One game's review: your mistakes with evaluations, the best line and the opponent's best reply, and saved comments (every move with `all_moves`) |
| `weakness_stats` | Mistakes by category, game phase (per 100 moves), month and time control; drill accuracy and the most-missed drills |
| `get_drills` | Drills with their recent answers |
| `describe_position` | Exact facts about a position: legal moves, checks, captures, mates in one, the opponent's mate threats, material, loose pieces |
| `evaluate` | Stockfish's view of a position, or of one move from it ("what if I had played X?"), graded like the free board |
| `save_comment` / `delete_comment` | Claude's comment on a game or a move, shown in the GUI's review and after the drill made from that move |

Comments are the only thing Claude can write: it cannot change or delete
games, analysis or drills. A new comment on the same game or move replaces
the old one. Two prompts, `review_game` and `weakness_report`, start the
common requests. The server opens the same database as the GUI, and both
can run at once.

### Claude Code

From the Matemortem folder, add the server for all your projects:

```sh
claude mcp add matemortem --scope user -- uv run --directory "$PWD" matemortem mcp
```

Then ask Claude, for example, "review my last loss in Matemortem" or "what
are my biggest weaknesses this month?". Run `/mcp` in Claude Code to check
that the server is connected.

`evaluate` uses the same Stockfish as the GUI (the `stockfish` setting, then
`STOCKFISH_PATH`, then `PATH`). Without Stockfish everything else still
works; add `--no-engine` after `mcp` to turn `evaluate` off. To use another
database, put `--db path/to/file.db` before `mcp`.

### Claude Desktop

Add this to `claude_desktop_config.json` (Settings, Developer, Edit Config),
with your own path to the Matemortem folder, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "matemortem": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\Matemortem", "matemortem", "mcp"]
    }
  }
}
```

If Matemortem lives in WSL while Claude Desktop runs on Windows, start it
through WSL instead: `"command": "wsl.exe"` with
`"args": ["-e", "bash", "-lc", "cd ~/Matemortem && uv run matemortem mcp"]`.

## Tests

```sh
uv run pytest
```

The test games in `tests/fixtures/` are real games with the opponents'
names removed. Tests never touch the network: the Chess.com client runs
against a fake API that mimics real responses. Tests marked `engine` need
Stockfish and are skipped when none is found. They check only that a
mistake is flagged and its rough category, not exact scores, because
scores change between Stockfish versions. CI runs every test, engine
tests included, on Ubuntu and Windows.

The GUI has an end-to-end smoke test in `tests/e2e` that runs in Chromium
through Playwright. Install the browser with
`uv run playwright install chromium`; without it, the test is skipped.

## License

GPL-3.0-or-later. Matemortem builds on python-chess and Stockfish, which
are both GPL licensed. The GUI includes these third-party files:

- `chess.js` 1.4.0 by Jeff Hlywa, BSD-2-Clause
  (`src/matemortem/web/static/vendor/chess.js.LICENSE`)
- the cburnett piece set by Colin M.L. Burnett, GPLv2+
  (`src/matemortem/web/static/pieces/cburnett/NOTICE.md`)
- Bootstrap 5.3.9 by the Bootstrap Authors, MIT
  (`src/matemortem/web/static/vendor/bootstrap/LICENSE`)
- Bootstrap Icons 1.13.2 by the Bootstrap Authors, MIT
  (`src/matemortem/web/static/vendor/bootstrap-icons/LICENSE`)
