"""Tests for the playing scene: input dispatch, mining, placing, camera.

These drive the scene directly with a fake clock, so "held" and "pressed"
are exact rather than dependent on how fast the test machine polls.
"""

from __future__ import annotations

import pytest
from helpers import DEFAULT_SURFACE, FakeClock, make_flat_world

from terminalcraft import config
from terminalcraft.entities.player import Player
from terminalcraft.game import Game, PlayingScene
from terminalcraft.input import Action, InputHandler
from terminalcraft.interaction import BlockCursor
from terminalcraft.items.inventory import Inventory
from terminalcraft.render.headless import HeadlessScreen
from terminalcraft.render.renderer import Renderer
from terminalcraft.world.blocks import AIR, DIRT, GRASS
from terminalcraft.world.world import World

DT = config.TICK_SECONDS
TICKS_TO_BREAK_GRASS = 20
"""Grass takes 0.6 s; 18 ticks is the exact count, 20 leaves headroom for
floating-point accumulation."""


def build(column: int = 10) -> tuple[PlayingScene, InputHandler, FakeClock, Renderer, HeadlessScreen]:
    """A scene on a flat world with a full-ish dirt stack."""
    clock = FakeClock()
    screen = HeadlessScreen(80, 24)
    renderer = Renderer(screen, colours=False)
    handler = InputHandler(clock=clock)
    game = Game(renderer, handler)
    world = make_flat_world()
    player = Player.spawn(world, column)
    inventory = Inventory()
    inventory.add("dirt", 8)
    # Mirror the production bootstrap so camera-follow tests start centred.
    renderer.camera.x = player.body.center_x
    renderer.camera.y = player.body.center_y
    scene = PlayingScene(
        game,
        handler,
        world,
        renderer,
        player,
        inventory,
        BlockCursor(*player.tile),
    )
    return scene, handler, clock, renderer, screen


def aim(scene: PlayingScene, x: int, y: int) -> None:
    """Point the block cursor at a tile."""
    scene.cursor.x = x
    scene.cursor.y = y


def run(scene: PlayingScene, ticks: int) -> None:
    """Advance the scene without touching the clock: keys stay held."""
    for _ in range(ticks):
        scene.update(DT)


class TestActionDispatch:
    def test_hotbar_digits_select_slots(self) -> None:
        scene, _, _, _, _ = build()
        assert scene.handle_action(Action.HOTBAR_3)
        assert scene.inventory.selected == 2

    def test_cursor_keys_step_the_cursor(self) -> None:
        scene, _, _, _, _ = build()
        x, y = scene.cursor.tile
        assert scene.handle_action(Action.CURSOR_RIGHT)
        assert scene.cursor.tile == (x + 1, y)
        assert scene.handle_action(Action.CURSOR_DOWN)
        assert scene.cursor.tile == (x + 1, y + 1)

    def test_gameplay_actions_are_claimed(self) -> None:
        scene, _, _, _, _ = build()
        for action in (Action.MOVE_LEFT, Action.JUMP, Action.MINE, Action.PLACE):
            assert scene.handle_action(action), action

    def test_unhandled_actions_fall_through(self) -> None:
        scene, _, _, _, _ = build()
        assert not scene.handle_action(Action.QUIT)
        assert not scene.handle_action(Action.INVENTORY)


class TestWalking:
    def test_held_key_walks(self) -> None:
        scene, handler, _, _, _ = build()
        start = scene.player.body.x
        handler.dispatch(ord("d"))
        run(scene, 5)
        assert scene.player.body.x == pytest.approx(start + 5 * config.WALK_SPEED * DT)

    def test_walking_stops_when_the_key_window_expires(self) -> None:
        scene, handler, clock, _, _ = build()
        handler.dispatch(ord("d"))
        run(scene, 3)
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.01)
        stopped_at = scene.player.body.x
        run(scene, 5)
        assert scene.player.body.x == pytest.approx(stopped_at)

    def test_both_directions_cancel_out(self) -> None:
        scene, handler, _, _, _ = build()
        start = scene.player.body.x
        handler.dispatch(ord("a"))
        handler.dispatch(ord("d"))
        run(scene, 4)
        assert scene.player.body.x == pytest.approx(start)


class TestJumping:
    def test_a_press_jumps(self) -> None:
        scene, handler, _, _, _ = build()
        handler.dispatch(ord("w"))
        scene.update(DT)
        assert not scene.player.body.on_ground

    def test_holding_the_key_does_not_bunny_hop(self) -> None:
        scene, handler, _, _, _ = build()
        handler.dispatch(ord("w"))
        run(scene, 40)  # clock frozen: the key is still "down"
        assert scene.player.body.on_ground


