"""Input and output data for one school with a weekly timetable.

Days and periods are zero-based indexes; a slot is a (day, period) pair.
"""

from dataclasses import dataclass, field
from functools import cached_property

Slot = tuple[int, int]
WEEK_NAMES = ("непарний", "парний")
NO_SLOTS: frozenset[Slot] = frozenset()
ENGLISH_DAYS = {
    "Понеділок": "Monday", "Вівторок": "Tuesday", "Середа": "Wednesday", "Четвер": "Thursday", "П’ятниця": "Friday",
    "Субота": "Saturday",
}


class Text(str):
    """Ukrainian text that also carries its English version as `en`."""

    en: str

    def __new__(cls, uk: str, en: str):
        text = super().__new__(cls, uk)
        text.en = en
        return text

    def __reduce__(self):  # Results cross a process boundary.
        return Text, (str(self), self.en)


@dataclass(frozen=True)
class Group:
    """Part of a class. Groups of one split share no pupils and always study at
    the same time, possibly different subjects. Groups of different splits may
    share pupils, so they never do."""

    id: str
    split: str
    size: int


@dataclass(frozen=True)
class SchoolClass:
    id: str
    size: int
    groups: tuple[Group, ...] = ()
    max_per_day: int | None = None
    unavailable: frozenset[Slot] = NO_SLOTS


@dataclass(frozen=True)
class Teacher:
    id: str
    unavailable: frozenset[Slot] = NO_SLOTS
    undesired: frozenset[Slot] = NO_SLOTS


@dataclass(frozen=True)
class Room:
    id: str
    type: str
    capacity: int
    equipment: frozenset[str] = frozenset()
    unavailable: frozenset[Slot] = NO_SLOTS


@dataclass(frozen=True)
class Requirement:
    """Workload of a subject for a class or one group.

    `per_week` lessons are held every week and `alternate` ones every other
    week, so 1.5 lessons a week is per_week=1, alternate=1. `doubles` and
    `alternate_doubles` say how many of them form pairs: two lessons in a row in
    one room. A room is suitable if it meets every room condition that is set.
    """

    id: str
    subject: str
    class_id: str
    teacher_id: str
    per_week: int
    group_id: str | None = None
    room_ids: frozenset[str] = frozenset()
    room_type: str | None = None
    equipment: frozenset[str] = frozenset()
    preferred_rooms: frozenset[str] = frozenset()
    doubles: int = 0
    alternate: int = 0
    alternate_doubles: int = 0

    @property
    def per_fortnight(self) -> int:
        return 2 * self.per_week + self.alternate


@dataclass(frozen=True)
class Lesson:
    """A placed lesson. As a lock, it may leave the room open with None.

    `week` is None for a lesson held every week, 0 for odd and 1 for even weeks.
    """

    requirement_id: str
    day: int
    period: int
    room_id: str | None = None
    week: int | None = None

    @property
    def slot(self) -> Slot:
        return self.day, self.period


@dataclass(frozen=True)
class Problem:
    """Something wrong, with a message for the scheduler and the ids involved."""

    code: str
    message: Text
    refs: tuple[str, ...] = ()


def _index(kind, items):
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError(f"Duplicate {kind} id")
    return result


@dataclass(frozen=True)
class School:
    days: tuple[str, ...]
    periods: int
    classes: tuple[SchoolClass, ...]
    teachers: tuple[Teacher, ...]
    rooms: tuple[Room, ...]
    requirements: tuple[Requirement, ...]
    locks: tuple[Lesson, ...] = field(default=())

    def __post_init__(self):
        for lesson in self.locks:
            if lesson.requirement_id not in self.requirement:
                raise ValueError(f"Lock for unknown requirement {lesson.requirement_id}")
            if lesson.slot not in self.slots:
                raise ValueError(f"Lock outside the timetable grid: {lesson}")
            if lesson.week not in (None, 0, 1):
                raise ValueError(f"Unknown week in lock: {lesson}")
            if lesson.room_id is not None and lesson.room_id not in self.room:
                raise ValueError(f"Lock for unknown room {lesson.room_id}")
        for c in self.classes:
            _index(f"group in {c.id}", c.groups)
        for r in self.requirements:
            if r.class_id not in self.class_ or r.teacher_id not in self.teacher:
                raise ValueError(f"Unknown class or teacher in requirement {r.id}")
            if r.group_id is not None and self.group(r) is None:
                raise ValueError(f"Unknown group in requirement {r.id}")
            if r.per_week < 0 or r.alternate < 0 or r.per_fortnight == 0:
                raise ValueError(f"Requirement {r.id} needs at least one lesson")
            if not (0 <= 2 * r.doubles <= r.per_week and 0 <= 2 * r.alternate_doubles <= r.alternate):
                raise ValueError(f"Requirement {r.id} has more double lessons than lessons allow")
            if not (r.room_ids | r.preferred_rooms) <= self.room.keys():
                raise ValueError(f"Unknown room in requirement {r.id}")

    @cached_property
    def slots(self) -> tuple[Slot, ...]:
        return tuple((d, p) for d in range(len(self.days)) for p in range(self.periods))

    @cached_property
    def class_(self) -> dict[str, SchoolClass]:
        return _index("class", self.classes)

    @cached_property
    def teacher(self) -> dict[str, Teacher]:
        return _index("teacher", self.teachers)

    @cached_property
    def room(self) -> dict[str, Room]:
        return _index("room", self.rooms)

    @cached_property
    def requirement(self) -> dict[str, Requirement]:
        return _index("requirement", self.requirements)

    def group(self, r: Requirement) -> Group | None:
        return next((g for g in self.class_[r.class_id].groups if g.id == r.group_id), None)

    def split(self, r: Requirement) -> str | None:
        group = self.group(r)
        return group.split if group else None

    def groups_by_split(self, c: SchoolClass) -> dict[str, tuple[str, ...]]:
        return {split: tuple(g.id for g in c.groups if g.split == split) for split in sorted({g.split for g in c.groups})}

    def audience(self, r: Requirement) -> str:
        return f"{r.class_id} ({r.group_id})" if r.group_id else r.class_id

    def share_pupils(self, a: Requirement, b: Requirement) -> bool:
        if a.class_id != b.class_id:
            return False
        if a.group_id is None or b.group_id is None or a.group_id == b.group_id:
            return True
        return self.split(a) != self.split(b)

    def suits(self, r: Requirement, room: Room) -> bool:
        group = self.group(r)
        size = group.size if group else self.class_[r.class_id].size
        return (
            (not r.room_ids or room.id in r.room_ids)
            and (r.room_type is None or room.type == r.room_type)
            and r.equipment <= room.equipment
            and room.capacity >= size
        )

    def suitable_rooms(self, r: Requirement) -> frozenset[str]:
        return frozenset(room.id for room in self.rooms if self.suits(r, room))

    @cached_property
    def weeks(self) -> tuple[int, ...]:
        """Weeks that may differ: only one if every lesson is weekly."""
        return (0, 1) if any(r.alternate for r in self.requirements) else (0,)

    def day_name(self, day: int) -> Text:
        return Text(self.days[day], ENGLISH_DAYS.get(self.days[day], self.days[day]))

    def slot_name(self, slot: Slot, week: int | None = None) -> Text:
        day, number = self.day_name(slot[0]), slot[1] + 1
        uk, en = ("", "") if week is None else (f" ({WEEK_NAMES[week]} тиждень)", f" ({('odd', 'even')[week]} week)")
        return Text(f"{day}, {number} урок{uk}", f"{day.en}, lesson {number}{en}")
