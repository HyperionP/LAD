"""The working draft: conversion for the solver, checks, manual edits, undo, publication."""

from collections import defaultdict
from contextlib import contextmanager

import lad_solver as solver
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from lad_solver.check import Quality, check_days, check_lesson, check_pair, count_doubles

from .languages import local
from .models import (
    Bell, DraftSnapshot, Generation, Lesson, Publication, Room, SchoolClass, SchoolSettings, Teacher, Workload,
)

UNDO_LIMIT = 50
REPAIR = gettext_noop("Оновлення з найменшими змінами")


class DraftError(Exception):
    """A change that cannot be made, with the reason to show."""


# --- Conversion -----------------------------------------------------------------

def _slots(values, days, periods):
    pairs = (tuple(map(int, value.split("-"))) for value in values)
    return frozenset((d, p) for d, p in pairs if d < days and p < periods)


def workloads():
    return Workload.objects.select_related("school_class", "group", "subject", "teacher", "room_type").prefetch_related(
        "equipment", "rooms", "preferred_rooms")


def build_school(locks=(), items=None) -> solver.School:
    settings, periods = SchoolSettings.get(), Bell.objects.count()

    def slots(values):
        return _slots(values, settings.days, periods)

    return solver.School(
        days=settings.day_names,
        periods=periods,
        classes=tuple(
            solver.SchoolClass(
                c.name, c.size, tuple(solver.Group(g.name, g.split, g.size) for g in c.groups.all()),
                c.max_per_day, slots(c.unavailable))
            for c in SchoolClass.objects.prefetch_related("groups")),
        teachers=tuple(solver.Teacher(t.name, slots(t.unavailable), slots(t.undesired)) for t in Teacher.objects.all()),
        rooms=tuple(
            solver.Room(r.name, r.type.name, r.capacity, frozenset(e.name for e in r.equipment.all()), slots(r.unavailable))
            for r in Room.objects.select_related("type").prefetch_related("equipment")),
        requirements=tuple(
            solver.Requirement(
                id=str(w.pk), subject=w.subject.name, class_id=w.school_class.name, teacher_id=w.teacher.name,
                per_week=w.per_week, group_id=w.group.name if w.group else None,
                room_ids=frozenset(r.name for r in w.rooms.all()),
                room_type=w.room_type.name if w.room_type else None,
                equipment=frozenset(e.name for e in w.equipment.all()),
                preferred_rooms=frozenset(r.name for r in w.preferred_rooms.all()),
                doubles=w.doubles, alternate=w.alternate, alternate_doubles=w.alternate_doubles)
            for w in (workloads() if items is None else items)),
        locks=tuple(locks),
    )


def as_solver(lesson: Lesson) -> solver.Lesson:
    return solver.Lesson(
        str(lesson.workload_id), lesson.day, lesson.period, lesson.room.name if lesson.room else None, lesson.week)


def draft_lessons():
    return list(Lesson.objects.select_related("room").order_by("day", "period", "pk"))


def locked_lessons():
    return [as_solver(x) for x in Lesson.objects.filter(locked=True).select_related("room").order_by("pk")]


# --- State for the editor -------------------------------------------------------

def _label(w: Workload):
    return {
        "workload": w.pk, "subject": w.subject.name, "color": w.subject.color, "class": w.school_class.name,
        "group": w.group.name if w.group else None, "teacher": w.teacher.name,
    }


def grid():
    settings = SchoolSettings.get()
    return {
        "days": list(settings.day_names),
        "bells": [f"{b.start:%H:%M}–{b.end:%H:%M}" for b in Bell.objects.all()],
    }


