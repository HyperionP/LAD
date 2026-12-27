"""Timetable search with OR-Tools CP-SAT."""

import time
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum

from ortools.sat.python import cp_model

from .check import Quality, check, daily_limit, measure
from .model import Lesson, Problem, School
from .precheck import precheck


class Status(Enum):
    SOLVED = "solved"
    INFEASIBLE = "infeasible"  # Proven: no timetable meets the mandatory rules.
    TIME_LIMIT = "time_limit"  # Nothing found and nothing proven.


@dataclass(frozen=True)
class Result:
    status: Status
    lessons: tuple[Lesson, ...] = ()
    optimal: bool = False  # Proven that wishes cannot be met any better.
    quality: Quality | None = None
    problems: tuple[Problem, ...] = ()


# A rule that can be switched off while explaining a contradiction: (kind, id).
Rule = tuple[str, object]


def _rules(school: School) -> list[Rule]:
    rules = [("lock", lock) for lock in school.locks]
    for kind, items in (("room", school.rooms), ("teacher", school.teachers), ("class", school.classes)):
        rules += [(kind + "_hours", item.id) for item in items if item.unavailable]
        rules += [(kind, item.id) for item in items]
    rules += [("class_limit", c.id) for c in school.classes if c.max_per_day is not None]
    rules += [("together", c.id) for c in school.classes if c.groups]
    return rules


