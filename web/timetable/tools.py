"""Operations for programs. The HTTP API and the MCP server both expose this list,
so each operation has one definition, one permission level and one set of rules.

Days, lessons and weeks use people's numbering here: day 1 is Monday, lesson 1 is
the first lesson, and a week is "odd", "even" or null for every week.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Callable

from django.db import transaction
from jsonschema import Draft202012Validator

from . import draft, generation, records
from .models import AccessKey, Generation, Lesson, Publication, Room, SchoolClass, Teacher

READ, EDIT, PUBLISH = AccessKey.Level.READ, AccessKey.Level.EDIT, AccessKey.Level.PUBLISH
WEEKS = ("odd", "even")
REFUSED = (draft.DraftError, records.RecordError)


class ToolError(Exception):
    """A refusal to report to the caller."""


@dataclass(frozen=True)
class Tool:
    name: str
    level: int
    description: str
    schema: dict
    run: Callable
    destructive: bool = False


TOOLS: dict[str, Tool] = {}


def tool(level, description, properties=None, required=(), destructive=False):
    def register(run):
        schema = {
            "type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}
        Draft202012Validator.check_schema(schema)
        TOOLS[run.__name__] = Tool(run.__name__, level, description, schema, run, destructive)
        return run
    return register


def available(level):
    return [t for t in TOOLS.values() if t.level <= level]


def call(name, arguments, user, level):
    t = TOOLS.get(name)
    if t is None:
        raise ToolError(f"Unknown operation: {name}")
    if t.level > level:
        raise ToolError(f"This access key does not permit {name}. It needs the level: {AccessKey.Level(t.level).name}.")
    error = next(Draft202012Validator(t.schema).iter_errors(arguments), None)
    if error:
        where = ".".join(map(str, error.absolute_path))
        raise ToolError(f"Invalid arguments{f' in {where}' if where else ''}: {error.message}")
    try:
        return t.run(user, **arguments)
    except REFUSED as refusal:
        raise ToolError(str(refusal)) from None


# --- Schemas and conversion -------------------------------------------------------

INTEGER = {"type": "integer", "minimum": 0, "maximum": 1000}
ID = {"type": "integer", "minimum": 1, "maximum": 2**53}
DAY = {"type": "integer", "minimum": 1, "maximum": 6, "description": "1 is Monday."}
LESSON = {"type": "integer", "minimum": 1, "maximum": 20, "description": "Lesson number in the day, from 1."}
WEEK = {"enum": ["odd", "even", None], "description": "Only for lessons held every other week. Omit to keep or use odd."}
ROOM = {"type": ["string", "null"], "description": "Room name. Omit to let the system choose a free suitable room."}
KIND = {"enum": list(records.KINDS)}


def _week(value):
    return None if value is None else WEEKS.index(value)


def _field_schema(f):
    kinds = {
        "integer": {"type": ["integer", "null"], "minimum": 0, "maximum": 10000},
        "names": {"type": "array", "items": {"type": "string"}},
        "color": {"type": "string"},
    }
    return kinds.get(f.type, {"type": ["string", "null"]})


def _describe_kinds():
    lines = []
    for kind, spec in records.KINDS.items():
        fields = "; ".join(
            f"{f.name}{' (required)' if f.required else ''}{': ' + f.help if f.help else ''}" for f in spec.fields)
        lines.append(f"- {kind}: {fields}")
    return "\n".join(lines)


ITEM = {
    "type": "object",
    "properties": {"id": ID} | {f.name: _field_schema(f) for spec in records.KINDS.values() for f in spec.fields},
    "additionalProperties": False,
}


def _lesson(x):
    return {
        "lesson_id": x.get("id"), "day": x["day"] + 1, "lesson": x["period"] + 1,
        "week": None if x["week"] is None else WEEKS[x["week"]], "class": x["class"], "group": x["group"],
        "subject": x["subject"], "teacher": x["teacher"], "room": x["room"], "locked": x.get("locked"),
        "workload_id": x.get("workload"),
    }


def _generation(g):
    return g and {"status": g["status"], "finished": not g["active"], "messages": g["messages"],
                  "kept_current": g["keep"], "proven_optimal": g["optimal"]}


def _changes(c):
    def place(x):
        return {"day": x["day"] + 1, "lesson": x["period"] + 1, "week": None if x["week"] is None else WEEKS[x["week"]], "room": x["room"]}

    def pairs(kind):
        return [
            {**{k: x[k] for k in ("class", "group", "subject", "teacher")}, "before": place(x["before"]), "after": place(x["after"])}
            for x in c[kind]]

    return c and {"moved": pairs("moved"), "other_room": pairs("rooms"), "added": c["added"], "removed": c["removed"]}


def _summary():
    s = draft.state()
    return {
        "placed_lessons": len(s["lessons"]), "total_lessons": s["total"], "problems": s["problems"],
        "ready_to_publish": s["publishable"], "quality": s["quality"], "next_undo": s["undo"],
        "generation": _generation(s["generation"]), "changes_by_latest_repair": _changes(s["changes"]),
    }


# --- Reading ----------------------------------------------------------------------

@tool(READ, "School overview: days, bell times, amount of data, state of the draft (progress, rule violations, "
            "quality counters where 0 is ideal), latest automatic scheduling run and latest publication. Start here.")
def get_overview(user):
    publication = Publication.objects.defer("data").first()
    grid = draft.grid()
    return {
        "school": draft.SchoolSettings.get().name, "days": grid["days"],
        "lessons_per_day": [{"lesson": i, "time": t} for i, t in enumerate(grid["bells"], 1)],
        "counts": {kind: spec.model.objects.count() for kind, spec in records.KINDS.items()},
        "draft": _summary(),
        "published": publication and {"version": publication.pk, "at": publication.created.isoformat()},
    }


@tool(READ, "List reference data or workload. Workload says how many lessons of a subject a class or group has with a "
            "teacher; it also reports how many are placed in the draft. Fields by kind:\n" + _describe_kinds(), {
                "kind": KIND,
                "class": {"type": "string", "description": "Only for workload and groups."},
                "teacher": {"type": "string", "description": "Only for workload."},
            }, ["kind"])
def list_data(user, kind, teacher=None, **filters):
    items = records.read(kind)
    wanted = {"class": filters.get("class"), "teacher": teacher}
    for name, value in wanted.items():
        if value is not None:
            if name not in {f.name for f in records.KINDS[kind].fields}:
                raise ToolError(f"{kind} cannot be filtered by {name}")
            items = [x for x in items if x[name] == value]
    if kind == "workload":
        placed = Counter(Lesson.objects.values_list("workload_id", flat=True))
        items = [x | {"placed_lessons": placed[x["id"]]} for x in items]
    return {"items": items}


@tool(READ, "Lessons of the working draft or of the latest published timetable, optionally for one class, teacher or room. "
            "The draft also lists lessons not placed yet.", {
                "source": {"enum": ["draft", "published"]},
                "class": {"type": "string"}, "teacher": {"type": "string"}, "room": {"type": "string"},
            }, ["source"])
def get_timetable(user, source, **filters):
    for name, model in (("class", SchoolClass), ("teacher", Teacher), ("room", Room)):
        if source == "draft" and name in filters and not model.objects.filter(name=filters[name]).exists():
            raise ToolError(f"There is no {name} named {filters[name]!r}")

    def wanted(x):
        return all(x.get(name) == value for name, value in filters.items())

    if source == "published":
        publication = Publication.objects.first()
        if publication is None:
            raise ToolError("Nothing has been published yet.")
        lessons = [_lesson(x) for x in publication.data["lessons"] if wanted(x)]
        for x in lessons:  # These refer to the draft, which may have changed since.
            del x["lesson_id"], x["workload_id"], x["locked"]
        return {"version": publication.pk, "lessons": lessons}
    s = draft.state()
    unplaced = [
        {"workload_id": x["workload"], "class": x["class"], "group": x["group"], "subject": x["subject"],
         "teacher": x["teacher"], "every_other_week": x["alternate"], "double": x["length"] == 2, "count": x["count"]}
        for x in s["unplaced"] if "room" not in filters and wanted(x)]
    return {"lessons": [_lesson(x) for x in s["lessons"] if wanted(x)], "unplaced": unplaced}


PLACED = {"lesson_id": ID, "week": WEEK, "room": ROOM}
UNPLACED = {
    "workload_id": ID,
    "every_other_week": {"type": "boolean", "description": "Take it from the unplaced list. Default false."},
    "double": {"type": "boolean", "description": "Take it from the unplaced list. Default false."},
}


def _workload(pk):
    workload = draft.workloads().filter(pk=pk).first()
    if workload is None:
        raise ToolError(f"There is no workload {pk}")
    return workload


def _check_room(room):
    if room is not None and not Room.objects.filter(name=room).exists():
        raise ToolError(f"There is no room named {room!r}")


@tool(READ, "Where a lesson may go: free times with a room, and the reason for every other time. Give lesson_id for a "
            "placed lesson, or workload_id for one from the unplaced list.", PLACED | UNPLACED)
def find_places(user, lesson_id=None, workload_id=None, every_other_week=False, double=False, week=None, room=None):
    if (lesson_id is None) == (workload_id is None):
        raise ToolError("Give either lesson_id or workload_id.")
    _check_room(room)
    if lesson_id is not None:
        _, _, found = draft.lesson_options(draft.find_lesson(lesson_id), _week(week), room)
    else:
        _, found = draft.new_options(_workload(workload_id), every_other_week, 2 if double else 1, _week(week), room)
    free, blocked = [], []
    for slot, option in found.items():
        day, period = map(int, slot.split("-"))
        where = {"day": day + 1, "lesson": period + 1}
        (free if "room" in option else blocked).append(where | option)
    return {"free": free, "blocked": blocked}


# --- Changing data ----------------------------------------------------------------

@tool(EDIT, "Create or update reference data or workload, all items or none. An item with id is changed; without id it "
            "is matched by name (groups by class and name, workload by class, group, subject and teacher) and created "
            "if there is no match. Only the given fields change. Use dry_run to see the changes first. "
            "Save in this order: subjects, rooms, teachers, classes, groups, workload. Fields by kind:\n"
            + _describe_kinds(), {
                "kind": KIND, "items": {"type": "array", "items": ITEM, "minItems": 1, "maxItems": 500},
                "dry_run": {"type": "boolean", "description": "Check and report without saving."},
            }, ["kind", "items"], destructive=True)
def save_data(user, kind, items, dry_run=False):
    changes, errors, seen = [], [], set()
    with transaction.atomic(), draft.change():
        for number, item in enumerate(items):
            try:
                changes.append(records.save(kind, item, strict=True, seen=seen))
            except records.RecordError as error:
                errors.append(f"items[{number}]: {error}")
        if kind in ("groups", "classes") and not errors:
            errors += records.check_splits()
        if errors or dry_run:
            transaction.set_rollback(True)
    if errors:
        raise ToolError("Nothing was saved.\n" + "\n".join(errors))
    return {"saved": not dry_run, "items": [
        {"action": "create" if c.created else "update" if c.fields else "unchanged", "title": c.title}
        | ({} if dry_run and c.created else {"id": c.item.pk})
        | ({"changes": [{"field": a, "before": b, "after": d} for a, b, d in c.fields]} if c.fields else {})
        for c in changes]}


@tool(EDIT, "Delete reference data or workload, all or none. Data used elsewhere is refused. Deleting workload also "
            "removes its lessons from the draft. This cannot be undone.", {
                "kind": KIND, "ids": {"type": "array", "items": ID, "minItems": 1, "maxItems": 500},
            }, ["kind", "ids"], destructive=True)
def delete_data(user, kind, ids):
    spec, deleted = records.KINDS[kind], []
    with transaction.atomic(), draft.change():
        for pk in dict.fromkeys(ids):
            item = spec.model.objects.filter(pk=pk).first()
            if item is None:
                raise ToolError(f"Nothing was deleted: there is no {kind} item {pk}.")
            deleted.append(records.title(kind, records.to_record(kind, item)))
            records.delete(item, spec.uses)
        if kind == "groups" and (errors := records.check_splits()):
            raise ToolError("Nothing was deleted.\n" + "\n".join(errors))
    return {"deleted": deleted}


# --- Changing the draft -----------------------------------------------------------

AT = {"day": DAY, "lesson": LESSON}


@tool(EDIT, "Move a placed lesson. The second lesson of a double moves with it; `lesson` is then the first of the two. "
            "Refused with the reason if a rule would be broken.",
      PLACED | AT, ["lesson_id", "day", "lesson"])
def move_lesson(user, lesson_id, day, lesson, week=None, room=None):
    _check_room(room)
    draft.move(lesson_id, day - 1, lesson - 1, _week(week), room)
    return _summary()


@tool(EDIT, "Place a lesson from the unplaced list of the draft. Refused with the reason if a rule would be broken.",
      UNPLACED | AT | {"week": WEEK, "room": ROOM}, ["workload_id", "day", "lesson"])
def place_lesson(user, workload_id, day, lesson, every_other_week=False, double=False, week=None, room=None):
    _check_room(room)
    draft.place(workload_id, every_other_week, 2 if double else 1, day - 1, lesson - 1, _week(week), room)
    return _summary()


@tool(EDIT, "Take a lesson out of the draft; it returns to the unplaced list.", {"lesson_id": ID}, ["lesson_id"])
def remove_lesson(user, lesson_id):
    draft.remove(lesson_id)
    return _summary()


@tool(EDIT, "Lock a lesson so automatic scheduling keeps its time and room, or unlock it.",
      {"lesson_id": ID, "locked": {"type": "boolean"}}, ["lesson_id", "locked"])
def lock_lesson(user, lesson_id, locked):
    draft.set_locked(lesson_id, locked)
    return _summary()


@tool(EDIT, "Undo the latest change to the draft, including automatic scheduling. Repeat to go further back. Lesson ids change.")
def undo(user):
    draft.undo()
    return _summary()


@tool(EDIT, "Remove all lessons that are not locked from the draft. Can be undone.", destructive=True)
def clear_draft(user):
    draft.clear()
    return _summary()


@tool(EDIT, "Start automatic scheduling in the background. By default it replaces every lesson that is not locked. With "
            "keep_current it repairs the current draft instead: fixes violations and places missing lessons while moving "
            "as few lessons as possible. Prefer that after a change to a timetable people already use. Can be undone. "
            "Then call get_overview every 10-15 seconds until draft.generation.finished is true. If the rules "
            "contradict each other, the messages name the teachers, classes or rooms involved and the draft stays as it was.",
      {"seconds": {"enum": list(generation.SECONDS), "description": "Search time. 60 suits a school of about 12 classes."},
       "keep_current": {"type": "boolean", "description": "Change the current draft as little as possible. Default false."}},
      destructive=True)
def start_generation(user, seconds=60, keep_current=False):
    generation.enqueue(user, seconds, keep_current)
    return _summary()


@tool(EDIT, "Stop automatic scheduling. The draft stays as it was.")
def cancel_generation(user):
    generation.cancel()
    return _summary()


@tool(PUBLISH, "Publish the draft. Teachers see it at once, and pupils and parents too if public access is on. Requires a "
               "complete draft without violations. Ask the person before calling this.", destructive=True)
def publish(user):
    return {"version": draft.publish(user).pk}
