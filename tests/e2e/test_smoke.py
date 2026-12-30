"""End-to-end: the GUI in a real browser, without an engine.

Skipped unless Playwright and its Chromium are installed
(`uv run playwright install chromium`).
"""

import socket
import threading
import time

import pytest

from tests.conftest import FIXTURES

pytestmark = pytest.mark.e2e

sync_api = pytest.importorskip("playwright.sync_api")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def e2e_db(tmp_path_factory):
    return tmp_path_factory.mktemp("e2e") / "e2e.db"


@pytest.fixture(scope="module")
def server(e2e_db):
    import uvicorn

    from matemortem.web.app import create_app

    app = create_app(e2e_db, use_engine=False)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not srv.started:
        if time.time() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    srv.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - browser missing or cannot start
            pytest.skip(f"Chromium not available: {exc}")
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    yield pg
    pg.close()
    assert errors == [], errors


def _square(page, holder, square, flipped=False):
    box = page.locator(f"{holder} .mm-board").bounding_box()
    size = box["width"] / 8
    f, r = "abcdefgh".index(square[0]), int(square[1])
    col, row = (7 - f, r - 1) if flipped else (f, 8 - r)
    return box["x"] + (col + 0.5) * size, box["y"] + (row + 0.5) * size


def _drag(page, holder, a, b, flipped=False):
    page.mouse.move(*_square(page, holder, a, flipped))
    page.mouse.down()
    page.mouse.move(*_square(page, holder, b, flipped), steps=6)
    page.mouse.up()


def _open_review(page, server, game_id):
    """Open a game's review once the worker is done with it. It stores the moves one
    by one as it analyzes them, so a review opened early holds only the first few."""
    for _ in range(300):
        status = page.evaluate(
            """async (id) => {
                const { api } = await import('/static/js/api.js');
                return (await api.get(`/api/games/${id}`)).status;
            }""",
            game_id,
        )
        if status == "done":
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError(f"game {game_id} is still {status}")
    page.goto(server + f"#/games/{game_id}")
    page.wait_for_selector(".mm-movelist .mv")


def test_import_review_and_drill(server, page):
    page.goto(server + "#/games")
    page.locator(".mm-gear").click()
    page.wait_for_selector("#set-language")
    page.locator("#set-language").select_option("en")
    page.get_by_role("button", name="儲存").click()
    page.wait_for_selector("text=Settings")

    # Import game 3 by pasting it.
    page.goto(server + "#/games")
    page.get_by_text("Paste PGN").click()
    page.locator(".mm-pgn").fill((FIXTURES / "game3.pgn").read_text())
    page.locator(".mm-import select").select_option("white")
    page.get_by_role("button", name="Import").click()
    page.wait_for_selector("text=1 new")
    page.wait_for_selector(".mm-state.done", timeout=30000)

    # Review: the four missed mates are listed; jumping to one shows the arrows.
    page.locator(".mm-table tbody tr").first.click()
    chips = page.locator(".mm-mistake-chips button")
    chips.first.wait_for()
    assert chips.count() == 4
    page.get_by_role("button", name="52. Bd4+ Missed mate in 1").click()
    assert "Qc7#" in page.locator(".mm-info").inner_text()
    assert page.locator(".mm-review-board .mm-arrow").count() == 2

    # Drill: repeat the game move (wrong), then play the mate (right).
    page.goto(server + "#/drills")
    page.wait_for_selector(".mm-prompt")
    assert "move 52" in page.locator(".mm-drill-side").inner_text()
    _drag(page, ".mm-drill-board", "e5", "d4")
    page.wait_for_selector(".mm-bad")
    page.get_by_role("button", name="Try again").click()
    _drag(page, ".mm-drill-board", "c4", "c7")
    page.wait_for_selector(".mm-good")
    assert "Qc7#" in page.locator(".mm-drill-side").inner_text()


