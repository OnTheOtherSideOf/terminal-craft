"""Tests for raw-key -> Action mapping (no terminal required)."""

import curses

import pytest
from helpers import FakeClock

from terminalcraft import config
from terminalcraft.input import Action, InputHandler, describe_key, symbol_to_code


@pytest.fixture
def handler() -> InputHandler:
    return InputHandler()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def timed(clock: FakeClock) -> InputHandler:
    """A handler whose sense of time the test controls."""
    return InputHandler(clock=clock)


class TestDefaultBindings:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (ord("a"), Action.MOVE_LEFT),
            (ord("d"), Action.MOVE_RIGHT),
            (ord("w"), Action.JUMP),
            (ord(" "), Action.JUMP),
            (curses.KEY_UP, Action.CURSOR_UP),
            (curses.KEY_DOWN, Action.CURSOR_DOWN),
            (curses.KEY_LEFT, Action.CURSOR_LEFT),
            (curses.KEY_RIGHT, Action.CURSOR_RIGHT),
            (ord("j"), Action.MINE),
            (ord("k"), Action.PLACE),
            (ord("1"), Action.HOTBAR_1),
            (ord("5"), Action.HOTBAR_5),
            (ord("9"), Action.HOTBAR_9),
            (ord("e"), Action.INVENTORY),
            (ord("c"), Action.CRAFTING),
            (27, Action.PAUSE),
            (ord("q"), Action.QUIT),
            (curses.KEY_RESIZE, Action.RESIZE),
        ],
    )
    def test_default_binding(self, handler: InputHandler, key: int, expected: Action) -> None:
        assert handler.dispatch(key) is expected

    def test_unbound_key_maps_to_nothing(self, handler: InputHandler) -> None:
        assert handler.dispatch(ord("z")) is None

    def test_last_key_and_action_are_recorded(self, handler: InputHandler) -> None:
        assert handler.last_key is None
        assert handler.last_action is None
        handler.dispatch(ord("a"))
        assert handler.last_key == ord("a")
        assert handler.last_action is Action.MOVE_LEFT

    def test_last_key_records_unbound_keys_too(self, handler: InputHandler) -> None:
        handler.dispatch(ord("z"))
        assert handler.last_key == ord("z")
        assert handler.last_action is None


class TestSymbolToCode:
    @pytest.mark.parametrize(
        ("symbol", "expected"),
        [
            ("a", ord("a")),
            ("Z", ord("Z")),
            ("1", ord("1")),
            ("space", ord(" ")),
            ("esc", 27),
            ("up", curses.KEY_UP),
            ("down", curses.KEY_DOWN),
            ("left", curses.KEY_LEFT),
            ("right", curses.KEY_RIGHT),
        ],
    )
    def test_known_symbols(self, symbol: str, expected: int) -> None:
        assert symbol_to_code(symbol) == expected

    def test_unknown_symbol_raises(self) -> None:
        with pytest.raises(ValueError):
            symbol_to_code("hyper")


class TestCustomBindings:
    def test_rebinding_replaces_defaults(self) -> None:
        handler = InputHandler({"move_left": ("left",)})
        assert handler.dispatch(curses.KEY_LEFT) is Action.MOVE_LEFT
        assert handler.dispatch(ord("a")) is None

    def test_duplicate_binding_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            InputHandler({"move_left": ("a",), "move_right": ("a",)})

    def test_unknown_action_name_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            InputHandler({"fly": ("f",)})


class TestKeypadArrowAliases:
    """Pseudo-console terminals deliver arrows as keypad codes.

    Windows Terminal and the VS Code integrated terminal host console
    processes in ConPTY, where PDCurses reports the arrow keys as the
    numeric-keypad codes (microsoft/vscode#112405). The aliases must map
    them onto the same actions as the real arrow keys.
    """

    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (curses.KEY_A2, Action.CURSOR_UP),
            (curses.KEY_C2, Action.CURSOR_DOWN),
            (curses.KEY_B1, Action.CURSOR_LEFT),
            (curses.KEY_B3, Action.CURSOR_RIGHT),
        ],
    )
    def test_keypad_codes_map_to_cursor_actions(
        self, handler: InputHandler, key: int, expected: Action
    ) -> None:
        assert handler.dispatch(key) is expected

    def test_keypad_codes_are_recorded_as_last_key(self, handler: InputHandler) -> None:
        handler.dispatch(curses.KEY_B1)
        assert handler.last_key == curses.KEY_B1
        assert handler.last_action is Action.CURSOR_LEFT

    def test_real_arrow_codes_are_not_displaced(self, handler: InputHandler) -> None:
        # Both delivery paths must work side by side.
        assert handler.dispatch(curses.KEY_LEFT) is Action.CURSOR_LEFT
        assert handler.dispatch(curses.KEY_B1) is Action.CURSOR_LEFT
        assert handler.dispatch(curses.KEY_UP) is Action.CURSOR_UP
        assert handler.dispatch(curses.KEY_A2) is Action.CURSOR_UP

    def test_describe_key_names_the_keypad_codes(self) -> None:
        assert describe_key(curses.KEY_A2) == f"up (keypad) ({curses.KEY_A2})"
        assert describe_key(curses.KEY_B1) == f"left (keypad) ({curses.KEY_B1})"


