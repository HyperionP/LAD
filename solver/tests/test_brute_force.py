"""Compare the solver with exhaustive search on random tiny schools."""

import random
from dataclasses import replace
from functools import cache
from itertools import combinations, product

import pytest
from helpers import need, school

from lad_solver import Group, Lesson, Room, SchoolClass, Status, Teacher, check, measure, precheck, solve
from lad_solver.changes import change_cost
from lad_solver.check import check_lesson, check_pair

DAYS, PERIODS = 2, 3


def random_school(seed):
    rng = random.Random(seed)
    every = [(d, p) for d in range(DAYS) for p in range(PERIODS)]

    def some(chance):
        return frozenset(s for s in every if rng.random() < chance)

    tight = rng.choice([0, 0.1, 0.3])
    groups = (Group("a1", "a", 10), Group("a2", "a", 10), Group("b1", "b", 10))
    rooms = [Room("1", "звичайний", 30, unavailable=some(tight / 2)), Room("2", "лаб", 30, unavailable=some(tight / 2))]

    def one(i, class_id, teacher, per_week, group):
        # Some workloads become a pair, or are held every other week.
        extra = rng.choice([{}, {}, {"doubles": per_week // 2}, {"alternate": per_week}, {"alternate": per_week % 2}])
        if extra.get("alternate") == per_week and rng.random() < 0.5:
            per_week = 0
            extra["alternate_doubles"] = extra["alternate"] // 2
        elif extra.get("alternate", 0) > 1:
            extra["alternate"] = 1
        return need(
            f"r{i}", class_id, teacher, per_week, group, **extra,
            room_type=rng.choice([None, None, "лаб"]), preferred_rooms=rng.choice([frozenset(), frozenset({"1"})]))

    requirements = [
        one(i, rng.choice(["7-А", "7-Б"]), rng.choice(["Т1", "Т2"]), rng.choice([1, 1, 2]), rng.choice([None, "b1"]))
        for i in range(rng.choice([1, 2]))
    ]
    if rng.random() < 0.7:  # Both halves study in parallel, rarely with different hours.
        class_id, hours = rng.choice(["7-А", "7-Б"]), rng.choice([1, 1, 2])
        requirements.append(one(2, class_id, "Т1", hours, "a1"))
        requirements.append(one(3, class_id, "Т2", hours if rng.random() < 0.9 else 3 - hours, "a2"))
    first = requirements[0]
    locks = [Lesson(first.id, *rng.choice(every))] if first.per_week and rng.random() < 0.3 else []
    return school(
        requirements, DAYS, PERIODS, locks=locks, rooms=rooms,
        classes=[SchoolClass(c, 20, groups, unavailable=some(tight / 3), max_per_day=rng.choice([None, None, 2])) for c in ("7-А", "7-Б")],
        teachers=[Teacher(t, some(tight), some(0.2)) for t in ("Т1", "Т2")])


def check_doubles(r, own):
    """Written independently of the checker: some disjoint pairs cover the need."""
    def pairs(week_is_none):
        items = [x for x in own if (x.week is None) == week_is_none]
        together = [
            (a, b) for a in items for b in items
            if (a.day, a.period + 1, a.room_id, a.week) == (b.day, b.period, b.room_id, b.week)]
        return min(1, len(together))  # No more than two lessons of a kind are generated.
    return pairs(True) >= r.doubles and pairs(False) >= r.alternate_doubles


def best_cost(s, cost_of=lambda s, lessons: measure(s, lessons).cost, ideal=0):
    """Lowest cost over all valid timetables, or None if there are none."""
    best = None

    def options(r):
        weekly = [Lesson(r.id, *slot, room) for slot in s.slots for room in s.room]
        alternate = [replace(x, week=week) for x in weekly for week in (0, 1)]
        weekly, alternate = ([x for x in some if not check_lesson(s, x)] for some in (weekly, alternate))
        joined = (a + b for a, b in product(combinations(weekly, r.per_week), combinations(alternate, r.alternate)))
        return [own for own in joined if check_doubles(r, own) and not check(s, own, complete=False)]

    @cache
    def clash(one, two):
        return bool(check_pair(s, one, two))

    def place(index, lessons):
        nonlocal best
        if index == len(choices):
            # The cost is cheap to rule out first; validity is always checked before use.
            cost = cost_of(s, lessons)
            if best is not None and cost >= best:
                return
            locked = all(
                any((x.requirement_id, x.slot, x.week) == (k.requirement_id, k.slot, k.week) for x in lessons)
                for k in s.locks)
            if locked and not check(s, lessons):
                best = cost
            return
        for own in choices[index]:
            if best == ideal:
                return
            if not any(clash(one, two) for one in lessons for two in own):
                place(index + 1, lessons + list(own))

    choices = sorted((options(r) for r in s.requirements), key=len)
    place(0, [])
    return best


@pytest.mark.parametrize("seed", range(60))
def test_solver_agrees_with_exhaustive_search(seed):
    s = random_school(seed)
    expected = best_cost(s)
    result = solve(s, seconds=20, workers=4, skip_precheck=True)
    if expected is None:
        assert result.status is Status.INFEASIBLE
    else:
        assert precheck(s) == []  # A precheck problem must be a real contradiction.
        assert result.status is Status.SOLVED and result.optimal
        assert result.quality.cost == expected


@pytest.mark.parametrize("seed", range(60))
def test_repair_makes_the_fewest_changes(seed):
    s, rng = random_school(seed), random.Random(1000 + seed)
    # A random timetable, usually against the rules, with a missing or an extra lesson at times.
    previous = [
        Lesson(r.id, *slot, rng.choice(["1", "2", None]), week)
        for r in s.requirements
        for week, count in ((None, r.per_week), (rng.choice([0, 1]), r.alternate))
        for slot in rng.sample(s.slots, max(0, count + rng.choice([0, 0, 0, -1, 1])))]
    expected = best_cost(s, lambda s, lessons: change_cost(s, previous, lessons), (0, 0))
    result = solve(s, seconds=20, workers=4, skip_precheck=True, previous=previous)
    if expected is None:
        assert result.status is Status.INFEASIBLE
    else:
        assert result.status is Status.SOLVED and result.optimal
        assert change_cost(s, previous, result.lessons) == expected
