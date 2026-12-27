from lad_solver import Group, Requirement, Room, School, SchoolClass, Teacher

HALVES = (Group("a1", "a", 10), Group("a2", "a", 10))


def slots(*pairs):
    return frozenset(pairs)


def grid(days, periods):
    return frozenset((d, p) for d in range(days) for p in range(periods))


def school(requirements, days=1, periods=3, classes=None, teachers=(), rooms=None, locks=()):
    """A small school; classes and teachers not given are created with defaults."""
    classes = {c.id: c for c in classes or ()}
    teachers = {t.id: t for t in teachers}
    for r in requirements:
        classes.setdefault(r.class_id, SchoolClass(r.class_id, 20, HALVES))
        teachers.setdefault(r.teacher_id, Teacher(r.teacher_id))
    return School(
        days=tuple(f"День {d + 1}" for d in range(days)),
        periods=periods,
        classes=tuple(classes.values()),
        teachers=tuple(teachers.values()),
        rooms=tuple(rooms or (Room("1", "звичайний", 30), Room("2", "звичайний", 30))),
        requirements=tuple(requirements),
        locks=tuple(locks),
    )


def need(id, class_id="7-А", teacher="Т1", per_week=1, group=None, **room):
    return Requirement(id, id, class_id, teacher, per_week, group, **room)
