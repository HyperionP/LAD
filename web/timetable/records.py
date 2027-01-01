"""Reference data and workload as plain records, shared by Excel and the API.

A record is a dict of field names. Only the fields present are changed. Hours are
written as text: "Пн 1-3, 5; Ср" means Monday lessons 1–3 and 5 and all Wednesday.
Hours and colours are shown in the current language and read in any.
"""

import re
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.utils.translation import gettext_lazy as _

from .languages import versions
from .models import (
    DAY_NAMES, Bell, Equipment, Group, Room, RoomType, SchoolClass, SchoolSettings, Subject, Teacher, Workload, natural,
)

SHORT_DAYS = (_("Пн"), _("Вт"), _("Ср"), _("Чт"), _("Пт"), _("Сб"))


class RecordError(Exception):
    pass


# --- Hours ------------------------------------------------------------------------

def format_hours(values) -> str:
    days, periods = SchoolSettings.get().days, Bell.objects.count()
    chosen = {tuple(map(int, value.split("-"))) for value in values}
    parts = []
    for day in range(days):
        own = [p for p in range(periods) if (day, p) in chosen]
        if len(own) == periods and own:
            parts.append(str(SHORT_DAYS[day]))
        elif own:
            ranges = []
            for p in own:
                if ranges and ranges[-1][1] == p - 1:
                    ranges[-1][1] = p
                else:
                    ranges.append([p, p])
            text = ", ".join(str(a + 1) if a == b else f"{a + 1}-{b + 1}" for a, b in ranges)
            parts.append(f"{SHORT_DAYS[day]} {text}")
    return "; ".join(parts)


def parse_hours(text: str) -> list[str]:
    days, periods = SchoolSettings.get().days, Bell.objects.count()
    names = {name.casefold(): i for names in (SHORT_DAYS, DAY_NAMES) for i, day in enumerate(names) for name in versions(day)}
    chosen = set()
    for part in filter(None, (x.strip() for x in re.split(r"[;\n]", text.replace("'", "’")))):
        match = re.fullmatch(r"([^\W\d_]+(?:’[^\W\d_]+)?)\.?\s*([\d\s,–-]*)", part)
        day = names.get(match[1].casefold()) if match else None
        if day is None or day >= days:
            raise RecordError(_("не вдалося прочитати години «%(part)s». Приклад: Пн 1-3, 5; Ср") % {"part": part})
        if not match[2].strip():
            chosen |= {(day, p) for p in range(periods)}
        for piece in filter(None, (x.strip() for x in match[2].split(","))):
            limits = re.fullmatch(r"(\d+)(?:\s*[–-]\s*(\d+))?", piece)
            first, last = (int(limits[1]), int(limits[2] or limits[1])) if limits else (0, 0)
            if not 1 <= first <= last <= periods:
                raise RecordError(_("у годинах «%(part)s» немає уроку «%(piece)s», у сітці уроків — %(periods)s") % {
                    "part": part, "piece": piece, "periods": periods})
            chosen |= {(day, p - 1) for p in range(first, last + 1)}
    return [f"{d}-{p}" for d, p in sorted(chosen)]


# --- Fields -----------------------------------------------------------------------

@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"  # text, integer, hours, names, color
    required: bool = False
    default: object = None
    help: str = ""  # For API users.


@dataclass(frozen=True)
class Kind:
    model: type
    label: str
    fields: tuple[Field, ...]
    key: tuple[str, ...] = ("name",)
    # Many-to-many relations that deletion would otherwise silently drop from a rule.
    uses: tuple[str, ...] = field(default=())


NAME = Field("name", _("Назва"), required=True)
HOURS = "Hours as text, e.g. 'Пн 1-3, 5; Ср' (Monday lessons 1-3 and 5, all Wednesday). Empty clears them."
UNAVAILABLE = Field("unavailable", _("Недоступні години"), "hours", default="", help=HOURS)

