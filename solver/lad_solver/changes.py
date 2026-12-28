"""Differences between two timetables, and what they cost when rescheduling."""

from collections import defaultdict
from dataclasses import dataclass

from .check import measure
from .model import Lesson, School

# A gap in a class's day costs as much as moving this many lessons. Otherwise the
# fewest moves would often mean taking a lesson out of the middle of the day.
MOVES_PER_CLASS_GAP = 3


@dataclass(frozen=True)
class Changes:
    moved: tuple[tuple[Lesson, Lesson], ...] = ()  # Another day, period or week.
    rooms: tuple[tuple[Lesson, Lesson], ...] = ()  # The same time, another room.
    added: tuple[Lesson, ...] = ()
    removed: tuple[Lesson, ...] = ()


def compare(before, after) -> Changes:
    """Lessons of one requirement are interchangeable, so only their times matter."""
    old, new = ({(x.requirement_id, x.week, x.slot): x for x in lessons} for lessons in (before, after))
    rooms = [(old[k], new[k]) for k in old.keys() & new.keys() if old[k].room_id not in (None, new[k].room_id)]
    left, came = defaultdict(list), defaultdict(list)
    for lessons, others, target in ((old, new, left), (new, old, came)):
        for k in lessons.keys() - others.keys():
            target[k[0], k[1] is None].append(lessons[k])
    moved, added, removed = [], [], []

    def order(x):
        return x.slot, x.requirement_id, x.week or 0

    for key in left.keys() | came.keys():
        a, b = sorted(left[key], key=order), sorted(came[key], key=order)
        for x in list(a):  # A move within a day reads better than two moves across days.
            if match := next((y for y in b if y.day == x.day), None):
                moved.append((x, match))
                a.remove(x)
                b.remove(match)
        moved += zip(a, b)
        removed += a[len(b):]
        added += b[len(a):]
    return Changes(
        tuple(sorted(moved, key=lambda pair: order(pair[0]))), tuple(sorted(rooms, key=lambda pair: order(pair[0]))),
        tuple(sorted(added, key=order)), tuple(sorted(removed, key=order)))


def known(school: School, lessons) -> tuple[Lesson, ...]:
    """Lessons that still mean something: their workload and time exist."""
    slots = set(school.slots)
    return tuple(x for x in lessons if x.requirement_id in school.requirement and x.slot in slots)


def change_cost(school: School, before, after) -> tuple[float, int]:
    """What rescheduling minimises: moves with class gaps first, then room changes."""
    old = {(x.requirement_id, x.week, x.slot): x.room_id for x in known(school, before)}
    new = {(x.requirement_id, x.week, x.slot): x.room_id for x in after}
    gaps = measure(school, after).class_gaps / len(school.weeks)
    return (
        len(old.keys() - new.keys()) + MOVES_PER_CLASS_GAP * gaps,
        sum(old[k] not in (None, new[k]) for k in old.keys() & new.keys()))
