"""An invented school: 12 classes, 25 teachers, five days of seven lessons."""

from .model import Group, Lesson, Requirement, Room, School, SchoolClass, Teacher

DAYS = ("Понеділок", "Вівторок", "Середа", "Четвер", "П’ятниця")
PERIODS = 7
CLASSES = ("5-А", "5-Б", "6-А", "6-Б", "7-А", "7-Б", "8-А", "8-Б", "9-А", "9-Б", "10-А", "11-А")

# Subject: lessons per week in grades 5–11, room type, class sets for each teacher.
# A split subject lists the teachers of the first and the second half of the class.
# Subjects of one split run in parallel: one half has IT while the other has technologies.
G5, G6, G7, G8, G9, G10, G11 = (
    tuple(c for c in CLASSES if c.startswith(f"{grade}-")) for grade in range(5, 12)
)
WHOLE = {
    "Українська мова": ((4, 4, 3, 3, 2, 2, 2), "звичайний", {
        "Ірина Мельник": G5 + G9, "Галина Ткаченко": G6 + G10 + G11, "Леся Гончар": G7 + G8}),
    "Українська література": ((2, 2, 2, 2, 2, 2, 2), "звичайний", {
        "Ірина Мельник": G5 + G9, "Галина Ткаченко": G6 + G10 + G11, "Леся Гончар": G7 + G8}),
    "Зарубіжна література": ((1, 1, 2, 2, 2, 1, 1), "звичайний", {"Юлія Кравець": CLASSES}),
    "Математика": ((5, 5, 5, 5, 5, 5, 5), "звичайний", {
        "Олена Коваль": G5 + G9, "Петро Бойко": G6 + G8, "Світлана Гнатюк": G7 + G10 + G11}),
    "Історія": ((1, 2, 2, 2, 2, 3, 3), "звичайний", {
        "Андрій Савчук": G5 + G6 + G10 + G11, "Роман Поліщук": G7 + G8 + G9}),
    "Географія": ((0, 2, 2, 2, 2, 1, 1), "звичайний", {"Сергій Романюк": CLASSES}),
    "Біологія": ((2, 2, 2, 2, 2, 2, 2), "біологія", {
        "Тетяна Мороз": G5 + G6 + G7, "Оксана Лисюк": G8 + G9 + G10 + G11}),
    "Фізика": ((0, 0, 2, 2, 3, 3, 3), "фізика", {"Микола Дяченко": CLASSES}),
    "Хімія": ((0, 0, 1, 2, 2, 2, 2), "хімія", {"Людмила Захарчук": CLASSES}),
    "Фізкультура": ((3, 3, 3, 3, 3, 3, 3), "спортзал", {
        "Віктор Шевченко": G5 + G6 + G7, "Денис Марченко": G8 + G9 + G10 + G11}),
    "Мистецтво": ((2, 2, 1, 1, 1, 0, 0), "мистецтво", {"Дарина Білик": CLASSES}),
}
SPLIT = {
    "Англійська мова": ((3, 3, 3, 3, 3, 3, 3), "звичайний", "англ", {
        ("Марія Бондар", "Ольга Панченко"): G5 + G6 + G7, ("Катерина Руденко", "Інна Власенко"): G8 + G9 + G10 + G11}),
    "Інформатика": ((1, 1, 1, 2, 1, 1, 1), "комп’ютерний", "гр", {
        ("Наталія Лисенко",) * 2: G5 + G6 + G7, ("Артем Ковальчук",) * 2: G8 + G9 + G10 + G11}),
    "Технології": ((1, 1, 1, 2, 1, 1, 1), "майстерня", "гр", {
        ("Василь Кучер",) * 2: G5 + G6 + G7, ("Богдан Олійник",) * 2: G8 + G9 + G10 + G11}),
}

