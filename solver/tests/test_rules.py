"""Each mandatory rule, contradictions and their explanations, on small schools."""

import pytest
from helpers import HALVES, grid, need, school, slots

from lad_solver import Group, Lesson, Room, SchoolClass, Status, Teacher, check, measure, precheck, solve


def run(s, **options):
    return solve(s, seconds=20, workers=4, **options)


def codes(problems):
    return {p.code for p in problems}


def test_groups_of_one_split_can_study_in_parallel():
    s = school([need("x", group="a1"), need("y", group="a2", teacher="Т2")], periods=1)
    assert run(s).status is Status.SOLVED


@pytest.mark.parametrize("other", [
    need("y", teacher="Т2"),  # The whole class.
    need("y", teacher="Т2", group="a1"),  # The same group.
    need("y", teacher="Т2", group="b1"),  # Another split may share pupils.
])
def test_lessons_that_share_pupils_cannot_be_parallel(other):
    c = SchoolClass("7-А", 20, (Group("a1", "a", 10), Group("a2", "a", 10), Group("b1", "b", 10)))
    s = school([need("x", group="a1"), other], periods=1, classes=[c])
    assert "class_overload" in codes(precheck(s))
    assert run(s, skip_precheck=True).status is Status.INFEASIBLE
    assert "class_clash" in codes(check(s, [Lesson("x", 0, 0, "1"), Lesson("y", 0, 0, "2")]))


def test_groups_swap_it_and_technologies():
    s = school([
        need("ІТ 1", group="a1", room_ids=frozenset({"1"})), need("ІТ 2", group="a2", room_ids=frozenset({"1"})),
        need("Техн 1", group="a1", teacher="Т2", room_ids=frozenset({"2"})),
        need("Техн 2", group="a2", teacher="Т2", room_ids=frozenset({"2"}))], periods=5)
    slot = {x.requirement_id: x.slot for x in run(s).lessons}
    assert slot["ІТ 1"] == slot["Техн 2"] != slot["ІТ 2"] == slot["Техн 1"]


def test_one_group_never_studies_while_the_other_is_free():
    s = school([need("x", group="a1"), need("y", group="a2", teacher="Т2")])
    apart = [Lesson("x", 0, 0, "1"), Lesson("y", 0, 1, "1")]
    assert codes(check(s, apart)) == {"group_idle"}
    assert check(s, apart, complete=False) == []
    uneven = school([need("x", group="a1", per_week=2), need("y", group="a2", teacher="Т2")])
    assert codes(precheck(uneven)) == {"group_imbalance"}
    assert run(uneven, skip_precheck=True).status is Status.INFEASIBLE


def test_groups_that_cannot_meet_are_explained():
    s = school(
        [need("x", group="a1"), need("y", group="a2", teacher="Т2")], periods=2,
        teachers=[Teacher("Т1", unavailable=slots((0, 0))), Teacher("Т2", unavailable=slots((0, 1)))])
    assert precheck(s) == []
    result = run(s)
    assert result.status is Status.INFEASIBLE
    assert set(result.problems[0].refs) == {"7-А", "Т1", "Т2"}
    assert "одночасні уроки підгруп" in result.problems[0].message


def test_groups_with_one_teacher_or_one_room_cannot_be_parallel():
    same_teacher = school([need("x", group="a1"), need("y", group="a2")], periods=1)
    assert codes(precheck(same_teacher)) == {"teacher_overload"}
    one_room = school(
        [need("x", group="a1"), need("y", group="a2", teacher="Т2")], periods=1, rooms=[Room("1", "звичайний", 30)])
    assert codes(precheck(one_room)) == {"room_overload"}


def test_availability_of_everyone_is_respected():
    s = school(
        [need("x")], periods=4,
        classes=[SchoolClass("7-А", 20, unavailable=slots((0, 0)))],
        teachers=[Teacher("Т1", unavailable=slots((0, 1)))],
        rooms=[Room("1", "звичайний", 30, unavailable=slots((0, 2)))])
    assert run(s).lessons == (Lesson("x", 0, 3, "1"),)
    assert codes(check(s, [Lesson("x", 0, 0, "1")])) == {"class_unavailable"}
    assert codes(check(s, [Lesson("x", 0, 1, "1")])) == {"teacher_unavailable"}
    assert codes(check(s, [Lesson("x", 0, 2, "1")])) == {"room_unavailable"}


