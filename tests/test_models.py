from ui_sentinel.models import Box


def test_intersection_area_of_overlapping_boxes():
    assert Box(0, 0, 10, 10).intersection_area(Box(5, 5, 10, 10)) == 25


def test_touching_boxes_do_not_intersect():
    # Sharing an edge is not an overlap.
    assert not Box(0, 0, 10, 10).intersects(Box(10, 0, 10, 10))


def test_contains_and_expanded():
    outer = Box(0, 0, 100, 100)
    assert outer.contains(Box(10, 10, 20, 20))
    assert not outer.contains(Box(90, 90, 20, 20))
    # 1px tolerance makes an exact-edge child count as contained.
    assert Box(10, 10, 20, 20).expanded(1).contains(Box(9.5, 9.5, 21, 21))


def test_expanded_grows_every_side_by_the_margin():
    assert Box(10, 20, 30, 40).expanded(3) == Box(7, 17, 36, 46)


def test_area_of_a_degenerate_box_is_zero():
    assert Box(0, 0, -5, 10).area == 0 and Box(0, 0, 4, 5).area == 20