# (Subject, grade): lessons every week, every other week, and doubles among the weekly ones.
SPECIAL = {
    ("Географія", 8): (1, 1, 0),
    ("Хімія", 8): (1, 1, 0),
    ("Мистецтво", 9): (0, 1, 0),
    ("Математика", 10): (5, 0, 1),
    ("Математика", 11): (5, 0, 1),
    ("Біологія", 11): (2, 0, 1),
}
MAX_PER_DAY = {5: 6, 6: 6}


def _day(day, periods=range(PERIODS)):
    return frozenset((day, p) for p in periods)


def _teachers():
    unavailable = {
        "Микола Дяченко": _day(4),
        "Людмила Захарчук": _day(0) | _day(2),
        "Дарина Білик": _day(1) | _day(3),
        "Артем Ковальчук": _day(4) | _day(3, range(4, 7)),
        "Сергій Романюк": _day(2),
    }
    first, last = (frozenset((d, p) for d in range(len(DAYS))) for p in (0, PERIODS - 1))
    undesired = {"Марія Бондар": first, "Олена Коваль": last, "Ірина Мельник": last, "Юлія Кравець": first}
    names = {t for _, _, staff in WHOLE.values() for t in staff}
    names |= {t for *_, staff in SPLIT.values() for pair in staff for t in pair}
    return tuple(
        Teacher(t, unavailable.get(t, frozenset()), undesired.get(t, frozenset())) for t in sorted(names)
    )


def _rooms():
    ordinary = [Room(str(101 + i), "звичайний", 30) for i in range(12)]
    language = [Room("207", "звичайний", 16), Room("208", "звичайний", 16)]
    special = [
        Room("201", "біологія", 30), Room("202", "фізика", 30), Room("203", "хімія", 30),
        Room("301", "комп’ютерний", 15), Room("302", "комп’ютерний", 15),
        Room("Спортзал", "спортзал", 60), Room("Мала зала", "спортзал", 30),
        Room("Майстерня", "майстерня", 30), Room("304", "мистецтво", 30),
    ]
    return tuple(ordinary + language + special)


def sample_school() -> School:
    home = {c: str(101 + i) for i, c in enumerate(CLASSES)}
    requirements = []

    def add(subject, c, teacher, hours, room_type, group=None):
        grade = int(c.split("-")[0])
        per_week, alternate, doubles = SPECIAL.get((subject, grade), (hours[grade - 5], 0, 0))
        if not per_week + alternate:
            return
        preferred = frozenset()
        if room_type == "звичайний":
            preferred = frozenset({"207", "208"} if group else {home[c]})
        name = " ".join(filter(None, (c, subject, group)))
        requirements.append(Requirement(
            name, subject, c, teacher, per_week, group, room_type=room_type, preferred_rooms=preferred,
            doubles=doubles, alternate=alternate))

    for subject, (hours, room_type, staff) in WHOLE.items():
        for teacher, classes in staff.items():
            for c in classes:
                add(subject, c, teacher, hours, room_type)
    for subject, (hours, room_type, split, staff) in SPLIT.items():
        for pair, classes in staff.items():
            for c in classes:
                for number, teacher in enumerate(pair, 1):
                    add(subject, c, teacher, hours, room_type, f"{split} {number}")

    splits = dict.fromkeys(split for *_, split, _ in SPLIT.values())
    groups = tuple(Group(f"{split} {n}", split, 14) for split in splits for n in (1, 2))
    return School(
        days=DAYS,
        periods=PERIODS,
        classes=tuple(SchoolClass(c, 28, groups, MAX_PER_DAY.get(int(c.split("-")[0]), PERIODS)) for c in CLASSES),
        teachers=_teachers(),
        rooms=_rooms(),
        requirements=tuple(requirements),
        locks=(
            Lesson("11-А Математика", 0, 0, home["11-А"]),
            Lesson("9-А Фізкультура", 2, 3, "Спортзал"),
            Lesson("5-А Українська мова", 1, 1),
        ),
    )