class TestHeldKeys:
    """Curses reports key events, not key state, so "held" is emulated.

    An action counts as held for a short window after its last key event;
    the OS key repeat keeps refreshing that window while the key is down.
    """

    def test_an_action_is_held_right_after_a_press(self, timed: InputHandler) -> None:
        timed.dispatch(ord("d"))
        assert timed.is_held(Action.MOVE_RIGHT)

    def test_the_window_lasts_exactly_its_length(self, timed: InputHandler, clock: FakeClock) -> None:
        timed.dispatch(ord("d"))
        clock.advance(config.HOLD_WINDOW_SECONDS)
        assert timed.is_held(Action.MOVE_RIGHT)

    def test_the_window_expires(self, timed: InputHandler, clock: FakeClock) -> None:
        timed.dispatch(ord("d"))
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.001)
        assert not timed.is_held(Action.MOVE_RIGHT)

    def test_key_repeat_extends_the_window(self, timed: InputHandler, clock: FakeClock) -> None:
        timed.dispatch(ord("d"))
        clock.advance(config.HOLD_WINDOW_SECONDS * 0.9)
        timed.dispatch(ord("d"))  # the terminal's repeat
        clock.advance(config.HOLD_WINDOW_SECONDS * 0.9)
        assert timed.is_held(Action.MOVE_RIGHT)

    def test_other_actions_are_not_held(self, timed: InputHandler) -> None:
        timed.dispatch(ord("d"))
        assert not timed.is_held(Action.MOVE_LEFT)

    def test_nothing_is_held_before_any_input(self, handler: InputHandler) -> None:
        assert not handler.is_held(Action.MOVE_RIGHT)

    def test_held_actions_lists_only_the_live_ones(
        self, timed: InputHandler, clock: FakeClock
    ) -> None:
        timed.dispatch(ord("a"))
        timed.dispatch(ord("d"))
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.001)
        timed.dispatch(ord("d"))
        assert timed.held_actions() == [Action.MOVE_RIGHT]

    def test_the_default_clock_is_real_time(self, handler: InputHandler) -> None:
        handler.dispatch(ord("d"))
        assert handler.is_held(Action.MOVE_RIGHT)


class TestPressEdge:
    """One-shot actions fire once per press, not once per tick."""

    def test_a_press_is_reported_once(self, timed: InputHandler) -> None:
        timed.dispatch(ord("k"))
        assert timed.take_press(Action.PLACE)
        assert not timed.take_press(Action.PLACE)

    def test_a_held_key_does_not_press_again(self, timed: InputHandler) -> None:
        timed.dispatch(ord("k"))
        assert timed.take_press(Action.PLACE)
        timed.dispatch(ord("k"))  # the terminal's repeat, still one press
        assert not timed.take_press(Action.PLACE)

    def test_releasing_and_pressing_again_presses_again(
        self, timed: InputHandler, clock: FakeClock
    ) -> None:
        timed.dispatch(ord("k"))
        assert timed.take_press(Action.PLACE)
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.001)
        timed.dispatch(ord("k"))
        assert timed.take_press(Action.PLACE)

    def test_an_expired_press_is_not_reported(self, timed: InputHandler, clock: FakeClock) -> None:
        timed.dispatch(ord("k"))
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.001)
        assert not timed.take_press(Action.PLACE)

    def test_nothing_to_take_before_any_input(self, handler: InputHandler) -> None:
        assert not handler.take_press(Action.PLACE)


class TestConfigConsistency:
    def test_every_bound_action_exists(self) -> None:
        for name in config.KEY_BINDINGS:
            assert name.upper() in Action.__members__

    def test_every_bindable_action_is_bound(self) -> None:
        # RESIZE comes from the terminal itself, not from a key binding.
        bound = {name.upper() for name in config.KEY_BINDINGS}
        unbound = {
            action.name
            for action in Action
            if action is not Action.RESIZE and action.name not in bound
        }
        assert unbound == set()

    def test_default_bindings_build_without_conflicts(self) -> None:
        # Building the lookup raises on duplicates; this asserts it builds.
        InputHandler(config.KEY_BINDINGS)


class TestDescribeKey:
    def test_none(self) -> None:
        assert describe_key(None) == "(none)"

    def test_printable(self) -> None:
        assert describe_key(ord("a")) == "a (97)"

    def test_space(self) -> None:
        assert describe_key(ord(" ")) == "space (32)"

    def test_special(self) -> None:
        assert describe_key(curses.KEY_LEFT) == "left (260)"
        assert describe_key(curses.KEY_RESIZE) == f"KEY_RESIZE ({curses.KEY_RESIZE})"

    def test_unknown_code(self) -> None:
        assert describe_key(9999) == "key 9999"