def test_room_type_equipment_and_capacity():
    rooms = [
        Room("мала", "лаб", 10, frozenset({"проєктор"})), Room("без обладнання", "лаб", 30),
        Room("інший тип", "зал", 30, frozenset({"проєктор"})), Room("так", "лаб", 30, frozenset({"проєктор"}))]
    wanted = {"room_type": "лаб", "equipment": frozenset({"проєктор"})}
    s = school([need("x", **wanted)], rooms=rooms)
    assert run(s).lessons[0].room_id == "так"
    for room in rooms[:3]:
        assert codes(check(s, [Lesson("x", 0, 0, room.id)])) == {"room_unsuitable"}
    assert codes(precheck(school([need("x", **wanted)], rooms=rooms[:3]))) == {"no_suitable_room"}
    # Half of the class fits in the small room.
    assert codes(precheck(school([need("x", group="a1", **wanted)], rooms=rooms[:1]))) == {"group_imbalance"}


def test_specific_room_is_mandatory_and_preferred_room_is_a_wish():
    specific = need("x", room_ids=frozenset({"2"}))
    wish = need("y", teacher="Т2", class_id="7-Б", preferred_rooms=frozenset({"2"}))
    afternoon = SchoolClass("7-Б", 20, unavailable=slots((0, 0)))  # A late start is no fault here.
    apart = run(school([specific, wish], periods=2, classes=[afternoon]))
    assert {x.room_id for x in apart.lessons} == {"2"} and apart.quality.cost == 0
    together = run(school([specific, wish], periods=1))
    assert {x.requirement_id: x.room_id for x in together.lessons} == {"x": "2", "y": "1"}
    assert together.quality.other_rooms == 1


def test_locks_survive_recalculation():
    s = school([need("x", per_week=3), need("y", teacher="Т2", per_week=3)], days=3, periods=4)
    first = run(s)
    keep = (first.lessons[0], Lesson("y", 1, 3))
    again = run(school(s.requirements, days=3, periods=4, locks=keep))
    assert keep[0] in again.lessons
    assert any((x.requirement_id, x.slot) == ("y", (1, 3)) for x in again.lessons)


@pytest.mark.parametrize("locks, code", [
    ([Lesson("x", 0, 0), Lesson("y", 0, 0)], "class_clash"),
    ([Lesson("x", 0, 0), Lesson("x", 0, 1)], "too_many"),
    ([Lesson("x", 0, 2)], "teacher_unavailable"),
])
def test_contradictory_locks_are_reported_before_the_search(locks, code):
    s = school(
        [need("x"), need("y", teacher="Т2")], locks=locks, teachers=[Teacher("Т1", unavailable=slots((0, 2)))])
    assert code in codes(run(s).problems)
    assert run(s, skip_precheck=True).status is Status.INFEASIBLE


def test_plan_example_five_lessons_in_four_hours():
    s = school(
        [need("x", per_week=5)], days=5, periods=2,
        teachers=[Teacher("Т1", unavailable=grid(5, 2) - grid(2, 2))])
    result = run(s)
    assert result.status is Status.INFEASIBLE
    assert "teacher_overload" in codes(result.problems)
    assert any("потрібно уроків — 5, доступно годин — 4" in p.message for p in result.problems)


def test_hidden_contradiction_names_only_those_involved():
    # Т1 and Т2 each fit alone, but both need the only lab in the same two hours.
    only = grid(2, 3) - slots((0, 0), (0, 1))
    lab = {"room_ids": frozenset({"лаб"})}
    s = school(
        [need("x", per_week=2, **lab), need("y", "7-Б", "Т2", 1, **lab), need("z", "8-А", "Т3", 3)],
        days=2, periods=3, teachers=[Teacher("Т1", unavailable=only), Teacher("Т2", unavailable=only)],
        rooms=[Room("лаб", "лаб", 30), Room("1", "звичайний", 30)])
    assert precheck(s) == []
    result = run(s)
    assert result.status is Status.INFEASIBLE
    assert set(result.problems[0].refs) == {"Т1", "Т2", "лаб"}


def test_checker_reports_unplaced_lessons_only_for_a_complete_timetable():
    s = school([need("x", per_week=2)])
    draft = [Lesson("x", 0, 0)]
    assert check(s, draft, complete=False) == []
    assert codes(check(s, draft)) == {"missing", "no_room"}


