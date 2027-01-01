"""Who teaches instead of an absent teacher on a particular date.

The basis is the published timetable, because that is what people follow; the
draft never matters here. Decisions are checked again whenever they are shown,
so one that stopped working is reported instead of being trusted.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date as Date
from datetime import timedelta

from django.db import transaction
from django.utils.translation import gettext as _

from .languages import local
from .models import Absence, Group, Publication, Room, SchoolSettings, Substitution, Teacher, natural


class SubstitutionError(Exception):
    """A decision that cannot be made, with the reason to show."""


def week_of(settings, date: Date):
    """0 for an odd week, 1 for an even one, None if not configured."""
    if settings.odd_week_from is None:
        return None
    start = settings.odd_week_from - timedelta(days=settings.odd_week_from.weekday())
    return (date - start).days // 7 % 2


def audience(class_name, group_name):
    return f"{class_name} ({group_name})" if group_name else class_name


@dataclass
class Row:
    """A lesson of an absent teacher, or a decision whose lesson is gone (`lesson` is None)."""

    absence: Absence
    period: int
    audience: str
    subject: str
    room: str
    lesson: dict | None = None
    decision: Substitution | None = None
    problem: str = ""
    together: bool = False  # The substitute teaches another group of the class at the same time.

    @property
    def number(self):
        return self.period + 1

    @property
    def result(self) -> str:
        """What the change sheet says about the lesson."""
        if self.lesson is None:
            return self.problem
        if self.decision is None:
            return _("не призначено")
        if self.decision.teacher is None:
            return _("урок скасовано")
        name = self.decision.teacher.name
        if self.problem:
            return _("%(name)s — потрібна інша заміна: %(reason)s") % {"name": name, "reason": self.problem}
        return _("%(name)s (підгрупи разом)") % {"name": name} if self.together else name

    @property
    def open(self):
        return self.decision is None or bool(self.problem)


@dataclass(frozen=True)
class Candidate:
    teacher: Teacher
    subject: bool  # Teaches this subject.
    known: bool  # Teaches this class.
    at_school: bool
    undesired: bool
    month: int  # Substitutions this month.
    together: bool = False

    @property
    def rank(self):
        return (not self.subject, self.together, not self.at_school, self.undesired, self.month, not self.known,
                natural(self.teacher))


class Day:
    def __init__(self, date: Date):
        self.date, settings = date, SchoolSettings.get()
        # A past day is shown by the timetable of that time.
        publications = Publication.objects.filter(created__date__lte=date)
        self.publication = publications.first() or Publication.objects.order_by("pk").first()
        data = self.publication.data if self.publication else {"days": [], "bells": [], "lessons": []}
        self.all_lessons, self.bells = data["lessons"], data["bells"]
        self.is_school_day = date.weekday() < len(data["days"])
        self.name = local(data["days"][date.weekday()]) if self.is_school_day else ""
        self.week = week_of(settings, date)
        self.week_unknown = self.week is None and any(x["week"] is not None for x in self.all_lessons)
        self.lessons = [
            x for x in self.all_lessons if x["day"] == date.weekday() and x["week"] in (None, self.week)
        ] if not self.week_unknown else []
        self.teaching = defaultdict(list)
        for x in self.lessons:
            self.teaching[x["teacher_id"]].append(x)
        self.absences = list(
            Absence.objects.filter(start__lte=date, end__gte=date).select_related("teacher").order_by("teacher__name"))
        self.rows = self._rows()

    def _rows(self) -> list[Row]:
        if self.week_unknown:
            return []
        decided = {
            (x.absence_id, x.period): x
            for x in Substitution.objects.filter(date=self.date).select_related("teacher", "absence__teacher")}
        rows = []
        for absence in self.absences:
            for x in self.teaching[absence.teacher_id]:
                if not absence.covers(self.date, x["period"]):
                    continue
                decision = decided.get((absence.pk, x["period"]))
                if decision and (decision.class_name, decision.group_name, decision.subject) == (
                        x["class"], x["group"] or "", x["subject"]):
                    del decided[absence.pk, x["period"]]
                else:
                    decision = None
                rows.append(Row(absence, x["period"], audience(x["class"], x["group"]), x["subject"], x["room"] or "", x, decision))
        self.covering = defaultdict(list)
        for row in rows:
            if row.decision and row.decision.teacher_id:
                self.covering[row.decision.teacher_id].append(row)
        for row in rows:
            if row.decision and row.decision.teacher_id:
                row.problem = self._obstacle(row.decision.teacher, row)
                if parallel := self._parallel(row.decision.teacher, row):
                    row.together, row.room = True, parallel["room"] or ""
        rows += [
            Row(x.absence, x.period, audience(x.class_name, x.group_name), x.subject, x.room, None, x,
                _("Цього уроку вже немає в опублікованому розкладі"))
            for x in decided.values()]
        return sorted(rows, key=lambda row: (row.period, natural(row.audience), row.absence.pk))

    def time(self, row) -> str:
        return self.bells[row.period] if row.period < len(self.bells) else ""

    def find(self, absence_id, period) -> Row | None:
        """The lesson itself, or else a decision that lost its lesson."""
        own = [row for row in self.rows if (row.absence.pk, row.period) == (absence_id, period)]
        return next((row for row in own if row.lesson), own[0] if own else None)

    # --- Who could teach ----------------------------------------------------------

    def _own(self, teacher, period):
        return [x for x in self.teaching[teacher.pk] if x["period"] == period]

    def _parallel(self, teacher, row):
        """The teacher's own lesson if it is with another group of the same class."""
        own = self._own(teacher, row.period)
        if row.lesson and row.lesson["group"] and len(own) == 1 and own[0]["class"] == row.lesson["class"] and own[0]["group"]:
            return own[0]
        return None

    def _obstacle(self, teacher, row) -> str:
        """Why the teacher cannot take this lesson, or an empty text."""
        if any(a.teacher_id == teacher.pk and a.covers(self.date, row.period) for a in self.absences):
            return _("%(teacher)s: відсутність у цей час") % {"teacher": teacher}
        for other in self.covering[teacher.pk]:
            if other is not row and other.period == row.period:
                return _("%(teacher)s уже замінює в %(audience)s") % {"teacher": teacher, "audience": other.audience}
        if own := self._own(teacher, row.period):
            parallel = self._parallel(teacher, row)
            if parallel is None:
                return _("%(teacher)s має урок у %(audience)s") % {
                    "teacher": teacher, "audience": audience(own[0]["class"], own[0]["group"])}
            if not self._fits(row, parallel):
                return _("%(teacher)s: обидві підгрупи не вмістяться в кабінеті %(room)s") % {
                    "teacher": teacher, "room": parallel["room"]}
        elif f"{self.date.weekday()}-{row.period}" in teacher.unavailable:
            return _("%(teacher)s не працює в цей час") % {"teacher": teacher}
        return ""

    def _fits(self, row, parallel) -> bool:
        """Both groups in one room, as far as the current reference data tells."""
        names = (row.lesson["group"], parallel["group"])
        sizes = Group.objects.filter(school_class__name=parallel["class"], name__in=names).values_list("size", flat=True)
        room = Room.objects.filter(name=parallel["room"]).first()
        return room is None or sum(sizes) <= room.capacity

    def candidates(self, row: Row) -> tuple[list[Candidate], list[tuple[Teacher, str]]]:
        """Teachers who can take the lesson, the best first, and the others with the reason."""
        subjects, classes = defaultdict(set), defaultdict(set)
        for x in self.all_lessons:
            subjects[x["teacher_id"]].add(x["subject"])
            classes[x["teacher_id"]].add(x["class"])
        month = Counter(
            Substitution.objects.filter(date__year=self.date.year, date__month=self.date.month, teacher__isnull=False)
            .exclude(pk=row.decision and row.decision.pk).values_list("teacher", flat=True))
        slot, free, others = f"{self.date.weekday()}-{row.period}", [], []
        for teacher in Teacher.objects.all():
            if teacher.pk == row.absence.teacher_id:
                continue
            if reason := self._obstacle(teacher, row):
                others.append((teacher, reason))
                continue
            free.append(Candidate(
                teacher, subject=row.subject in subjects[teacher.pk], known=row.lesson["class"] in classes[teacher.pk],
                at_school=bool(self.teaching[teacher.pk] or self.covering[teacher.pk]),
                undesired=slot in teacher.undesired, month=month[teacher.pk],
                together=self._parallel(teacher, row) is not None))
        return sorted(free, key=lambda x: x.rank), sorted(others, key=lambda x: natural(x[0]))