class _Model:
    def __init__(self, school: School, rules):
        self.school = school
        self.cp = cp_model.CpModel()
        rules = set(rules)
        cp, slots, weeks = self.cp, school.slots, school.weeks

        # place[requirement, week, length, start, room] puts a single or double lesson.
        self.place = {}
        covering = defaultdict(list)  # (requirement, week, slot, room) -> placements
        for r in school.requirements:
            rooms = sorted(school.suitable_rooms(r))
            for week, singles, doubles in self._kinds(r):
                for length, count in ((1, singles), (2, doubles)):
                    if not count:
                        continue
                    options = []
                    for day, period in slots:
                        if period + length > school.periods:
                            continue
                        for room in rooms:
                            var = self.place[r.id, week, length, (day, period), room] = cp.new_bool_var("")
                            options.append((week, var))
                            for p in range(period, period + length):
                                covering[r.id, week, (day, p), room].append(var)
                    if week is None:
                        cp.add(sum(var for _, var in options) == count)
            for length, count in ((1, r.alternate - 2 * r.alternate_doubles), (2, r.alternate_doubles)):
                if count:
                    cp.add(sum(
                        var for (r_id, week, n, _, _), var in self.place.items()
                        if r_id == r.id and week is not None and n == length
                    ) == count)
        self.covering = covering

        # held[requirement, week kind, slot]: a lesson is held; at[...] lists what one real week may hold.
        self.held = {}
        rooms_of = defaultdict(list)
        in_room = defaultdict(list)
        for (r_id, week, slot, room), placements in covering.items():
            rooms_of[r_id, week, slot] += placements
            for w in weeks:
                if week in (None, w):
                    in_room[room, w, slot] += placements
        for key, placements in rooms_of.items():
            self.held[key] = cp.new_bool_var("")
            cp.add(sum(placements) == self.held[key])
        self.at = {
            (r.id, w, s): [self.held[key] for key in ((r.id, None, s), (r.id, w, s)) if key in self.held]
            for r in school.requirements for w in weeks for s in slots
        }

        self.by_teacher, self.by_class = defaultdict(list), defaultdict(list)
        for r in school.requirements:
            self.by_teacher[r.teacher_id].append(r)
            self.by_class[r.class_id].append(r)

        for room in school.rooms:
            for w in weeks:
                for s in slots:
                    if ("room", room.id) in rules:
                        cp.add_at_most_one(in_room[room.id, w, s])
                    if s in room.unavailable and ("room_hours", room.id) in rules:
                        cp.add(sum(in_room[room.id, w, s]) == 0)

        for t in school.teachers:
            for w in self._weeks(self.by_teacher[t.id]):
                for s in slots:
                    load = [var for r in self.by_teacher[t.id] for var in self.at[r.id, w, s]]
                    if ("teacher", t.id) in rules:
                        cp.add_at_most_one(load)
                    if s in t.unavailable and ("teacher_hours", t.id) in rules:
                        cp.add(sum(load) == 0)

        # active[class, week, slot]: lessons of the whole class, and one variable per
        # split that says whether any of its groups has a lesson.
        self.active = {}
        for c in school.classes:
            own = self.by_class[c.id]
            splits = school.groups_by_split(c)
            for w in self._weeks(own):
                for s in slots:
                    active = [var for r in own if r.group_id is None for var in self.at[r.id, w, s]]
                    for groups in splits.values():
                        on = cp.new_bool_var("")
                        active.append(on)
                        loads = [[var for r in own if r.group_id == g for var in self.at[r.id, w, s]] for g in groups]
                        cp.add_max_equality(on, [var for load in loads for var in load] or [0])
                        for load in loads:
                            if ("class", c.id) in rules:
                                cp.add_at_most_one(load)
                            if ("together", c.id) in rules:
                                cp.add(sum(load) >= on)
                    self.active[c.id, w, s] = active
                    if ("class", c.id) in rules:
                        cp.add_at_most_one(active)
                    if s in c.unavailable and ("class_hours", c.id) in rules:
                        cp.add(sum(active) == 0)
                if c.max_per_day is not None and ("class_limit", c.id) in rules:
                    for day in range(len(school.days)):
                        busy = []
                        for p in range(school.periods):
                            var = cp.new_bool_var("")
                            for lesson in self.active[c.id, w, (day, p)]:
                                cp.add_implication(lesson, var)
                            busy.append(var)
                        cp.add(sum(busy) <= c.max_per_day)

        for lock in school.locks:
            if ("lock", lock) in rules:
                key = lock.requirement_id, lock.week, lock.slot
                if lock.room_id is None:
                    chosen = self.held.get(key, 0)
                else:
                    chosen = sum(covering.get((*key, lock.room_id), ()))
                if isinstance(chosen, int):
                    cp.add_bool_or([])  # The lock cannot be met at all.
                else:
                    cp.add(chosen == 1)

    @staticmethod
    def _kinds(r):
        """(week, singles, doubles) variants a requirement may use."""
        if r.per_week:
            yield None, r.per_week - 2 * r.doubles, r.doubles
        if r.alternate:
            for week in (0, 1):
                yield week, r.alternate - 2 * r.alternate_doubles, r.alternate_doubles

    def _weeks(self, requirements) -> tuple[int, ...]:
        """Weeks to model: one is enough if all these lessons are weekly."""
        return self.school.weeks if any(r.alternate for r in requirements) else (0,)

    def _gaps(self, busy, late=None) -> list:
        """Variables that are at least 1 in free slots between busy ones. `late`
        collects the same for free slots before the first busy one."""
        cp, result = self.cp, []
        last = self.school.periods - 1
        for day in range(len(self.school.days)):
            before = [cp.new_bool_var("") for _ in range(last + 1)]
            after = [cp.new_bool_var("") for _ in range(last + 1)]
            for p in range(last + 1):
                cp.add(before[p] >= busy[day, p])
                cp.add(after[p] >= busy[day, p])
                if p:
                    cp.add(before[p] >= before[p - 1])
                    cp.add(after[p - 1] >= after[p])
                if late is not None:
                    cp.add(before[p] <= busy[day, p] + (before[p - 1] if p else 0))
                    if p < last:
                        waiting = late[day, p] = cp.new_bool_var("")
                        cp.add(waiting >= after[p + 1] - before[p])
            for p in range(1, last):
                gap = cp.new_bool_var("")
                cp.add(gap >= before[p - 1] + after[p + 1] - 1 - busy[day, p])
                result.append(gap)
        return result

    def add_wishes(self):
        """Minimise the same cost that check.measure reports."""
        school, cp = self.school, self.cp
        weight, cost = Quality.WEIGHTS, 0

        def repeat(weeks):  # A single modelled week stands for every real one.
            return len(school.weeks) // len(weeks)

        for c in school.classes:
            weeks = self._weeks(self.by_class[c.id])
            for w in weeks:
                late = {}
                gaps = self._gaps({s: sum(self.active[c.id, w, s]) for s in school.slots}, late)
                cost += weight["late_starts"] * repeat(weeks) * sum(v for s, v in late.items() if s not in c.unavailable)
                cost += weight["class_gaps"] * repeat(weeks) * sum(gaps)

        for t in school.teachers:
            own = self.by_teacher[t.id]
            weeks = self._weeks(own)
            for w in weeks:
                gaps = self._gaps({s: sum(sum(self.at[r.id, w, s]) for r in own) for s in school.slots})
                cost += weight["teacher_gaps"] * repeat(weeks) * sum(gaps)
            cost += weight["undesired_hours"] * sum(
                self.held.get((r.id, week, s), 0) for r in own for week in (None, 0, 1) for s in t.undesired)

        for r in school.requirements:
            limit, weeks = daily_limit(school, r), self._weeks([r])
            for w in weeks:
                for day in range(len(school.days)):
                    extra = cp.new_int_var(0, school.periods, "")
                    cp.add(extra >= sum(sum(self.at[r.id, w, (day, p)]) for p in range(school.periods)) - limit)
                    cost += weight["crowded_days"] * repeat(weeks) * extra

        cost += weight["other_rooms"] * sum(
            length * var for (r_id, _, length, _, room), var in self.place.items()
            if school.requirement[r_id].preferred_rooms and room not in school.requirement[r_id].preferred_rooms
        )
        cp.minimize(cost)

    def run(self, seconds: float, workers: int, seed: int):
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max(seconds, 0.01)
        solver.parameters.num_workers = workers
        solver.parameters.random_seed = seed
        return solver, solver.solve(self.cp)

    def lessons(self, solver) -> tuple[Lesson, ...]:
        return tuple(sorted(
            (
                Lesson(r_id, day, p, room, week)
                for (r_id, week, length, (day, period), room), var in self.place.items() if solver.value(var)
                for p in range(period, period + length)
            ),
            key=lambda x: (x.slot, x.requirement_id, x.week or 0),
        ))