# In the order in which they may refer to each other.
KINDS = {
    "subjects": Kind(Subject, _("Предмети"), (NAME, Field(
        "color", _("Колір"), "color", default="violet", help="violet, blue, teal, amber or rose."))),
    "rooms": Kind(Room, _("Кабінети"), (
        NAME, Field("type", _("Тип"), required=True, help="Room type name; created if new."),
        Field("capacity", _("Місткість"), "integer", default=30),
        Field("equipment", _("Обладнання"), "names", default=(), help="Equipment names; created if new."), UNAVAILABLE,
    ), uses=("required_by", "preferred_by")),
    "teachers": Kind(Teacher, _("Учителі"), (
        NAME, UNAVAILABLE, Field("undesired", _("Небажані години"), "hours", default="", help=HOURS))),
    "classes": Kind(SchoolClass, _("Класи"), (
        NAME, Field("size", _("Учнів"), "integer", default=28),
        Field("max_per_day", _("Уроків на день, не більше"), "integer", help="Null means no limit."), UNAVAILABLE)),
    "groups": Kind(Group, _("Підгрупи"), (
        Field("class", _("Клас"), required=True), Field("name", _("Підгрупа"), required=True),
        Field("split", _("Поділ"), required=True, help=(
            "Groups of one split always study at the same time and need equal total lessons. "
            "A split needs at least two groups. Groups of different splits never study at the same time.")),
        Field("size", _("Учнів"), "integer", default=14),
    ), key=("class", "name")),
    "workload": Kind(Workload, _("Навантаження"), (
        Field("class", _("Клас"), required=True), Field("group", _("Підгрупа"), help="Null for the whole class."),
        Field("subject", _("Предмет"), required=True), Field("teacher", _("Учитель"), required=True),
        Field("per_week", _("Щотижня уроків"), "integer", default=0, help="Lessons held every week."),
        Field("doubles", _("З них пар"), "integer", default=0, help="Double lessons among per_week."),
        Field("alternate", _("Через тиждень уроків"), "integer", default=0, help="Lessons held every other week."),
        Field("alternate_doubles", _("З них пар через тиждень"), "integer", default=0, help="Double lessons among alternate."),
        Field("room_type", _("Тип кабінету"), help="Room type name; created if new."),
        Field("equipment", _("Потрібне обладнання"), "names", default=(), help="Equipment names; created if new."),
        Field("rooms", _("Лише ці кабінети"), "names", default=(), help="If set, only these rooms are allowed."),
        Field("preferred_rooms", _("Бажані кабінети"), "names", default=()),
    ), key=("class", "group", "subject", "teacher")),
}
_ATTRIBUTES = {"class": "school_class"}
_REFERENCES = {"class": SchoolClass, "subject": Subject, "teacher": Teacher}
_CREATED = {"type": RoomType, "room_type": RoomType}
_MANY = {"equipment": Equipment, "rooms": Room, "preferred_rooms": Room}


# --- Reading ----------------------------------------------------------------------

def to_record(kind: str, item) -> dict:
    record = {"id": item.pk}
    for f in KINDS[kind].fields:
        value = getattr(item, _ATTRIBUTES.get(f.name, f.name))
        if f.name in _MANY:
            value = sorted((x.name for x in value.all()), key=natural)
        elif f.type == "hours":
            value = format_hours(value)
        elif f.name in _REFERENCES or f.name in _CREATED or f.name == "group":
            value = value.name if value else None
        record[f.name] = value
    return record


def read(kind: str) -> list[dict]:
    items = KINDS[kind].model.objects.all()
    if kind == "workload":
        items = items.select_related("school_class", "group", "subject", "teacher", "room_type").prefetch_related(
            "equipment", "rooms", "preferred_rooms")
    elif kind == "groups":
        items = items.select_related("school_class")
    elif kind == "rooms":
        items = items.select_related("type").prefetch_related("equipment")
    records = [to_record(kind, item) for item in items]
    return sorted(records, key=lambda r: [natural(r[name] or "") for name in KINDS[kind].key])


# --- Saving -----------------------------------------------------------------------

@dataclass(frozen=True)
class Change:
    created: bool
    title: str
    fields: tuple[tuple[str, object, object], ...] = ()  # label, before, after
    item: object = None


def title(kind: str, record: dict) -> str:
    if kind == "workload":
        group = f" ({record['group']})" if record["group"] else ""
        return f"{record['class']}{group}, {record['subject']}, {record['teacher']}"
    return " · ".join(str(record[name]) for name in KINDS[kind].key)


def _find(kind: str, key: tuple, pk, strict: bool, seen):
    """The item to change, or None to create one.

    With strict=False (files), ids may come from another database, so an id only
    helps to recognise a renamed item or a changed teacher or group.
    """
    model = KINDS[kind].model
    by_id = model.objects.filter(pk=pk).first() if pk else None
    if strict and pk:
        if by_id is None:
            raise RecordError(_("запису з ID %(pk)s немає") % {"pk": pk})
        return by_id
    if by_id and seen and by_id.pk in seen:
        by_id = None  # Another row of the same file already stands for it.
    if kind == "workload":
        class_name, group, subject, teacher = key
        similar = model.objects.filter(school_class__name=class_name, subject__name=subject)
        exact = similar.filter(teacher__name=teacher, group__name=group) if group else similar.filter(
            teacher__name=teacher, group=None)
        if by_id and exact.filter(pk=by_id.pk).exists():
            return by_id
        return exact.first() or (by_id if by_id and similar.filter(pk=by_id.pk).exists() else None)
    if kind == "groups":
        found = model.objects.filter(school_class__name=key[0], name=key[1]).first()
        return found or (by_id if by_id and by_id.school_class.name == key[0] else None)
    return model.objects.filter(name=key[0]).first() or by_id


