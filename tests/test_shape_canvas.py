import math

import pygame
import pytest
from pygame import Rect, Surface

from widgets.ui.shape_canvas import (
    ShapeCanvas,
    is_convex_polygon,
    point_in_polygon,
    point_to_segment_distance,
    split_concave_polygon,
)


def test_is_convex_polygon():
    # Triangle is always convex
    tri = [(0.0, 0.0), (10.0, 0.0), (5.0, 10.0)]
    assert is_convex_polygon(tri) is True

    # Convex quad (square)
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert is_convex_polygon(square) is True

    # Concave polygon (dart / arrow)
    concave = [(0.0, 0.0), (10.0, 0.0), (5.0, 3.0), (10.0, 10.0), (0.0, 10.0)]
    assert is_convex_polygon(concave) is False


def test_point_in_polygon():
    poly = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert point_in_polygon((5.0, 5.0), poly) is True
    assert point_in_polygon((15.0, 5.0), poly) is False
    assert point_in_polygon((-1.0, 5.0), poly) is False


def test_point_to_segment_distance():
    a = (0.0, 0.0)
    b = (10.0, 0.0)
    dist, closest = point_to_segment_distance((5.0, 3.0), a, b)
    assert math.isclose(dist, 3.0, abs_tol=1e-4)
    assert math.isclose(closest[0], 5.0, abs_tol=1e-4)
    assert math.isclose(closest[1], 0.0, abs_tol=1e-4)


def test_shape_canvas_coords_and_zoom():
    if not pygame.get_init():
        pygame.init()

    canvas = ShapeCanvas(Rect(100, 50, 400, 300))
    canvas.offset_x = 0.0
    canvas.offset_y = 0.0
    canvas.zoom = 2.0

    # Local (10, 20) -> screen: 100 + 10*2 = 120, 50 + 20*2 = 90
    sx, sy = canvas.local_to_screen((10.0, 20.0))
    assert sx == 120
    assert sy == 90

    lx, ly = canvas.screen_to_local((120, 90))
    assert math.isclose(lx, 10.0, abs_tol=1e-3)
    assert math.isclose(ly, 20.0, abs_tol=1e-3)


def test_shape_canvas_shape_data_io():
    canvas = ShapeCanvas(Rect(0, 0, 500, 500))

    # Rectangle
    rect_data = {
        "type": "rectangle",
        "width": 48.0,
        "height": 32.0,
        "offset": (10.0, 15.0),
    }
    canvas.load_shape_data(rect_data)
    assert canvas.shape_type == "rectangle"
    assert canvas.rect_w == 48.0
    assert canvas.rect_h == 32.0
    assert canvas.rect_x == 10.0
    assert canvas.rect_y == 15.0
    saved = canvas.get_shape_data()
    assert saved["type"] == "rectangle"
    assert saved["width"] == 48.0

    # Circle
    circle_data = {"type": "circle", "radius": 20.0, "offset": (30.0, 30.0)}
    canvas.load_shape_data(circle_data)
    assert canvas.shape_type == "circle"
    assert canvas.circle_radius == 20.0
    assert canvas.circle_x == 30.0
    assert canvas.circle_y == 30.0

    # Polygon
    poly_data = {
        "type": "polygon",
        "vertices": [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)],
        "offset": (0.0, 0.0),
    }
    canvas.load_shape_data(poly_data)
    assert canvas.shape_type == "polygon"
    assert len(canvas.polygon_vertices) == 4
    out_poly = canvas.get_shape_data()
    assert len(out_poly["vertices"]) == 4


def test_shape_canvas_polygon_edge_split():
    canvas = ShapeCanvas(Rect(0, 0, 400, 400))
    canvas.offset_x = 0.0
    canvas.offset_y = 0.0
    canvas.zoom = 1.0

    poly_data = {
        "type": "polygon",
        "vertices": [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)],
        "offset": (0.0, 0.0),
    }
    canvas.load_shape_data(poly_data)

    # Hover near top edge (50, 0)
    edge = canvas._find_polygon_edge_at((50, 2))
    assert edge is not None
    idx, pt = edge
    assert idx == 0  # between 0 and 1
    assert math.isclose(pt[0], 50.0, abs_tol=1e-1)
    assert math.isclose(pt[1], 0.0, abs_tol=1e-1)


# -- Concave polygon decomposition ---------------------------------------


def _area(ring):
    total = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total / 2.0)


def test_split_l_shape_into_two_convex_pieces():
    l_shape = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    assert not is_convex_polygon(l_shape)
    pieces = split_concave_polygon(l_shape)
    assert all(is_convex_polygon(p) for p in pieces)
    assert sum(_area(p) for p in pieces) == pytest.approx(_area(l_shape))
    # Hertel-Mehlhorn style merge should recover the two rectangles.
    assert len(pieces) == 2


def test_split_star_and_comb_shapes():
    star = [
        (10, 0), (12, 7), (19, 7), (14, 11), (16, 18),
        (10, 14), (4, 18), (6, 11), (1, 7), (8, 7),
    ]
    pieces = split_concave_polygon(star)
    assert pieces and all(is_convex_polygon(p) for p in pieces)
    assert sum(_area(p) for p in pieces) == pytest.approx(_area(star))

    comb = [(0, 0), (30, 0), (30, 10), (25, 10), (25, 5), (20, 5),
            (20, 10), (15, 10), (15, 5), (10, 5), (10, 10), (5, 10),
            (5, 5), (0, 5)]
    pieces = split_concave_polygon(comb)
    assert pieces and all(is_convex_polygon(p) for p in pieces)
    assert sum(_area(p) for p in pieces) == pytest.approx(_area(comb))


def test_split_convex_input_returns_single_piece():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert split_concave_polygon(square) == [square]


def test_split_cleans_duplicates_and_collinear_points():
    noisy = [(0, 0), (0, 0), (10, 0), (20, 0), (20, 12), (20, 12), (0, 12)]
    pieces = split_concave_polygon(noisy)
    assert pieces == [[(0.0, 0.0), (20.0, 0.0), (20.0, 12.0), (0.0, 12.0)]]


def test_split_rejects_self_intersecting_and_degenerate():
    bowtie = [(0, 0), (10, 10), (10, 0), (0, 10)]
    with pytest.raises(ValueError):
        split_concave_polygon(bowtie)
    with pytest.raises(ValueError):
        split_concave_polygon([(0, 0), (10, 0), (20, 0)])  # zero area
    with pytest.raises(ValueError):
        split_concave_polygon([(0, 0), (0, 0), (0, 0)])  # one point


def test_split_preserves_clockwise_winding_input():
    cw = [(0, 20), (10, 20), (10, 10), (20, 10), (20, 0), (0, 0)]
    pieces = split_concave_polygon(cw)
    assert all(is_convex_polygon(p) for p in pieces)
    assert sum(_area(p) for p in pieces) == pytest.approx(_area(cw))