def _describe(school: School, rule: Rule) -> tuple[str, str]:
    kind, value = rule
    if kind == "lock":
        r = school.requirement[value.requirement_id]
        room = f", кабінет {value.room_id}" if value.room_id else ""
        return f"закріплений урок ({r.subject}, {school.audience(r)}, {school.slot_name(value.slot, value.week)}{room})", r.id
    text = {
        "teacher": "зайнятість учителя {}", "teacher_hours": "доступні години вчителя {}",
        "class": "зайнятість класу {}", "class_hours": "доступні години класу {}",
        "class_limit": "денний ліміт класу {}", "together": "одночасні уроки підгруп класу {}",
        "room": "зайнятість кабінету {}", "room_hours": "доступні години кабінету {}",
    }[kind]
    return text.format(value), value


def _explain(school: School, seconds: float, workers: int, seed: int) -> Problem:
    """Reduce the rules to a small set that is still contradictory."""
    deadline = time.monotonic() + seconds
    exhausted = False

    def contradictory(rules) -> bool:
        nonlocal exhausted
        left = deadline - time.monotonic()
        if left > 0:
            _, status = _Model(school, rules).run(left, workers, seed)
            if status != cp_model.UNKNOWN:
                return status == cp_model.INFEASIBLE
        exhausted = True
        return False

    kept = _rules(school)

    def reduce(part):
        nonlocal kept
        if not part:
            return
        rest = [rule for rule in kept if rule not in part]
        if contradictory(rest):
            kept = rest
        elif len(part) > 1:
            middle = len(part) // 2
            reduce(part[:middle])
            reduce(part[middle:])

    reduce(list(kept))
    described = [_describe(school, rule) for rule in kept]
    message = "Ці умови несумісні разом: " + "; ".join(text for text, _ in described)
    if exhausted:
        message += ". Час аналізу вичерпано, тож частина умов може бути зайвою"
    return Problem("contradiction", message, tuple(dict.fromkeys(ref for _, ref in described)))


def solve(
    school: School,
    seconds: float = 30,
    explain_seconds: float = 20,
    workers: int = 8,
    seed: int = 0,
    skip_precheck: bool = False,
) -> Result:
    if not skip_precheck and (problems := precheck(school)):
        return Result(Status.INFEASIBLE, problems=tuple(problems))

    model = _Model(school, _rules(school))
    model.add_wishes()
    solver, status = model.run(seconds, workers, seed)
    if status == cp_model.INFEASIBLE:
        return Result(Status.INFEASIBLE, problems=(_explain(school, explain_seconds, workers, seed),))
    if status == cp_model.UNKNOWN:
        return Result(Status.TIME_LIMIT)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"CP-SAT rejected the model: {model.cp.validate()}")

    lessons = model.lessons(solver)
    if broken := check(school, lessons):
        raise RuntimeError(f"Solver returned a timetable that breaks the rules: {broken}")
    return Result(Status.SOLVED, lessons, status == cp_model.OPTIMAL, measure(school, lessons))