def test_free_board_moves_and_setup(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    _drag(page, ".mm-free-board", "e2", "e4")
    _drag(page, ".mm-free-board", "e7", "e5")
    assert page.locator(".mm-moves-text").inner_text() == "1. e4 e5"
    page.get_by_role("button", name="Take back").click()
    assert page.locator(".mm-moves-text").inner_text() == "1. e4"


def test_board_follows_the_window_size(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-board .mm-piece")
    sizes = []
    for width, height in [(1600, 1000), (1100, 700), (420, 800)]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(100)
        box = page.locator(".mm-board").bounding_box()
        assert box["y"] + box["height"] <= height, (width, height, box)
        assert box["x"] + box["width"] <= width, (width, height, box)
        no_hscroll = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert no_hscroll, (width, height)
        sizes.append(box["width"])
    assert sizes[0] > sizes[1] > sizes[2]
    # Moves still land on the right squares after resizing.
    _drag(page, ".mm-free-board", "g1", "f3")
    assert page.locator(".mm-moves-text").inner_text() == "1. Nf3"


def test_free_board_game_survives_leaving_and_reloading(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    _drag(page, ".mm-free-board", "d2", "d4")
    _drag(page, ".mm-free-board", "g8", "f6")
    page.goto(server + "#/drills")
    page.wait_for_selector(".mm-drills")
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    assert page.locator(".mm-moves-text").inner_text() == "1. d4 Nf6"
    page.reload()
    page.wait_for_selector(".mm-free-side .mm-prompt")
    assert page.locator(".mm-moves-text").inner_text() == "1. d4 Nf6"
    # The restored game is still playable.
    _drag(page, ".mm-free-board", "c2", "c4")
    assert page.locator(".mm-moves-text").inner_text() == "1. d4 Nf6 2. c4"


def test_header_fetch_and_gear_buttons(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-fetch")
    # The gear's teeth turn on hover; the pawn in the middle does not.
    assert page.locator(".mm-gear svg path").count() == 2
    # No username yet: the fetch button sends you to settings to enter one.
    page.locator(".mm-fetch").click()
    page.wait_for_selector("#set-language")
    assert page.evaluate("location.hash") == "#/settings"
    assert page.locator(".mm-gear").get_attribute("class").split().count("active") == 1


def test_send_self_play_for_analysis_and_favourite_it(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    for a, b in [("f2", "f3"), ("e7", "e5"), ("g2", "g4"), ("b8", "c6")]:
        _drag(page, ".mm-free-board", a, b)
    page.locator(".mm-export").click()  # unfinished games are fine
    page.wait_for_selector(".mm-side-mistakes", timeout=30000)
    sides = page.locator(".mm-side-mistakes").all_inner_texts()
    assert len(sides) == 2 and "g4" in sides[0] and "Nc6" in sides[1]
    page.locator(".mm-review-title .mm-star").click()

    page.goto(server + "#/games")
    page.wait_for_selector(".mm-tabs")
    page.locator(".mm-tabs button").nth(2).click()  # favourites
    page.wait_for_selector(".mm-table tbody tr")
    assert page.locator(".mm-table tbody tr").count() == 1
    page.locator(".mm-tabs button").nth(0).click()  # online games: the export is not there
    page.wait_for_timeout(500)
    assert "f3" not in page.locator(".mm-games").inner_text()


def test_delete_a_local_game(server, page):
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    _drag(page, ".mm-free-board", "a2", "a4")
    page.locator(".mm-export").click()
    page.wait_for_selector(".mm-delete-game")
    game_id = page.evaluate("location.hash").rsplit("/", 1)[-1]
    page.locator(".mm-delete-game").click()
    page.locator(".modal.show .mm-confirm-ok").click()  # the confirmation dialog
    page.wait_for_url("**#/games")
    page.locator(".mm-tabs button").nth(1).click()
    page.wait_for_timeout(500)
    page.wait_for_selector(".mm-table, .mm-games p")
    assert f"#{game_id}" not in page.locator(".mm-games").inner_text()
    # Online games have no delete button.
    page.locator(".mm-tabs button").nth(0).click()
    page.wait_for_timeout(500)
    assert page.locator(".mm-delete").count() == 0


def test_theme_follows_the_system_and_the_setting(server, page):
    page.emulate_media(color_scheme="dark")
    page.goto(server + "#/settings")
    page.wait_for_selector("#set-theme")
    theme = "document.documentElement.dataset.bsTheme"
    assert page.evaluate(theme) == "dark"
    page.locator("#set-theme").select_option("light")
    assert page.evaluate(theme) == "light"
    page.reload()
    page.wait_for_selector("#set-theme")
    assert page.evaluate(theme) == "light"  # kept, and set before the page draws
    page.locator("#set-theme").select_option("auto")
    assert page.evaluate(theme) == "dark"


def test_broken_modules_show_a_hint_not_a_blank_page(server, page):
    # Simulate a stale or broken module: the app never starts.
    page.route(
        "**/static/js/app.js",
        lambda route: route.fulfill(body="import './nope.js';", content_type="text/javascript"),
    )
    page.goto(server)
    page.wait_for_selector(".alert-warning", timeout=10000)
    assert "Ctrl+F5" in page.locator(".alert-warning").inner_text()


def test_free_board_grades_each_move(server, page):
    import json

    calls = []

    def grade(route):
        body = json.loads(route.request.post_data)
        calls.append(body["uci"])
        if body["uci"] == "e2e4":
            reply = {
                "grade": "best",
                "drop": 0.0,
                "san": "e4",
                "best_uci": "e2e4",
                "best_pv": ["e4", "e5"],
            }
        else:
            reply = {
                "grade": "blunder",
                "drop": 41.5,
                "san": "f6",
                "best_uci": "e7e5",
                "best_pv": ["e5", "Nf3"],
            }
        reply.update(eval_before="+0.30", eval_after="+4.10", white_win=90.0)
        route.fulfill(json=reply)

    page.route("**/api/engine/grade", grade)
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    page.get_by_role("button", name="New game").click()
    _drag(page, ".mm-free-board", "e2", "e4")
    page.wait_for_selector(".mm-marker.grade-best")
    _drag(page, ".mm-free-board", "f7", "f6")
    marker = page.wait_for_selector(".mm-marker.grade-blunder")
    assert marker.inner_text() == "??"
    line = page.locator(".mm-grade-line").inner_text()
    assert "1... f6" in line and "Blunder" in line and "−42%" in line and "Best was e5" in line
    assert page.locator(".mm-moves-text").inner_text() == "1. e4★ f6??"
    assert page.locator(".mm-arrow.best").count() == 1
    assert calls == ["e2e4", "f7f6"]

    # Grades come back with the game, without asking the engine again.
    page.reload()
    page.wait_for_selector(".mm-marker.grade-blunder")
    assert calls == ["e2e4", "f7f6"]

    # Switched off, the marks go away; a take-back drops the grade of that move.
    page.locator("#mm-grade-on").uncheck()
    assert page.locator(".mm-marker").count() == 0
    assert page.locator(".mm-moves-text").inner_text() == "1. e4 f6"
    page.locator("#mm-grade-on").check()
    page.get_by_role("button", name="Take back").click()
    page.wait_for_selector(".mm-marker.grade-best")
    assert page.locator(".mm-moves-text").inner_text() == "1. e4★"


def test_hint_against_the_engine(server, page):
    page.route(
        "**/api/engine/eval",
        lambda route: route.fulfill(json={"eval": "+0.30", "white_win": 53.0, "pv": ["e4", "e5"]}),
    )
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    page.locator(".mm-tabs button").nth(1).click()  # play the engine
    page.locator("#mm-play-as").select_option("w")
    page.locator(".mm-hint").click()
    page.wait_for_selector(".mm-arrow.best", state="attached")
    assert "e4 e5" in page.locator(".mm-free-side").inner_text()


def test_what_if_line_in_a_review(server, page):
    import json

    grades = {"f1c4": "best", "g8f6": "good", "d7d6": "blunder"}

    def grade(route):
        uci = json.loads(route.request.post_data)["uci"]
        g = grades.get(uci, "good")
        route.fulfill(
            json={
                "grade": g,
                "drop": 35.0 if g == "blunder" else 0.0,
                "san": "?",
                "best_uci": "g8f6",
                "best_pv": ["Nf6"],
                "eval_before": "+0.30",
                "eval_after": "+3.00" if g == "blunder" else "+0.30",
                "white_win": 60.0,
            }
        )

    page.route("**/api/engine/grade", grade)
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    game_id = page.evaluate(
        """async () => {
            const { api } = await import('/static/js/api.js');
            const start = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
            const r = await api.post('/api/games/free',
                {uid: 'what-if', start_fen: start, moves: ['e4', 'e5', 'Nf3', 'Nc6']});
            return r.id;
        }"""
    )
    _open_review(page, server, game_id)
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")  # after 1... e5

    _drag(page, ".mm-review-board", "f1", "c4")
    page.wait_for_selector(".mm-marker.grade-best")
    assert page.locator(".mm-sim-banner").is_visible()
    _drag(page, ".mm-review-board", "g8", "f6")
    page.wait_for_selector(".mm-variation .mv:has-text('Nf6')")
    assert page.locator(".mm-variation").inner_text().split() == ["2.", "Bc4★", "Nf6"]

    # Going back one move and playing another replaces the rest of the line.
    page.keyboard.press("ArrowLeft")
    _drag(page, ".mm-review-board", "d7", "d6")
    page.wait_for_selector(".mm-marker.grade-blunder")
    assert page.locator(".mm-variation").inner_text().split() == ["2.", "Bc4★", "d6??"]
    assert "Best was Nf6" in page.locator(".mm-grade-line").inner_text()
    assert page.locator(".mm-arrow.best").count() == 1

    # Back to the game: the line is gone and the game is as it was.
    page.locator(".mm-sim-exit").click()
    assert page.locator(".mm-variation").count() == 0
    assert page.locator(".mm-movelist .mv.active").inner_text() == "e5"
    page.keyboard.press("ArrowRight")
    assert page.locator(".mm-movelist .mv.active").inner_text() == "Nf3"

    # Esc leaves a line too.
    _drag(page, ".mm-review-board", "b8", "c6")
    page.wait_for_selector(".mm-variation")
    page.keyboard.press("Escape")
    assert page.locator(".mm-variation").count() == 0
    assert page.locator(".mm-movelist .mv.active").inner_text() == "Nf3"


def test_moves_in_a_review_do_not_scroll_the_page(server, page):
    page.set_viewport_size({"width": 390, "height": 700})
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    game_id = page.evaluate(
        """async () => {
            const { api } = await import('/static/js/api.js');
            const start = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
            const moves = ['e4', 'e5', 'Nf3', 'Nc6', 'Bb5', 'a6', 'Ba4', 'Nf6', 'O-O', 'Be7'];
            return (await api.post('/api/games/free', {uid: 'scroll', start_fen: start, moves})).id;
        }"""
    )
    _open_review(page, server, game_id)
    for _ in range(6):
        page.keyboard.press("ArrowRight")
    _drag(page, ".mm-review-board", "e1", "g1")  # what-if: castle now
    page.wait_for_selector(".mm-variation")
    _drag(page, ".mm-review-board", "g8", "f6")
    page.wait_for_selector(".mm-variation .mv:has-text('Nf6')")
    assert page.evaluate("scrollY") == 0


def test_a_late_grade_does_not_drop_a_piece_being_dragged(server, page):
    pending = []
    page.route("**/api/engine/grade", pending.append)  # answered by hand below
    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    game_id = page.evaluate(
        """async () => {
            const { api } = await import('/static/js/api.js');
            const start = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
            const r = await api.post('/api/games/free',
                {uid: 'late-grade', start_fen: start, moves: ['e4', 'e5']});
            return r.id;
        }"""
    )
    _open_review(page, server, game_id)
    page.keyboard.press("End")
    _drag(page, ".mm-review-board", "g1", "f3")
    page.wait_for_selector(".mm-variation")
    while not pending:
        page.wait_for_timeout(50)

    # Pick up a black piece, and let the grade of Nf3 come back mid-drag.
    page.mouse.move(*_square(page, ".mm-review-board", "b8"))
    page.mouse.down()
    page.mouse.move(*_square(page, ".mm-review-board", "b7"), steps=3)
    pending.pop().fulfill(
        json={
            "grade": "best",
            "drop": 0.0,
            "san": "Nf3",
            "best_uci": "g1f3",
            "best_pv": ["Nf3"],
            "eval_before": "+0.30",
            "eval_after": "+0.30",
            "white_win": 55.0,
        }
    )
    page.wait_for_selector(".mm-marker.grade-best")
    page.mouse.move(*_square(page, ".mm-review-board", "c6"), steps=3)
    page.mouse.up()
    page.wait_for_selector(".mm-variation .mv:has-text('Nc6')")


def test_comments_from_claude_show_in_the_review(server, e2e_db, page):
    from matemortem import db

    page.goto(server + "#/free")
    page.wait_for_selector(".mm-free-side .mm-prompt")
    game_id = page.evaluate(
        """async () => {
            const { api } = await import('/static/js/api.js');
            const start = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
            const moves = ['f3', 'e5', 'g4', 'Qh4#'];
            const body = {uid: 'comments', start_fen: start, moves};
            return (await api.post('/api/games/free', body)).id;
        }"""
    )
    # The worker has no engine here, but it still stores the moves, one by one.
    conn = db.connect(e2e_db)
    for _ in range(300):
        if db.get_game(conn, game_id)["status"] == "done":
            break
        time.sleep(0.1)
    db.save_comment(
        conn,
        game_id,
        None,
        "Two pawn moves opened the king.\n\n- f3 weakened e1-h4\n- g4 let the queen in",
    )
    db.save_comment(conn, game_id, 2, "<b>g4??</b> allows Qh4#.")
    conn.close()

    page.goto(server + f"#/games/{game_id}")
    card = page.wait_for_selector(".mm-comment")
    assert "Comment by Claude" in card.inner_text()
    assert page.locator(".mm-comment li").count() == 2
    assert page.locator(".mm-movelist .mm-has-comment").count() == 1
    # The move comment shows on its move, as text, never as HTML.
    page.locator(".mm-movelist .mv", has_text="g4").click()
    move_note = page.locator(".mm-info .mm-comment")
    assert move_note.inner_text().endswith("<b>g4??</b> allows Qh4#.")
    assert page.locator(".mm-info .mm-comment b").count() == 0
    move_note.locator(".mm-comment-delete").click()
    page.wait_for_function("!document.querySelector('.mm-info .mm-comment')")
    assert page.locator(".mm-movelist .mm-has-comment").count() == 0
    page.reload()
    page.wait_for_selector(".mm-comment")
    assert page.locator(".mm-comment").count() == 1  # the game comment stays
