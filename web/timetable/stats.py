"""Statistics of a timetable as plain reports. The page, Excel and PDF all show the
same reports, so their numbers cannot differ.

One lesson is one academic hour. A lesson held every other week counts as 0.5.
"""

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _

from . import draft
from .languages import english, local, number
from .models import Publication, Room, SchoolClass, Subject, Teacher, natural

HOUR_NOTE = _("Один урок — одна академічна година. Урок через тиждень рахується як 0,5.")
PLAN_NOTE = _("«За планом» — скільки має бути за навантаженням.")
CLASS_NOTE = (
    _("«Уроків для учнів» — скільки уроків на тиждень має учень. «Годин учителів» більше, коли підгрупи вчаться одночасно."))
ROOM_NOTE = _("Завантаження — частка зайнятих уроків серед доступних для кабінету. Недоступні години взято з поточних довідників.")


class Name(str):
    """A teacher, class, room or subject; the page links it to its own statistics."""

    section: str

    def __new__(cls, text, section):
        name = super().__new__(cls, text)
        name.section = section
        return name


@dataclass(frozen=True)
class Column:
    label: str
    kind: str = "number"  # text, number, percent
    bar: bool = False


@dataclass
class Table:
    title: str
    columns: list[Column]
    rows: list[list]
    section: str | None = None  # Where the full list is.
    note: str = ""
    heat: bool = False


@dataclass
class Report:
    title: str
    facts: list[tuple[Column, object]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)


@dataclass(frozen=True)
class Section:
    title: str
    singular: str
    of: str  # The key of a lesson that holds the name.
    model: type
    breakdowns: tuple[tuple[str, tuple[str, ...]], ...]


SECTIONS = {
    "teachers": Section(_("Учителі"), _("Учитель"), "teacher", Teacher, (
        (_("Класи"), ("class",)), (_("Предмети за класами"), ("subject", "class", "group")), (_("Кабінети"), ("room",)))),
    "classes": Section(_("Класи"), _("Клас"), "class", SchoolClass, (
        (_("Предмети й учителі"), ("subject", "group", "teacher")), (_("Кабінети"), ("room",)))),
    "rooms": Section(_("Кабінети"), _("Кабінет"), "room", Room, (
        (_("Учителі"), ("teacher",)), (_("Класи"), ("class",)), (_("Предмети"), ("subject",)))),
    "subjects": Section(_("Предмети"), _("Предмет"), "subject", Subject, (
        (_("Учителі"), ("teacher",)), (_("Класи"), ("class",)), (_("Кабінети"), ("room",)))),
}
_SECTION_OF = {s.of: key for key, s in SECTIONS.items()}
_LABELS = {s.of: s.singular for s in SECTIONS.values()} | {"group": _("Підгрупа")}


def key(name: str) -> str:
    """Stands for a name in addresses, so that people's names stay out of server logs."""
    return hashlib.sha256(name.encode()).hexdigest()[:12]


# --- Measures ---------------------------------------------------------------------

def _tidy(value: float):
    value = round(value, 1)
    return int(value) if value == int(value) else value


def hours(lessons) -> float:
    return sum(1 if x["week"] is None else 0.5 for x in lessons)


def _weeks(lessons) -> list[dict[int, set]]:
    """For the odd and the even week: day -> occupied lessons."""
    result = []
    for week in (0, 1):
        days = defaultdict(set)
        for x in lessons:
            if x["week"] in (None, week):
                days[x["day"]].add(x["period"])
        result.append(days)
    return result


def _slots(lessons) -> float:
    return sum(len(periods) for week in _weeks(lessons) for periods in week.values()) / 2


def _gaps(lessons) -> float:
    return sum(max(p) - min(p) + 1 - len(p) for week in _weeks(lessons) for p in week.values()) / 2


def _longest_day(lessons) -> int:
    return max((len(p) for week in _weeks(lessons) for p in week.values()), default=0)


# --- Reports ----------------------------------------------------------------------

