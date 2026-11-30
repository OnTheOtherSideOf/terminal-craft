"""Raw curses key codes -> game actions.

Together with ``render/`` this is the only part of the game that imports
``curses``. Everything downstream sees plain :class:`Action` values, so the
input backend could later be replaced (for example with ``GetAsyncKeyState``
polling) without touching any other module.
"""

from __future__ import annotations

import curses
import time
from collections.abc import Callable, Mapping, Sequence
from enum import Enum, auto
from typing import Protocol

from . import config


class Action(Enum):
    """A game-level command, independent of the physical key that triggered it."""

    MOVE_LEFT = auto()
    MOVE_RIGHT = auto()
    JUMP = auto()
    CURSOR_UP = auto()
    CURSOR_DOWN = auto()
    CURSOR_LEFT = auto()
    CURSOR_RIGHT = auto()
    MINE = auto()
    PLACE = auto()
    HOTBAR_1 = auto()
    HOTBAR_2 = auto()
    HOTBAR_3 = auto()
    HOTBAR_4 = auto()
    HOTBAR_5 = auto()
    HOTBAR_6 = auto()
    HOTBAR_7 = auto()
    HOTBAR_8 = auto()
    HOTBAR_9 = auto()
    INVENTORY = auto()
    CRAFTING = auto()
    PAUSE = auto()
    RESIZE = auto()
    QUIT = auto()


# Binding symbols that are not their own ordinal.
_SPECIAL_SYMBOLS: dict[str, int] = {
    "space": ord(" "),
    "esc": 27,  # ESC
    "up": curses.KEY_UP,
    "down": curses.KEY_DOWN,
    "left": curses.KEY_LEFT,
    "right": curses.KEY_RIGHT,
}

# Reverse map for debug output. Kept as plain data (rather than using
# ``curses.keyname``) so key names can be shown without initialising curses,
# which also keeps the naming deterministic in tests.
_CODE_NAMES: dict[int, str] = {
    ord(" "): "space",
    27: "esc",
    curses.KEY_UP: "up",
    curses.KEY_DOWN: "down",
    curses.KEY_LEFT: "left",
    curses.KEY_RIGHT: "right",
    curses.KEY_RESIZE: "KEY_RESIZE",
    curses.KEY_A2: "up (keypad)",
    curses.KEY_C2: "down (keypad)",
    curses.KEY_B1: "left (keypad)",
    curses.KEY_B3: "right (keypad)",
}

#: Arrow keys as delivered by PDCurses inside a pseudo-console.
#:
#: Windows Terminal and the VS Code integrated terminal host console
#: processes in ConPTY, and there PDCurses reports the arrow keys as the
#: matching numeric-keypad codes instead of the ``KEY_UP``/``KEY_LEFT``/...
#: constants: up arrives as ``KEY_A2`` (keypad 8), down as ``KEY_C2``
#: (keypad 2), left as ``KEY_B1`` (keypad 4) and right as ``KEY_B3``
#: (keypad 6). Without these aliases the cursor keys silently do nothing in
#: those terminals. See microsoft/vscode#112405 for the original report.
_KEYPAD_ARROWS: dict[int, Action] = {
    curses.KEY_A2: Action.CURSOR_UP,
    curses.KEY_C2: Action.CURSOR_DOWN,
    curses.KEY_B1: Action.CURSOR_LEFT,
    curses.KEY_B3: Action.CURSOR_RIGHT,
}


def symbol_to_code(symbol: str) -> int:
    """Resolve a key-binding symbol to the raw key code a terminal sends.

    Single characters map to their ordinal (``"a"`` -> ``97``); named symbols
    (``"space"``, ``"esc"``, ``"up"``, ...) map to the matching curses key
    constant. Raises :class:`ValueError` for unknown symbols so a typo in
    ``config.KEY_BINDINGS`` fails loudly at startup.
    """
    special = _SPECIAL_SYMBOLS.get(symbol)
    if special is not None:
        return special
    if len(symbol) == 1:
        return ord(symbol)
    raise ValueError(f"unknown key symbol: {symbol!r}")


