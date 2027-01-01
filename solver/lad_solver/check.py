"""Mandatory rules and quality measures for any timetable.

Deliberately independent of the solver, so it can verify generated timetables
and also serve manual edits and publication.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import ceil

from .model import Lesson, Problem, Requirement, School, Text


def meet(a: Lesson, b: Lesson) -> bool:
    """Whether two lessons are held at the same time in at least one week."""
    return a.slot == b.slot and (a.week is None or b.week is None or a.week == b.week)


def check_lesson(school: School, lesson: Lesson) -> list[Problem]:
    """Rules broken by one lesson regardless of the others."""
    problems = []

    def add(code, message, *refs):
        problems.append(Problem(code, message, refs))

    r = school.requirement[lesson.requirement_id]
    when = school.slot_name(lesson.slot, lesson.week)
    if lesson.slot in school.teacher[r.teacher_id].unavailable:
        add("teacher_unavailable", Text(f"{r.teacher_id} не працює: {when}", f"{r.teacher_id} is not available: {when.en}"), r.teacher_id, r.id)
    if lesson.slot in school.class_[r.class_id].unavailable:
        add("class_unavailable", Text(f"{r.class_id} не навчається: {when}", f"{r.class_id} has no school: {when.en}"), r.class_id, r.id)
    if lesson.room_id is not None:
        room = school.room[lesson.room_id]
        if lesson.slot in room.unavailable:
            add("room_unavailable", Text(f"Кабінет {room.id} недоступний: {when}", f"Room {room.id} is not available: {when.en}"), room.id, r.id)
        if not school.suits(r, room):
            label = f"{r.subject}, {school.audience(r)}"
            add("room_unsuitable", Text(
                f"Кабінет {room.id} не підходить: {label}", f"Room {room.id} is not suitable: {label}"), room.id, r.id)
    return problems


def check_pair(school: School, one: Lesson, two: Lesson) -> list[Problem]:
    """Clashes between two lessons."""
    if not meet(one, two):
        return []
    problems = []

    def add(code, message, ref):
        problems.append(Problem(code, message, (ref, a.id, b.id)))

    a, b = school.requirement[one.requirement_id], school.requirement[two.requirement_id]
    when = school.slot_name(one.slot, one.week if one.week is not None else two.week)
    pair = f"{a.subject}, {school.audience(a)} / {b.subject}, {school.audience(b)}"
    if a.teacher_id == b.teacher_id:
        add("teacher_clash", Text(
            f"{a.teacher_id} має два уроки одночасно: {when} ({pair})",
            f"{a.teacher_id} has two lessons at once: {when.en} ({pair})"), a.teacher_id)
    if one.room_id is not None and one.room_id == two.room_id:
        add("room_clash", Text(
            f"Кабінет {one.room_id} зайнятий двічі: {when} ({pair})",
            f"Room {one.room_id} is used twice: {when.en} ({pair})"), one.room_id)
    if school.share_pupils(a, b):
        add("class_clash", Text(
            f"{a.class_id} має два уроки одночасно: {when} ({pair})",
            f"{a.class_id} has two lessons at once: {when.en} ({pair})"), a.class_id)
    return problems


def check_days(school: School, lessons, class_ids=None) -> list[Problem]:
    """Days on which a class exceeds its limit. Parallel groups count as one lesson."""
    busy = defaultdict(set)
    for lesson in lessons:
        class_id = school.requirement[lesson.requirement_id].class_id
        if class_ids is None or class_id in class_ids:
            for week in school.weeks:
                if lesson.week in (None, week):
                    busy[class_id, lesson.day, week].add(lesson.period)
    problems = {}
    for (class_id, day, _), periods in sorted(busy.items()):
        limit = school.class_[class_id].max_per_day
        if limit is not None and len(periods) > limit:
            name = school.day_name(day)
            message = Text(
                f"{class_id}: забагато уроків за день — {len(periods)}, дозволено {limit}: {name}",
                f"{class_id}: too many lessons in a day — {len(periods)}, allowed {limit}: {name.en}")
            problems[class_id, day] = Problem("day_too_long", message, (class_id,))
    return list(problems.values())


def count_doubles(lessons) -> int:
    """Pairs in a row on one day, in one room and in the same weeks."""
    runs = defaultdict(set)
    for lesson in lessons:
        runs[lesson.day, lesson.room_id, lesson.week].add(lesson.period)
    return sum(pairs_in(periods) for periods in runs.values())


def pairs_in(periods) -> int:
    count, previous = 0, None
    for p in sorted(periods):
        if previous is not None and p == previous + 1:
            count, previous = count + 1, None
        else:
            previous = p
    return count


def check(school: School, lessons, complete: bool = True) -> list[Problem]:
    """Return broken mandatory rules. With complete=False, unplaced lessons,
    unassigned rooms, missing pairs and groups without a parallel lesson are
    allowed, as in a draft."""
    problems = []

    def add(code, message, *refs):
        problems.append(Problem(code, message, refs))

    by_slot, by_requirement = defaultdict(list), defaultdict(list)
    for lesson in lessons:
        by_slot[lesson.slot].append(lesson)
        by_requirement[lesson.requirement_id].append(lesson)
        problems += check_lesson(school, lesson)
        if complete and lesson.room_id is None:
            r = school.requirement[lesson.requirement_id]
            when = school.slot_name(lesson.slot, lesson.week)
            label = f"{r.subject}, {school.audience(r)}"
            add("no_room", Text(f"Не призначено кабінет: {label}, {when}", f"No room assigned: {label}, {when.en}"), r.id)

    for slot, together in by_slot.items():
        for one, two in combinations(together, 2):
            problems += check_pair(school, one, two)
        if complete:
            problems += _idle_groups(school, slot, together)
    problems += check_days(school, lessons)

    for r in school.requirements:
        own = by_requirement[r.id]
        label = f"{r.subject}, {school.audience(r)}"
        for alternate, need, doubles, uk, en in (
            (False, r.per_week, r.doubles, "", ""),
            (True, r.alternate, r.alternate_doubles, " через тиждень", " every other week"),
        ):
            placed = [x for x in own if (x.week is not None) == alternate]
            if len(placed) > need or (complete and len(placed) < need):
                code = "too_many" if len(placed) > need else "missing"
                add(code, Text(
                    f"{label}: розставлено{uk} {len(placed)} з {need}", f"{label}: placed{en} {len(placed)} of {need}"), r.id)
            elif complete and (found := count_doubles(placed)) < doubles:
                add("missing_double", Text(
                    f"{label}: здвоєних уроків{uk} {found} з {doubles}",
                    f"{label}: double lessons{en} {found} of {doubles}"), r.id)
    return problems


def _idle_groups(school: School, slot, together) -> list[Problem]:
    problems = {}
    for week in school.weeks:
        studying = {
            (r.class_id, r.group_id)
            for x in together if x.week in (None, week)
            for r in (school.requirement[x.requirement_id],) if r.group_id is not None
        }
        for class_id in sorted({class_id for class_id, _ in studying}):
            for groups in school.groups_by_split(school.class_[class_id]).values():
                idle = [g for g in groups if (class_id, g) not in studying]
                if 0 < len(idle) < len(groups):
                    names = ", ".join(idle)
                    when = school.slot_name(slot)
                    message = Text(
                        f"{class_id}: без уроку, поки інша підгрупа навчається, — {names}: {when}",
                        f"{class_id}: no lesson while another group is studying — {names}: {when.en}")
                    problems[class_id, names] = Problem("group_idle", message, (class_id,))
    return list(problems.values())


@dataclass(frozen=True)
class Quality:
    """Unmet wishes; zero everywhere is ideal. If the school has alternating
    weeks, gaps, late starts and crowded days are counted over both weeks."""

    class_gaps: int  # Slots in which at least some pupils of a class wait.
    late_starts: int  # Free lessons before the first one of a class that day.
    crowded_days: int  # Lessons beyond an even spread of a subject over the week.
    teacher_gaps: int
    undesired_hours: int
    other_rooms: int  # Lessons outside their preferred rooms.

    WEIGHTS = {
        "class_gaps": 10,
        "crowded_days": 5,
        "late_starts": 3,
        "teacher_gaps": 2,
        "undesired_hours": 2,
        "other_rooms": 1,
    }

    @property
    def cost(self) -> int:
        return sum(weight * getattr(self, name) for name, weight in self.WEIGHTS.items())


def _gaps(slots) -> set:
    by_day = defaultdict(set)
    for day, period in slots:
        by_day[day].add(period)
    return {
        (day, p)
        for day, periods in by_day.items()
        for p in range(min(periods), max(periods))
        if p not in periods
    }


def daily_limit(school: School, r: Requirement) -> int:
    """Lessons of one subject per day when spread evenly; a pair is not crowding."""
    even = ceil((r.per_week + ceil(r.alternate / 2)) / len(school.days))
    return max(even, 2) if r.doubles or r.alternate_doubles else even


def measure(school: School, lessons) -> Quality:
    class_gaps = late = crowded = teacher_gaps = 0
    for week in school.weeks:
        placed = [(school.requirement[x.requirement_id], x) for x in lessons if x.week in (None, week)]
        by_class, by_teacher = defaultdict(list), defaultdict(list)
        for r, lesson in placed:
            by_class[r.class_id].append((r, lesson.slot))
            by_teacher[r.teacher_id].append(lesson.slot)
        teacher_gaps += sum(len(_gaps(slots)) for slots in by_teacher.values())
        for class_id, own in by_class.items():
            waiting = set()
            for group in school.class_[class_id].groups or (None,):
                waiting |= _gaps({
                    slot for r, slot in own
                    if group is None or r.group_id in (None, group.id) or school.split(r) != group.split
                })
            class_gaps += len(waiting)
            first = {}
            for _, (day, period) in own:
                first[day] = min(period, first.get(day, period))
            closed = school.class_[class_id].unavailable
            late += sum((day, p) not in closed for day, start in first.items() for p in range(start))
        per_day = Counter((r, lesson.day) for r, lesson in placed)
        crowded += sum(max(0, n - daily_limit(school, r)) for (r, _), n in per_day.items())

    pairs = [(school.requirement[x.requirement_id], x) for x in lessons]
    return Quality(
        class_gaps=class_gaps,
        late_starts=late,
        crowded_days=crowded,
        teacher_gaps=teacher_gaps,
        undesired_hours=sum(x.slot in school.teacher[r.teacher_id].undesired for r, x in pairs),
        other_rooms=sum(bool(r.preferred_rooms) and x.room_id not in r.preferred_rooms for r, x in pairs),
    )