def _get(model, label: str, name):
    item = model.objects.filter(name=name).first()
    if item is None:
        raise RecordError(_("%(label)s: «%(name)s» немає в довіднику") % {"label": label, "name": name})
    return item


def _named(model, f, name):
    if len(name) > 100:
        raise RecordError(_("%(label)s: назва задовга") % {"label": f.label})
    return model.objects.get_or_create(name=name)[0]


def save(kind: str, record: dict, strict: bool = True, seen: set | None = None) -> Change:
    """Create or update one item. Call inside a transaction; raises RecordError."""
    spec = KINDS[kind]
    record = {k: (v.strip() or None) if isinstance(v, str) else v for k, v in record.items()}
    for value in record.values():
        for text in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(text, str) and ("\0" in text or len(text) > 1000):
                raise RecordError(_("значення задовге або містить недопустимі символи"))
    pk = record.pop("id", None)
    known = {f.name: f for f in spec.fields}
    if unknown := record.keys() - known.keys():
        raise RecordError(_("невідомі поля: %(names)s") % {"names": ", ".join(sorted(unknown))})

    current = spec.model.objects.filter(pk=pk).first() if strict and pk else None
    base = to_record(kind, current) if current else {}
    item = _find(kind, tuple(record.get(name, base.get(name)) for name in spec.key), pk, strict, seen)
    if seen is not None and item is not None:
        if item.pk in seen:
            raise RecordError(_("цей запис повторюється"))
    before = to_record(kind, item) if item else None
    if item is None:
        record = {f.name: f.default for f in spec.fields} | record
        item = spec.model()

    many = {}
    for name, value in record.items():
        f = known[name]
        if value is None and f.required:
            raise RecordError(_("не заповнено «%(label)s»") % {"label": f.label})
        if value is None and name != "max_per_day":
            value = f.default
        if f.type == "hours":
            value = parse_hours(value or "")
        elif f.type == "color" and value not in dict(Subject.COLORS):
            raise RecordError(_("невідомий колір «%(color)s»") % {"color": value})
        elif name in _MANY:
            model = _MANY[name]
            names = list(dict.fromkeys(value or ()))
            many[name] = [_named(model, f, x) if model is Equipment else _get(model, f.label, x) for x in names]
            continue
        elif name in _REFERENCES:
            value = _get(_REFERENCES[name], f.label, value)
        elif name in _CREATED and value is not None:
            value = _named(_CREATED[name], f, value)
        if name != "group":
            setattr(item, _ATTRIBUTES.get(name, name), value)
    if kind == "workload" and ("group" in record or "class" in record):
        group = record.get("group", before and before["group"])
        item.group = Group.objects.filter(school_class=item.school_class, name=group).first() if group else None
        if group and item.group is None:
            raise RecordError(_("у класі %(name)s немає підгрупи «%(group)s»") % {"name": item.school_class, "group": group})

    try:
        item.full_clean()
    except ValidationError as error:
        labels = {_ATTRIBUTES.get(f.name, f.name): f.label for f in spec.fields}
        parts = []
        for name, texts in error.message_dict.items():
            prefix = f"{labels[name]}: " if name in labels else ""
            parts.append(prefix + " ".join(texts))
        raise RecordError("; ".join(parts)) from None
    item.save()
    for name, items in many.items():
        getattr(item, name).set(items)
    if seen is not None:
        seen.add(item.pk)

    after = to_record(kind, item)
    if before is None:
        return Change(True, title(kind, after), item=item)
    changed = tuple((str(f.label), before[f.name], after[f.name]) for f in spec.fields if before[f.name] != after[f.name])
    return Change(False, title(kind, before), changed, item)


def check_splits() -> list[str]:
    """Splits with a single group: the rest of the class would be unaccounted for."""
    counts = {}
    for class_name, split in Group.objects.values_list("school_class__name", "split"):
        counts[class_name, split] = counts.get((class_name, split), 0) + 1
    return [
        _("%(name)s: поділ «%(split)s» має складатися щонайменше з двох підгруп") % {"name": class_name, "split": split}
        for (class_name, split), count in sorted(counts.items()) if count < 2]


def delete(item, uses=()) -> None:
    try:
        if any(getattr(item, name).exists() for name in uses):
            raise ProtectedError("", set())
        item.delete()
    except ProtectedError:
        raise RecordError(_("«%(name)s» використовується в інших даних. Спочатку змініть або вилучіть їх.") % {
            "name": item}) from None