def describe_key(key: int | None) -> str:
    """Human-readable name for a raw key code, used by debug screens.

    Printable ASCII shows as the character, known special keys as their
    binding symbol, anything else as ``key <code>``.
    """
    if key is None:
        return "(none)"
    name = _CODE_NAMES.get(key)
    if name is None and 33 <= key <= 126:
        name = chr(key)
    if name is None:
        return f"key {key}"
    return f"{name} ({key})"


class KeySource(Protocol):
    """The only window method :class:`InputHandler` needs."""

    def getch(self) -> int:
        ...


class InputHandler:
    """Maps raw key codes to actions and remembers the most recent one.

    The handler is deliberately passive: :meth:`dispatch` translates one key
    code, and :meth:`poll` drains whatever the terminal currently has queued.
    Keeping the mapping here means the game loop never sees a key code, and a
    future polling-based backend only has to reimplement these two methods.

    Curses reports key *events*, never key state, so "is this key held?" is
    reconstructed from the time of the last event for that action: an action
    stays held for :data:`~terminalcraft.config.HOLD_WINDOW_SECONDS` after it
    was last seen, which the OS key-repeat keeps refreshing while the key is
    down. :meth:`is_held` answers for continuous input (walking, mining) and
    :meth:`take_press` for the press edge (jumping, placing), which fires once
    per press no matter how often the scene asks.
    """

    def __init__(
        self,
        bindings: Mapping[str, Sequence[str]] | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._code_to_action = self._build_lookup(
            config.KEY_BINDINGS if bindings is None else bindings
        )
        self._clock = clock if clock is not None else time.monotonic
        self._held: dict[Action, float] = {}
        self._fresh: set[Action] = set()
        self.last_key: int | None = None
        self.last_action: Action | None = None

    @staticmethod
    def _build_lookup(bindings: Mapping[str, Sequence[str]]) -> dict[int, Action]:
        """Build a key-code -> action table, rejecting ambiguous bindings."""
        lookup: dict[int, Action] = {curses.KEY_RESIZE: Action.RESIZE}
        for action_name, symbols in bindings.items():
            try:
                action = Action[action_name.upper()]
            except KeyError:
                raise ValueError(f"key binding for unknown action: {action_name!r}") from None
            for symbol in symbols:
                code = symbol_to_code(symbol)
                if code in lookup:
                    raise ValueError(
                        f"key {symbol!r} ({code}) is bound to both "
                        f"{lookup[code].name} and {action_name}"
                    )
                lookup[code] = action
        # Keypad arrow aliases go in last (setdefault, not assignment) so an
        # explicit binding on one of those codes always wins.
        for code, action in _KEYPAD_ARROWS.items():
            lookup.setdefault(code, action)
        return lookup

    def dispatch(self, key: int) -> Action | None:
        """Translate one raw key code, recording it as the last key seen."""
        action = self._code_to_action.get(key)
        self.last_key = key
        self.last_action = action
        if action is not None:
            self._note(action)
        return action

    def poll(self, source: KeySource) -> list[Action]:
        """Drain all queued keys from *source* and return their actions.

        Unmapped keys are still recorded (``last_key``/``last_action``) but
        produce no action.
        """
        actions: list[Action] = []
        while True:
            key = source.getch()
            if key == -1:  # curses.ERR: nothing queued
                return actions
            action = self.dispatch(key)
            if action is not None:
                actions.append(action)

    # -- held-key emulation ------------------------------------------------

    def _note(self, action: Action) -> None:
        """Record a key event for *action* and detect the press edge."""
        now = self._clock()
        if not self._held_at(action, now):
            self._fresh.add(action)
        self._held[action] = now

    def _held_at(self, action: Action, now: float) -> bool:
        last_seen = self._held.get(action)
        return last_seen is not None and now - last_seen <= config.HOLD_WINDOW_SECONDS

    def is_held(self, action: Action) -> bool:
        """True while *action* is considered held down."""
        return self._held_at(action, self._clock())

    def take_press(self, action: Action) -> bool:
        """True once per press: consuming it makes later calls return False.

        A scene calls this every tick for one-shot actions, so the press has
        to be consumed rather than merely observed.
        """
        if not self.is_held(action) or action not in self._fresh:
            return False
        self._fresh.discard(action)
        return True

    def held_actions(self) -> list[Action]:
        """Every action currently held, in a stable order (debug output)."""
        now = self._clock()
        return [action for action in Action if self._held_at(action, now)]
