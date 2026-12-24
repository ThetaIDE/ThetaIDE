"""The seeds of a method as one curve."""
import numpy as np
import pytest

from frontend.averages import PLACES, average, average_name, method_of


def curve(x, y):
    return np.array(x, dtype=float), np.array(y, dtype=float)


def test_the_mean_and_spread_are_taken_across_seeds_at_the_same_place():
    assert average([curve([0, 10], [1, 3]), curve([0, 10], [3, 7])]) == [
        (0, 2, pytest.approx(2 ** .5), 2), (10, 5, pytest.approx(8 ** .5), 2)]


def test_seeds_that_logged_at_other_steps_are_read_off_between_their_points():
    points = average([curve([0, 10], [0, 10]), curve([0, 5, 10], [2, 7, 12])])
    assert [(x, mean) for x, mean, *_ in points] == [(0, 1), (5, 6), (10, 11)]


def test_the_curve_ends_where_fewer_than_half_of_the_seeds_got():
    ahead, behind = curve([0, 10, 20], [1, 1, 100]), curve([0, 10], [1, 1])
    assert [(x, seeds) for x, _, _, seeds in average([ahead, behind, behind])] == [(0, 3), (10, 3)]
    assert [(x, seeds) for x, _, _, seeds in average([ahead, behind])] == [(0, 2), (10, 2), (20, 1)]


def test_long_histories_are_averaged_at_a_bounded_number_of_places():
    x = np.arange(20000.0)
    points = average([(x, x), (x + .5, x + 2.5)])
    assert len(points) <= PLACES and points[-1][0] == pytest.approx(19999.5, abs=1)
    for place, mean, spread, seeds in points[1:-1]:
        assert mean == pytest.approx(place + 1, abs=1e-6) and spread == pytest.approx(2 ** .5) and seeds == 2


def test_one_seed_has_no_spread_and_no_seeds_no_curve():
    assert average([curve([1, 2], [5, 6])]) == [(1, 5, 0, 1), (2, 6, 0, 1)]
    assert average([]) == average([curve([], [])]) == []


def test_a_seed_and_the_average_belong_to_the_method():
    assert method_of("ppo · seed 3") == method_of(average_name("ppo")) == method_of("ppo") == "ppo"
