"""Fast checks for obvious contradictions before the search starts.

Every problem reported here proves that no timetable exists. An empty list
does not prove the opposite.

Loads are compared for the busier week: lessons held every other week can at
best be divided evenly between the two weeks.
"""

from collections import defaultdict
from math import ceil

from .check import check, pairs_in
from .model import Problem, School, Text


def _pairs(slots) -> int:
    by_day = defaultdict(set)
    for day, period in slots:
        by_day[day].add(period)
    return sum(pairs_in(periods) for periods in by_day.values())


def precheck(school: School) -> list[Problem]:
    problems = check(school, school.locks, complete=False)

    def add(code, message, *refs):
        problems.append(Problem(code, message, refs))

    slots = set(school.slots)

    for t in school.teachers:
        load = ceil(sum(r.per_fortnight for r in school.requirements if r.teacher_id == t.id) / 2)
        free = len(slots - t.unavailable)
        if load > free:
            add("teacher_overload", Text(
                f"{t.id}: потрібно уроків — {load}, доступно годин — {free}",
                f"{t.id}: lessons needed — {load}, hours available — {free}"), t.id)

    for c in school.classes:
        whole, by_split = 0, defaultdict(lambda: defaultdict(int))
        for r in school.requirements:
            if r.class_id != c.id:
                continue
            if r.group_id is None:
                whole += r.per_fortnight
            else:
                by_split[school.split(r)][r.group_id] += r.per_fortnight
        # Splits cannot overlap, so each takes at least its busiest group's hours.
        for split, groups in school.groups_by_split(c).items():
            loads = {g: by_split[split][g] for g in groups}
            if len(set(loads.values())) > 1:
                amounts = {g: f"{n / 2:g}" for g, n in loads.items()}
                uk = ", ".join(f"{g} — {n.replace('.', ',')}" for g, n in amounts.items())
                en = ", ".join(f"{g} — {n}" for g, n in amounts.items())
                add("group_imbalance", Text(
                    f"{c.id}: підгрупи навчаються одночасно, тож потребують однакової кількості уроків ({uk})",
                    f"{c.id}: groups study at the same time, so they need the same number of lessons ({en})"), c.id)
        load = ceil((whole + sum(max(groups.values(), default=0) for groups in by_split.values())) / 2)
        by_day = [sum(s not in c.unavailable for s in slots if s[0] == d) for d in range(len(school.days))]
        if c.max_per_day is not None:
            by_day = [min(n, c.max_per_day) for n in by_day]
        free = sum(by_day)
        if load > free:
            uk, en = ("", "") if c.max_per_day is None else (
                f" (не більше {c.max_per_day} уроків на день)", f" (at most {c.max_per_day} lessons a day)")
            add("class_overload", Text(
                f"{c.id}: потрібно уроків — {load}, доступно годин — {free}{uk}",
                f"{c.id}: lessons needed — {load}, hours available — {free}{en}"), c.id)

    demand = defaultdict(int)
    for r in school.requirements:
        rooms = school.suitable_rooms(r)
        label = f"{r.subject}, {school.audience(r)}"
        if not rooms:
            add("no_suitable_room", Text(f"{label}: немає придатного кабінету", f"{label}: no suitable room"), r.id)
            continue
        demand[rooms] += r.per_fortnight
        shared = slots - school.teacher[r.teacher_id].unavailable - school.class_[r.class_id].unavailable
        load, doubles = ceil(r.per_fortnight / 2), r.doubles + ceil(r.alternate_doubles / 2)
        refs = r.id, r.teacher_id, r.class_id
        if len(shared) < load:
            add(
                "no_common_time",
                Text(
                    f"{label}: потрібно уроків — {load}, спільних вільних годин із {r.teacher_id} — {len(shared)}",
                    f"{label}: lessons needed — {load}, free hours shared with {r.teacher_id} — {len(shared)}"), *refs)
        elif (possible := _pairs(shared)) < doubles:
            add("no_double_time", Text(
                f"{label}: потрібно здвоєних уроків — {doubles}, можливо — {possible}",
                f"{label}: double lessons needed — {doubles}, possible — {possible}"), *refs)

    for rooms in demand:
        load = ceil(sum(count for other, count in demand.items() if other <= rooms) / 2)
        free = sum(len(slots - school.room[room].unavailable) for room in rooms)
        if load > free:
            names = ", ".join(sorted(rooms))
            add("room_overload", Text(
                f"Кабінети {names}: потрібно уроків — {load}, доступно годин — {free}",
                f"Rooms {names}: lessons needed — {load}, hours available — {free}"), *sorted(rooms))
    return problems