class Statistics:
    def __init__(self, data: dict, plan=None, everyone=True):
        self.lessons, self.days, self.bells, self.plan = data["lessons"], [local(day) for day in data["days"]], data["bells"], plan
        self.by = {}
        for section, spec in SECTIONS.items():
            found = defaultdict(list)
            if everyone:  # Those without lessons matter too: a free teacher or an unused room.
                found |= {name: [] for name in spec.model.objects.values_list("name", flat=True)}
            for x in self.lessons:
                if x[spec.of]:
                    found[x[spec.of]].append(x)
            self.by[section] = {name: found[name] for name in sorted(found, key=natural)}
        self.rooms = {r.name: r for r in Room.objects.select_related("type")}

    @classmethod
    def of_draft(cls):
        items = {w.pk: w for w in draft.workloads()}
        plan = defaultdict(float)
        for w in items.values():
            amount = w.per_week + w.alternate / 2
            for name in (("teachers", w.teacher.name), ("classes", w.school_class.name), ("subjects", w.subject.name)):
                plan[name] += amount
        lessons = [
            draft._label(items[x.workload_id])
            | {"room": x.room.name if x.room else None, "day": x.day, "period": x.period, "week": x.week}
            for x in draft.draft_lessons()]
        return cls(draft.grid() | {"lessons": lessons}, plan)

    @classmethod
    def of_publication(cls, publication: Publication):
        return cls(publication.data)

    @classmethod
    def of_teacher(cls, publication: Publication, teacher: Teacher):
        own = [x for x in publication.data["lessons"] if x["teacher_id"] == teacher.pk]
        return cls(publication.data | {"lessons": own}, everyone=False)

    def find(self, section, wanted_key):
        return next((name for name in self.by[section] if key(name) == wanted_key), None)

    def _count(self, lessons, of):
        return len({x[of] for x in lessons if x[of]})

    def _available(self, room, lessons):
        used = {(x["day"], x["period"]) for x in lessons}
        closed = {tuple(map(int, v.split("-"))) for v in self.rooms[room].unavailable} if room in self.rooms else set()
        return sum(
            (d, p) in used or (d, p) not in closed for d in range(len(self.days)) for p in range(len(self.bells)))

    def _columns(self, section):
        plan = [Column(_("За планом"))] if self.plan is not None else []
        number = {s.of: Column(label) for s, label in zip(SECTIONS.values(), (_("Учителів"), _("Класів"), _("Кабінетів"), _("Предметів")))}
        first = Column(SECTIONS[section].singular, "text")
        return [first, *{
            "teachers": [Column(_("Уроків на тиждень"), bar=True), *plan, number["class"], number["subject"], number["room"],
                         Column(_("Робочих днів")), Column(_("Найбільше за день")), Column(_("Вікон на тиждень"))],
            "classes": [Column(_("Уроків для учнів"), bar=True), Column(_("Годин учителів")), *plan, number["teacher"],
                        number["subject"], number["room"], Column(_("Найбільше за день"))],
            "rooms": [Column(_("Тип"), "text"), Column(_("Уроків на тиждень")), Column(_("Завантаження"), "percent", bar=True),
                      Column(_("Вільних уроків")), number["teacher"], number["class"], number["subject"]],
            "subjects": [Column(_("Уроків на тиждень"), bar=True), *plan, number["teacher"], number["class"], number["room"]],
        }[section]]

    def _row(self, section, name):
        own = self.by[section][name]
        count = {of: self._count(own, of) for of in ("teacher", "class", "room", "subject")}
        total = _tidy(hours(own))
        plan = [_tidy(self.plan[section, name])] if self.plan is not None else []
        if section == "teachers":
            rest = [total, *plan, count["class"], count["subject"], count["room"], len({x["day"] for x in own}),
                    _longest_day(own), _tidy(_gaps(own))]
        elif section == "classes":
            rest = [_tidy(_slots(own)), total, *plan, count["teacher"], count["subject"], count["room"], _longest_day(own)]
        elif section == "rooms":
            available, used = self._available(name, own), _slots(own)
            kind = self.rooms[name].type.name if name in self.rooms else "—"
            rest = [kind, total, _tidy(100 * used / available) if available else 0, _tidy(available - used),
                    count["teacher"], count["class"], count["subject"]]
        else:
            rest = [total, *plan, count["teacher"], count["class"], count["room"]]
        return [Name(name, section), *rest]

    def table(self, section, sort=None) -> Table:
        """All items; `sort` is a column number, negative for descending order, from 1."""
        columns = self._columns(section)
        rows = [self._row(section, name) for name in self.by[section]]
        default = -(1 + next(i for i, c in enumerate(columns) if c.bar))
        if sort is None or not 1 <= abs(sort) <= len(columns):
            sort = default
        index = abs(sort) - 1
        order = natural if columns[index].kind == "text" else float
        rows.sort(key=lambda row: order(row[index]), reverse=sort < 0)
        self.sorted_by = sort
        notes = {"classes": f"{HOUR_NOTE} {CLASS_NOTE}", "rooms": f"{HOUR_NOTE} {ROOM_NOTE}"}
        return Table(SECTIONS[section].title, columns, rows, section, " ".join(
            str(note) for note in [notes.get(section, HOUR_NOTE), *([PLAN_NOTE] if self.plan is not None and section != "rooms" else [])]))

    def section(self, section, sort=None) -> Report:
        return Report(SECTIONS[section].title, tables=[self.table(section, sort)])

    def overview(self) -> Report:
        rooms = self.table("rooms")
        share, used = [row[3] for row in rooms.rows], sum(bool(x) for x in self.by["rooms"].values())
        facts = [
            (Column(_("Уроків на тиждень")), _tidy(hours(self.lessons))),
            (Column(_("Учителів з уроками")), sum(bool(x) for x in self.by["teachers"].values())),
            (Column(_("Класів з уроками")), sum(bool(x) for x in self.by["classes"].values())),
            (Column(_("Кабінетів використано"), "text"), _("%(used)s з %(all)s") % {"used": used, "all": len(rooms.rows)}),
            (Column(_("Середнє завантаження кабінетів"), "percent"), _tidy(sum(share) / len(share)) if share else 0),
        ]
        if self.plan is not None:
            planned = sum(amount for (section, _), amount in self.plan.items() if section == "teachers")
            facts.insert(1, (Column(_("За планом")), _tidy(planned)))

        def top(title, section, *wanted):
            full = self.table(section)
            at = [0, *(next(i for i, c in enumerate(full.columns) if c.label == label) for label in wanted)]
            return Table(title, [full.columns[i] for i in at], [[row[i] for i in at] for row in full.rows[:5]], section)

        return Report(_("Огляд"), facts, [
            top(_("Найбільше годин у вчителів"), "teachers", _("Уроків на тиждень"), _("Класів")),
            top(_("Найзавантаженіші кабінети"), "rooms", _("Завантаження"), _("Уроків на тиждень")),
            top(_("Найбільше уроків у класів"), "classes", _("Уроків для учнів"), _("Годин учителів")),
            top(_("Найбільше годин за предметами"), "subjects", _("Уроків на тиждень"), _("Учителів")),
            self._busy_hours(),
        ])

    def _busy_hours(self) -> Table:
        at = defaultdict(list)
        for x in self.lessons:
            at[x["period"], x["day"]].append(x)
        return Table(
            _("Скільки уроків триває одночасно"), [Column(_("Урок"), "text"), *(Column(day) for day in self.days)],
            [[f"{p + 1} · {bell}", *(_tidy(hours(at[p, d])) for d in range(len(self.days)))] for p, bell in enumerate(self.bells)],
            note=_("Підгрупи рахуються окремо.") + f" {HOUR_NOTE}", heat=True)

    def detail(self, section, name) -> Report:
        own, spec = self.by[section].get(name, []), SECTIONS[section]
        if name not in self.by[section]:
            self.by[section][name] = []
        facts = list(zip(self._columns(section)[1:], self._row(section, name)[1:]))
        tables = [self._breakdown(title, fields, own) for title, fields in spec.breakdowns]
        if section != "subjects":
            tables.append(self._by_day(own))
        return Report(name, facts, tables if own else [])

    def _breakdown(self, title, fields, lessons) -> Table:
        found = defaultdict(list)
        for x in lessons:
            found[tuple(x[f] for f in fields)].append(x)
        total = hours(lessons)
        rows = []
        for names, own in found.items():
            cells = [Name(n, _SECTION_OF[f]) if n and f in _SECTION_OF else n or "—" for f, n in zip(fields, names)]
            rows.append([*cells, _tidy(hours(own)), _tidy(100 * hours(own) / total)])
        rows.sort(key=lambda row: (-row[len(fields)], [natural(x) for x in row[: len(fields)]]))
        return Table(title, [
            *(Column(_LABELS[f], "text") for f in fields), Column(_("Уроків на тиждень"), bar=True), Column(_("Частка"), "percent")], rows)

    def _by_day(self, lessons) -> Table:
        rows = []
        for day, day_name in enumerate(self.days):
            own = [x for x in lessons if x["day"] == day]
            periods = [x["period"] for x in own]
            rows.append([
                day_name, str(min(periods) + 1) if own else "—", str(max(periods) + 1) if own else "—", _tidy(_slots(own))])
        return Table(_("За днями"), [
            Column(_("День"), "text"), Column(_("Перший урок"), "text"), Column(_("Останній урок"), "text"), Column(_("Уроків"), bar=True)], rows)

    def everything(self) -> list[Report]:
        return [self.overview(), *(self.section(name) for name in SECTIONS)]


def show(value, kind="number") -> str:
    if kind == "text":
        return str(value)
    return number(value) + ("" if kind != "percent" else "%" if english() else " %")