def _missing(w: Workload, placed):
    """Lessons of one workload still to be placed: (alternate, length, count)."""
    for alternate, need, doubles in ((False, w.per_week, w.doubles), (True, w.alternate, w.alternate_doubles)):
        own = [x for x in placed if (x.week is not None) == alternate]
        left = need - len(own)
        pairs = max(0, min(left // 2, doubles - count_doubles(own)))
        if pairs:
            yield alternate, 2, pairs
        if left - 2 * pairs > 0:
            yield alternate, 1, left - 2 * pairs


def state():
    items = list(workloads())
    by_id = {w.pk: w for w in items}
    lessons = draft_lessons()
    placed = [as_solver(x) for x in lessons]
    school = build_school(items=items)
    problems = solver.check(school, placed)
    by_workload = defaultdict(list)
    for x in placed:
        by_workload[int(x.requirement_id)].append(x)

    generation = Generation.objects.order_by("-pk").first()
    undo = DraftSnapshot.objects.order_by("-pk").first()
    quality = solver.measure(school, placed)
    return {
        **grid(),
        "days": [local(day) for day in school.days],
        "classes": [c.id for c in school.classes],
        "teachers": [t.id for t in school.teachers],
        "rooms": [r.id for r in school.rooms],
        "suitable": {r.id: sorted(school.suitable_rooms(r)) for r in school.requirements},
        "lessons": [
            {**_label(by_id[x.workload_id]), "id": x.pk, "room": x.room.name if x.room else None, "day": x.day,
             "period": x.period, "week": x.week, "locked": x.locked}
            for x in lessons
        ],
        "unplaced": [
            {**_label(w), "alternate": alternate, "length": length, "count": count}
            for w in items for alternate, length, count in _missing(w, by_workload[w.pk])
        ],
        "total": sum(w.per_week + w.alternate for w in items),
        "problems": [local(p.message) for p in problems if p.code != "missing"],
        "publishable": bool(items) and not problems,
        "quality": {name: getattr(quality, name) for name in Quality.WEIGHTS},
        "undo": _undo_label(undo) if undo else None,
        # Only while the draft is exactly what the latest repair left.
        "changes": generation.changes if (
            generation and generation.changes and undo and undo.label == REPAIR and undo.created >= generation.finished) else None,
        "generation": generation and {
            "id": generation.pk, "status": generation.status, "label": generation.get_status_display(),
            "active": generation.status in Generation.ACTIVE, "messages": [local(x) for x in generation.messages],
            "optimal": generation.optimal, "keep": generation.keep, "seconds": generation.seconds,
            "created": generation.created.isoformat(),
            "started": generation.started and generation.started.isoformat(),
        },
    }


def _undo_label(step):
    """Labels are stored in Ukrainian as "action" or "action: what it was about"."""
    action, colon, subject = step.label.partition(": ")
    return local(action) + colon + subject


# --- Where a lesson may go ------------------------------------------------------

def _reason(school, new, problem, other=None):
    """Explain a clash by naming what is already there."""
    r = school.requirement[new.requirement_id]
    if other is not None:
        o = school.requirement[other.requirement_id]
        return {
            "teacher_clash": _("%(teacher)s має урок у %(audience)s") % {"teacher": r.teacher_id, "audience": school.audience(o)},
            "room_clash": _("Кабінет %(room)s зайнятий у %(audience)s") % {"room": new.room_id, "audience": school.audience(o)},
            "class_clash": _("%(audience)s має інший урок: %(subject)s") % {"audience": school.audience(o), "subject": o.subject},
        }[problem.code]
    return local(problem.message)


def _obstacle(school, by_slot, new):
    """The first reason why these lessons cannot be added, or None."""
    for lesson in new:
        for problem in check_lesson(school, lesson):
            return _reason(school, lesson, problem)
        for other in by_slot[lesson.slot]:
            for problem in check_pair(school, lesson, other):
                return _reason(school, lesson, problem, other)
    return None


def options(school, others, requirement_id, week, length, room=None, current_room=None):
    """For each slot: {"room": name} if a lesson may start there, else {"reason": text}."""
    r = school.requirement[requirement_id]
    by_slot = defaultdict(list)
    for lesson in others:
        by_slot[lesson.slot].append(lesson)
    own_class = [x for x in others if school.requirement[x.requirement_id].class_id == r.class_id]
    suitable = school.suitable_rooms(r)
    rooms = [room] if room else sorted(
        suitable, key=lambda x: (x not in r.preferred_rooms, x != current_room, school.room[x].capacity, x))

    def at(day, period):
        if period + length > school.periods:
            return {"reason": _("Для пари потрібні два уроки поспіль")}

        def place(name):
            return [solver.Lesson(r.id, day, p, name, week) for p in range(period, period + length)]

        if reason := _obstacle(school, by_slot, place(None)):
            return {"reason": reason}
        for problem in check_days(school, [x for x in own_class if x.day == day] + place(None)):
            return {"reason": local(problem.message)}
        reason = _("Немає придатного кабінету")
        for name in rooms:
            if not (reason := _obstacle(school, by_slot, place(name))):
                return {"room": name}
        return {"reason": reason if room or len(rooms) < 2 else _("Усі придатні кабінети зайняті")}

    return {f"{d}-{p}": at(d, p) for d, p in school.slots}


# --- Changes --------------------------------------------------------------------

@contextmanager
def change(label=None):
    """Serialise draft changes, refuse them during generation, keep an undo step."""
    with transaction.atomic():
        SchoolSettings.objects.select_for_update().get(pk=1)
        if Generation.objects.filter(status__in=Generation.ACTIVE).exists():
            raise DraftError(_("Триває складання розкладу. Дочекайтеся завершення або скасуйте його."))
        if label:
            remember(label)
        yield


def dump():
    return [
        {"workload": x.workload_id, "day": x.day, "period": x.period, "week": x.week, "room": x.room_id, "locked": x.locked}
        for x in Lesson.objects.order_by("pk")
    ]


def remember(label):
    DraftSnapshot.objects.create(label=label, lessons=dump())
    old = DraftSnapshot.objects.order_by("-pk").values_list("pk", flat=True)[UNDO_LIMIT:]
    DraftSnapshot.objects.filter(pk__in=list(old)).delete()


def load(rows):
    """Replace the draft, skipping what no longer exists."""
    days, periods = SchoolSettings.get().days, Bell.objects.count()
    known, rooms = set(Workload.objects.values_list("pk", flat=True)), set(Room.objects.values_list("pk", flat=True))
    Lesson.objects.all().delete()
    Lesson.objects.bulk_create(
        Lesson(
            workload_id=x["workload"], day=x["day"], period=x["period"], week=x["week"],
            room_id=x["room"] if x["room"] in rooms else None, locked=x["locked"])
        for x in rows if x["workload"] in known and x["day"] < days and x["period"] < periods
    )


def undo():
    with change():
        step = DraftSnapshot.objects.order_by("-pk").first()
        if step is None:
            raise DraftError(_("Немає змін, які можна скасувати."))
        load(step.lessons)
        step.delete()


def unit(lesson: Lesson, lessons) -> list[Lesson]:
    """The lesson, or both lessons of its pair if the workload has pairs."""
    w = lesson.workload
    if not (w.doubles if lesson.week is None else w.alternate_doubles):
        return [lesson]
    same = sorted(
        (x for x in lessons if (x.workload_id, x.day, x.room_id, x.week) == (w.pk, lesson.day, lesson.room_id, lesson.week)),
        key=lambda x: x.period)
    index = 0
    while index < len(same):
        pair = same[index:index + 2]
        if len(pair) == 2 and pair[1].period == pair[0].period + 1:
            if lesson in pair:
                return pair
            index += 2
        else:
            index += 1
    return [lesson]


def find_lesson(pk) -> Lesson:
    lesson = Lesson.objects.select_related("workload__subject", "workload__school_class", "workload__group", "room").filter(pk=pk).first()
    if lesson is None:
        raise DraftError(_("Цього уроку вже немає в чернетці. Розклад оновлено."))
    return lesson


def lesson_options(lesson: Lesson, week=None, room=None):
    """Options for a placed lesson; its pair moves together with it."""
    lessons = draft_lessons()
    moving = unit(lesson, lessons)
    if lesson.week is None:
        week = None
    elif week is None:
        week = lesson.week
    others = [as_solver(x) for x in lessons if x not in moving]
    found = options(
        build_school(), others, str(lesson.workload_id), week, len(moving), room, lesson.room and lesson.room.name)
    return moving, week, found


def new_options(workload: Workload, alternate, length, week=None, room=None):
    week = (week or 0) if alternate else None
    placed = [as_solver(x) for x in draft_lessons()]
    own = [x for x in placed if x.requirement_id == str(workload.pk)]
    if not any((a, n) == (alternate, length) for a, n, _ in _missing(workload, own)):
        raise DraftError(_("Усі ці уроки вже розставлено."))
    return week, options(build_school(), placed, str(workload.pk), week, length, room)


def _target(found, day, period):
    target = found.get(f"{day}-{period}") or {"reason": _("Такого часу немає в сітці")}
    if "reason" in target:
        raise DraftError(target["reason"])
    return Room.objects.get(name=target["room"])


def move(lesson_id, day, period, week=None, room=None):
    with change():
        lesson = find_lesson(lesson_id)
        moving, week, found = lesson_options(lesson, week, room)
        if any(x.locked for x in moving):
            raise DraftError(_("Урок закріплено. Спочатку зніміть закріплення."))
        target = _target(found, day, period)
        remember(f"{gettext_noop('Перенесення')}: {lesson.workload}")
        for offset, x in enumerate(moving):
            x.day, x.period, x.week, x.room = day, period + offset, week, target
            x.save()


def place(workload_id, alternate, length, day, period, week=None, room=None):
    with change():
        workload = workloads().filter(pk=workload_id).first()
        if workload is None:
            raise DraftError(_("Цього навантаження вже немає."))
        week, found = new_options(workload, alternate, length, week, room)
        target = _target(found, day, period)
        remember(f"{gettext_noop('Додавання')}: {workload}")
        for offset in range(length):
            Lesson.objects.create(workload=workload, day=day, period=period + offset, week=week, room=target)


def remove(lesson_id):
    with change():
        lesson = find_lesson(lesson_id)
        moving = unit(lesson, draft_lessons())
        if any(x.locked for x in moving):
            raise DraftError(_("Урок закріплено. Спочатку зніміть закріплення."))
        remember(f"{gettext_noop('Вилучення')}: {lesson.workload}")
        Lesson.objects.filter(pk__in=[x.pk for x in moving]).delete()


def set_locked(lesson_id, locked):
    with change():
        lesson = find_lesson(lesson_id)
        remember(f"{gettext_noop('Закріплення') if locked else gettext_noop('Зняття закріплення')}: {lesson.workload}")
        Lesson.objects.filter(pk__in=[x.pk for x in unit(lesson, draft_lessons())]).update(locked=locked)


def clear():
    with change(gettext_noop("Очищення чернетки")):
        Lesson.objects.filter(locked=False).delete()


def drop_outside_grid() -> int:
    """After the week or the bells get shorter."""
    outside = Lesson.objects.filter(Q(day__gte=SchoolSettings.get().days) | Q(period__gte=Bell.objects.count()))
    return outside.delete()[0]


# --- Publication ----------------------------------------------------------------

def publish(user) -> Publication:
    with change():
        items = list(workloads())
        lessons = draft_lessons()
        problems = solver.check(build_school(items=items), [as_solver(x) for x in lessons])
        if not lessons or problems:
            raise DraftError(local(problems[0].message) if problems else _("Чернетка порожня."))
        by_id = {w.pk: w for w in items}
        return Publication.objects.create(created_by=user, data={
            **grid(),
            "school": SchoolSettings.get().name,
            "lessons": [
                {**_label(by_id[x.workload_id]), "teacher_id": by_id[x.workload_id].teacher_id, "room": x.room.name,
                 "day": x.day, "period": x.period, "week": x.week}
                for x in lessons
            ],
            "draft": dump(),
        })


def restore(publication: Publication):
    with change(f"{gettext_noop('Відновлення версії')}: {publication.pk}"):
        load(publication.data["draft"])