# --- Changes ----------------------------------------------------------------------

def _locked():
    """Serialise decisions, so that two people cannot give one teacher two lessons."""
    SchoolSettings.objects.select_for_update().get(pk=1)


@transaction.atomic
def decide(user, date, absence_id, period, teacher: Teacher | None):
    """Give the lesson to a teacher, or cancel it with None."""
    _locked()
    day = Day(date)
    row = day.find(absence_id, period)
    if row is None or row.lesson is None:
        raise SubstitutionError(_("Цього уроку вже немає. Перелік оновлено."))
    room = row.lesson["room"] or ""
    if teacher is not None:
        if teacher.pk == row.absence.teacher_id:
            raise SubstitutionError(_("%(teacher)s: відсутність у цей час") % {"teacher": teacher})
        if reason := day._obstacle(teacher, row):
            raise SubstitutionError(reason)
        if parallel := day._parallel(teacher, row):
            room = parallel["room"] or ""
    Substitution.objects.update_or_create(absence=row.absence, date=date, period=period, defaults={
        "class_name": row.lesson["class"], "group_name": row.lesson["group"] or "", "subject": row.subject,
        "room": room, "teacher": teacher, "created_by": user})


@transaction.atomic
def withdraw(date, absence_id, period):
    _locked()
    Substitution.objects.filter(date=date, absence=absence_id, period=period).delete()


@transaction.atomic
def save_absence(form) -> int:
    """Returns how many decisions were dropped because they no longer belong to the absence."""
    _locked()
    absence = form.save()
    replaced = "teacher" in form.changed_data
    gone = [x.pk for x in absence.substitutions.all() if replaced or not absence.covers(x.date, x.period)]
    Substitution.objects.filter(pk__in=gone).delete()
    return len(gone)
