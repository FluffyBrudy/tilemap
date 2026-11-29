"""Map-editor object animation preview: frame_regions / frame_span parity."""

import pygame
import pytest
from pygame import Rect


@pytest.fixture(autouse=True)
def init_pygame():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


class FakeTilemap:
    tile_size = (16, 16)
    render_scale = 1.0
    map_size = (4, 4)
    offset = (0, 0)
    initialized = True


class FakeEditor:
    def __init__(self):
        self.tilemap = FakeTilemap()


class FakeTileset:
    def __init__(self, tileset_type="object", animation=None):
        self.tileset_type = tileset_type
        self.animation = animation


def make_grid():
    from widgets.tile_grid import TileGrid

    return TileGrid(FakeEditor(), Rect(0, 0, 320, 240))


def source(grid, **kwargs):
    defaults = dict(
        obj_w=16,
        obj_h=16,
        variant_id=0,
        tileset_data=FakeTileset(),
        base_surf=pygame.Surface((64, 64), pygame.SRCALPHA),
        anim=None,
        frame_idx=0,
        tile_w=16,
        tile_h=16,
    )
    defaults.update(kwargs)
    return grid._object_frame_source(**defaults)


def test_regions_and_span_win_over_frames():
    grid = make_grid()
    anim = {
        "frame_regions": [[1, 2], [0, 0]],
        "frame_span": [2, 3],
        "frames": [3],
        "frame_count": 2,
    }
    src, out_w, out_h = source(
        grid,
        obj_w=32,
        obj_h=48,
        anim=anim,
        frame_idx=0,
    )
    assert src == Rect(16, 32, 32, 48)
    assert (out_w, out_h) == (32, 48)


def test_frame_w_h_override_draw_size():
    grid = make_grid()
    anim = {"frame_regions": [[0, 0]], "frame_span": [4, 4], "frame_w": 40, "frame_h": 56}
    src, out_w, out_h = source(grid, obj_w=64, obj_h=64, anim=anim)
    assert src == Rect(0, 0, 64, 64)
    assert (out_w, out_h) == (40, 56)


def test_default_span_rounds_up_for_non_multiple_area():
    grid = make_grid()
    anim = {"frame_regions": [[1, 0]]}
    src, out_w, out_h = source(grid, obj_w=24, obj_h=24, anim=anim)
    assert src == Rect(16, 0, 32, 32)
    assert (out_w, out_h) == (32, 32)


def test_legacy_object_slicing_unchanged():
    grid = make_grid()
    src, out_w, out_h = source(grid, obj_w=16, obj_h=16, frame_idx=3)
    assert src == Rect(48, 0, 16, 16)
    assert (out_w, out_h) == (16, 16)


def test_legacy_tile_stride_unchanged():
    grid = make_grid()
    src, out_w, out_h = source(
        grid,
        variant_id=1,
        tileset_data=FakeTileset("tile"),
        anim={"frame_stride": 2},
        frame_idx=1,
    )
    assert src == Rect(48, 0, 16, 16)
    assert (out_w, out_h) == (16, 16)