class TestMining:
    def test_holding_mine_breaks_the_block_and_collects_it(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("j"))
        run(scene, TICKS_TO_BREAK_GRASS)
        assert scene.world.get(11, DEFAULT_SURFACE) == AIR
        assert scene.inventory.count("dirt") == 9

    def test_progress_shows_before_the_block_breaks(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("j"))
        run(scene, 4)
        assert scene.mining.active
        assert scene.world.get(11, DEFAULT_SURFACE) == GRASS

    def test_releasing_the_key_starts_over(self) -> None:
        scene, handler, clock, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("j"))
        run(scene, 6)
        clock.advance(config.HOLD_WINDOW_SECONDS + 0.01)
        scene.update(DT)
        assert not scene.mining.active
        run(scene, TICKS_TO_BREAK_GRASS)
        assert scene.world.get(11, DEFAULT_SURFACE) == GRASS

    def test_moving_the_cursor_starts_over(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("j"))
        run(scene, 6)
        scene.handle_action(Action.CURSOR_RIGHT)
        scene.update(DT)
        assert scene.mining.progress == pytest.approx(DT)

    def test_air_is_not_mined(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE - 3)
        handler.dispatch(ord("j"))
        run(scene, 30)
        assert not scene.mining.active

    def test_a_full_inventory_blocks_breaking(self) -> None:
        scene, handler, _, _, _ = build()
        scene.inventory.add("dirt", config.INVENTORY_SIZE * config.MAX_STACK_SIZE)
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("j"))
        run(scene, 40)
        assert scene.world.get(11, DEFAULT_SURFACE) == GRASS
        assert not scene.mining.active

    def test_out_of_reach_blocks_mining(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE - 8)
        handler.dispatch(ord("j"))
        run(scene, 40)
        assert not scene.mining.active


class TestPlacing:
    def test_place_puts_the_selected_block_down(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE - 1)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.world.get(11, DEFAULT_SURFACE - 1) == DIRT
        assert scene.inventory.count("dirt") == 7

    def test_one_placement_per_press(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE - 1)
        handler.dispatch(ord("k"))
        handler.dispatch(ord("k"))
        scene.update(DT)
        scene.update(DT)
        assert scene.inventory.count("dirt") == 7

    def test_cannot_place_on_a_filled_tile(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.world.get(11, DEFAULT_SURFACE) == GRASS
        assert scene.inventory.count("dirt") == 8

    def test_cannot_place_inside_the_player(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, *scene.player.tile)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.world.get(*scene.cursor.tile) == AIR
        assert scene.inventory.count("dirt") == 8

    def test_cannot_place_out_of_reach(self) -> None:
        scene, handler, _, _, _ = build()
        aim(scene, 11, DEFAULT_SURFACE - 10)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.world.get(11, DEFAULT_SURFACE - 10) == AIR

    def test_empty_hand_places_nothing(self) -> None:
        scene, handler, _, _, _ = build()
        scene.inventory.select(5)  # empty slot
        aim(scene, 11, DEFAULT_SURFACE - 1)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.world.get(11, DEFAULT_SURFACE - 1) == AIR

    def test_placing_the_last_block_empties_the_slot(self) -> None:
        scene, handler, _, _, _ = build()
        while scene.inventory.count("dirt") > 1:
            scene.inventory.remove_selected(1)
        aim(scene, 11, DEFAULT_SURFACE - 1)
        handler.dispatch(ord("k"))
        scene.update(DT)
        assert scene.inventory.selected_stack() is None


class TestCameraFollow:
    def test_camera_tracks_the_player_horizontally(self) -> None:
        scene, handler, _, renderer, _ = build()
        handler.dispatch(ord("d"))
        run(scene, 10)
        assert renderer.camera.x == pytest.approx(scene.player.body.center_x)

    def test_a_jump_does_not_move_the_camera(self) -> None:
        scene, handler, _, renderer, _ = build()
        start = renderer.camera.y
        handler.dispatch(ord("w"))
        run(scene, 10)
        assert renderer.camera.y == pytest.approx(start)

    def test_a_long_fall_moves_the_camera(self) -> None:
        scene, _, _, renderer, _ = build()
        world = scene.world
        # Dig out six rows under the player so it falls past the dead zone.
        world.fill_rect(0, DEFAULT_SURFACE, world.width - 1, DEFAULT_SURFACE + 5, AIR)
        start = renderer.camera.y
        run(scene, 40)
        assert renderer.camera.y > start


class TestWorldAccess:
    def test_scene_exposes_the_world_it_edits(self) -> None:
        scene, _, _, _, _ = build()
        assert isinstance(scene.world, World)