def test_measure_counts_each_wish():
    s = school(
        [need("x", per_week=2, preferred_rooms=frozenset({"2"}))], days=2, periods=3,
        teachers=[Teacher("Т1", undesired=slots((0, 2)))])
    q = measure(s, [Lesson("x", 0, 0, "1"), Lesson("x", 0, 2, "2")])
    late = measure(s, [Lesson("x", 0, 1, "2"), Lesson("x", 1, 2, "2")])
    assert (late.late_starts, late.class_gaps) == (3, 0)
    assert (q.class_gaps, q.teacher_gaps, q.crowded_days, q.undesired_hours, q.other_rooms) == (1, 1, 1, 1, 1)
    assert run(s).quality.cost == 0


def test_a_group_waiting_for_the_other_half_counts_as_a_class_gap():
    s = school([need("x", per_week=2), need("y", group="a1", teacher="Т2"), need("z", group="a2", teacher="Т3")])
    q = measure(s, [Lesson("x", 0, 0, "1"), Lesson("y", 0, 1, "1"), Lesson("x", 0, 2, "1")])
    assert q.class_gaps == 1
    assert run(s).quality.class_gaps == 0


def test_double_lesson_is_a_pair_in_one_room():
    s = school([need("x", per_week=3, doubles=1)], days=3, periods=4)
    result = run(s)
    assert check(s, result.lessons) == [] and result.quality.cost == 0
    assert len({x.day for x in result.lessons}) == 2  # The single lesson is on another day.
    split = [Lesson("x", 0, 0, "1"), Lesson("x", 0, 1, "2"), Lesson("x", 1, 0, "1")]
    assert codes(check(s, split)) == {"missing_double"}
    assert check(s, split, complete=False) == []


def test_double_lesson_needs_two_hours_in_a_row():
    s = school([need("x", per_week=2, doubles=1)], teachers=[Teacher("Т1", unavailable=slots((0, 1)))])
    assert codes(precheck(s)) == {"no_double_time"}
    assert run(s, skip_precheck=True).status is Status.INFEASIBLE


def test_odd_and_even_weeks_share_a_slot():
    s = school([need("x", per_week=0, alternate=1), need("y", per_week=0, alternate=1)], periods=1)
    result = run(s)
    assert {x.week for x in result.lessons} == {0, 1}
    assert codes(check(s, [Lesson("x", 0, 0, "1", 0), Lesson("y", 0, 0, "1", 0)])) == {
        "teacher_clash", "room_clash", "class_clash"}
    weekly = school([need("x"), need("y", per_week=0, alternate=1)], periods=1)
    assert run(weekly, skip_precheck=True).status is Status.INFEASIBLE


def test_groups_swap_subjects_every_other_week():
    s = school([
        need("ІТ 1", group="a1", per_week=0, alternate=1), need("ІТ 2", group="a2", per_week=0, alternate=1),
        need("Техн 1", group="a1", teacher="Т2", per_week=0, alternate=1),
        need("Техн 2", group="a2", teacher="Т2", per_week=0, alternate=1)], periods=1)
    week = {x.requirement_id: x.week for x in run(s).lessons}
    assert week["ІТ 1"] == week["Техн 2"] != week["ІТ 2"] == week["Техн 1"]


def test_locked_week_is_kept():
    s = school([need("x", per_week=1, alternate=1)], locks=[Lesson("x", 0, 1, None, 1)])
    assert any((x.period, x.week) == (1, 1) for x in run(s).lessons)


def test_daily_limit_counts_parallel_groups_once():
    c = SchoolClass("7-А", 20, HALVES, max_per_day=2)
    parallel = [need("x", group="a1"), need("y", group="a2", teacher="Т2")]
    s = school([*parallel, need("z", teacher="Т3")], classes=[c])
    assert run(s).status is Status.SOLVED
    s = school([*parallel, need("z", teacher="Т3", per_week=2)], classes=[c])
    assert codes(precheck(s)) == {"class_overload"}
    assert run(s, skip_precheck=True).status is Status.INFEASIBLE
    long_day = [Lesson("x", 0, 0, "1"), Lesson("y", 0, 0, "2"), Lesson("z", 0, 1, "1"), Lesson("z", 0, 2, "1")]
    assert codes(check(s, long_day)) == {"day_too_long"}
