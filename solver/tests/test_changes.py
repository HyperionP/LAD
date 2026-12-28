"""Rescheduling with as few changes as possible."""

from dataclasses import replace

from helpers import grid, need, school, slots

from lad_solver import Lesson, Room, SchoolClass, Status, Teacher, check, compare, solve
from lad_solver.sample import sample_school


def repair(s, previous, **options):
    result = solve(s, seconds=20, workers=4, previous=previous, **options)
    assert result.status is Status.SOLVED and result.optimal
    return compare(previous, result.lessons), result


def test_valid_timetable_stays_as_it_is_even_if_wishes_could_be_met_better():
    s = school([need("x", preferred_rooms=frozenset({"2"}))], periods=3)
    changes, _ = repair(s, [Lesson("x", 0, 2, "1")])
    assert changes == compare([], [])


def test_only_the_lesson_that_must_move_is_moved():
    s = school([need("x"), need("y", teacher="Т2"), need("z", teacher="Т3")], days=2, teachers=[Teacher("Т3", slots((0, 2)))])
    changes, _ = repair(s, [Lesson("x", 0, 0, "1"), Lesson("y", 0, 1, "1"), Lesson("z", 0, 2, "1")])
    assert [(a.requirement_id, a.slot, b.day) for a, b in changes.moved] == [("z", (0, 2), 1)]


def test_two_moves_are_better_than_a_gap_for_the_class():
    s = school([need(i, teacher=f"Т{i}") for i in "xyz"], periods=4, teachers=[Teacher("Тy", slots((0, 1), (0, 2)))])
    changes, result = repair(s, [Lesson(i, 0, p, "1") for p, i in enumerate("xyz")])
    assert result.quality.class_gaps == 0
    assert len(changes.moved) == 2


def test_closed_room_changes_rooms_and_not_times():
    s = school([need("x", per_week=2)], periods=3, rooms=(Room("1", "звичайний", 30, unavailable=grid(1, 3)), Room("2", "звичайний", 30)))
    changes, _ = repair(s, [Lesson("x", 0, 0, "1"), Lesson("x", 0, 1, "1")])
    assert (len(changes.rooms), changes.moved) == (2, ())


def test_missing_lessons_are_added_and_extra_ones_removed():
    s = school([need("x", per_week=2), need("y", teacher="Т2")], periods=3)
    changes, _ = repair(s, [Lesson("x", 0, 0, "1"), Lesson("y", 0, 1, "1"), Lesson("y", 0, 2, "1")])
    assert (changes.moved, len(changes.added), len(changes.removed)) == ((), 1, 1)


def test_lessons_of_deleted_workload_or_outside_the_week_are_ignored():
    s = school([need("x")], periods=2)
    result = solve(s, seconds=5, workers=4, previous=[Lesson("gone", 0, 0, "1"), Lesson("x", 4, 9, "1"), Lesson("x", 0, 1, "9")])
    assert result.status is Status.SOLVED and check(s, result.lessons) == []


def test_locks_are_kept_and_contradictions_explained():
    c = SchoolClass("7-А", 20)
    s = school([need("x"), need("y", teacher="Т2")], periods=2, classes=[c], locks=[Lesson("y", 0, 0, "1")])
    changes, result = repair(s, [Lesson("x", 0, 0, "1"), Lesson("y", 0, 0, "1")])
    assert [a.requirement_id for a, _ in changes.moved] == ["x"]
    closed = replace(s, teachers=(Teacher("Т1", slots((0, 1))), Teacher("Т2")))
    assert solve(closed, seconds=5, workers=4, previous=result.lessons).status is Status.INFEASIBLE


def test_full_school_moves_few_lessons_after_a_teacher_loses_a_day():
    s = sample_school()
    before = solve(s, seconds=10).lessons
    name = "Олена Коваль"
    s = replace(s, teachers=tuple(replace(t, unavailable=slots(*((0, p) for p in range(7)))) if t.id == name else t for t in s.teachers))
    lost = sum(s.requirement[x.requirement_id].teacher_id == name and x.day == 0 for x in before)
    result = solve(s, seconds=20, previous=before)
    assert result.status is Status.SOLVED and check(s, result.lessons) == []
    assert lost <= len(compare(before, result.lessons).moved) <= 4 * lost + 2
