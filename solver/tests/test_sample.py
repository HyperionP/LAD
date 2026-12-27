"""The invented school at realistic size."""

from dataclasses import replace

from lad_solver import Status, check, precheck, solve
from lad_solver.sample import sample_school


def test_full_school_is_scheduled_without_clashes():
    s = sample_school()
    assert precheck(s) == []
    result = solve(s, seconds=15)
    assert result.status is Status.SOLVED
    assert check(s, result.lessons) == []
    assert len(result.lessons) == sum(r.per_week + r.alternate for r in s.requirements)
    for lock in s.locks:
        assert any(
            x.requirement_id == lock.requirement_id and x.slot == lock.slot and lock.room_id in (None, x.room_id)
            for x in result.lessons)


def test_hidden_contradiction_in_a_full_school_is_explained():
    # Two chemistry-lab teachers, each with enough hours, but only the same ones.
    s = sample_school()
    hours = frozenset((d, p) for d in (1, 3) for p in range(7))
    busy = frozenset(s.slots) - hours
    chemist, biologist = "Людмила Захарчук", "Тетяна Мороз"
    s = replace(
        s,
        teachers=tuple(replace(t, unavailable=busy) if t.id in (chemist, biologist) else t for t in s.teachers),
        requirements=tuple(replace(r, room_type="хімія") if r.teacher_id == biologist else r for r in s.requirements))
    assert precheck(s) == []
    result = solve(s, seconds=20, explain_seconds=30)
    assert result.status is Status.INFEASIBLE
    assert set(result.problems[0].refs) == {chemist, biologist, "203"}


def test_time_limit_is_not_reported_as_a_contradiction():
    result = solve(sample_school(), seconds=0)
    assert result.status is Status.TIME_LIMIT and result.problems == ()
