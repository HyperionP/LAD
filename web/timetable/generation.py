"""Automatic scheduling jobs: queued by the web app, carried out by `manage.py run_worker`."""

import logging
import multiprocessing
import queue as queues
import time

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from lad_solver import Lesson as SolverLesson
from lad_solver import Status as SolverStatus
from lad_solver import check, compare, measure
from lad_solver.changes import known

from . import draft
from .languages import stored
from .models import Generation, Lesson, Room, SchoolSettings
from .solver_process import run

log = logging.getLogger(__name__)
# Messages of a job are stored in Ukrainian and translated when shown, hence `gettext_noop`.
SECONDS = (15, 30, 60, 180, 300)
CHANGED = gettext_noop("Довідники або навантаження змінилися під час розрахунку. Чернетку не змінено, запустіть складання ще раз.")


def enqueue(user, seconds, keep=False) -> Generation:
    """Queue a new timetable or, with `keep`, a repair that changes the draft as little as possible."""
    if seconds not in SECONDS:
        raise draft.DraftError(_("Невідомий ліміт часу."))
    with draft.change():
        school = draft.build_school()
        if not school.requirements:
            raise draft.DraftError(_("Спочатку заповніть навантаження."))
        if not school.periods:
            raise draft.DraftError(_("Спочатку задайте розклад дзвінків у налаштуваннях."))
        if keep:
            lessons = [draft.as_solver(x) for x in draft.draft_lessons()]
            if not lessons:
                raise draft.DraftError(_("Чернетка порожня, тож зберігати нічого. Натисніть «Скласти розклад»."))
            if not check(school, lessons) and not measure(school, lessons).class_gaps:
                raise draft.DraftError(_("Чернетка повна, без порушень і вікон у класів. Змінювати нічого не потрібно."))
        return Generation.objects.create(created_by=user, seconds=seconds, keep=keep)


def cancel():
    Generation.objects.filter(status__in=Generation.ACTIVE).update(
        status=Generation.Status.CANCELLED, finished=timezone.now())


def recover():
    """A worker has just started, so nothing can really be running."""
    Generation.objects.filter(status=Generation.Status.RUNNING).update(
        status=Generation.Status.FAILED, finished=timezone.now(),
        messages=[gettext_noop("Розрахунок перервано. Запустіть його ще раз.")])


def work_once() -> bool:
    """Carry out the oldest queued job. Returns False if there was none."""
    job = Generation.objects.filter(status=Generation.Status.QUEUED).order_by("pk").first()
    if job is None:
        return False
    claimed = Generation.objects.filter(pk=job.pk, status=Generation.Status.QUEUED).update(
        status=Generation.Status.RUNNING, started=timezone.now())
    if not claimed:
        return True
    try:
        school = draft.build_school(draft.locked_lessons())
        previous = tuple(draft.as_solver(x) for x in draft.draft_lessons()) if job.keep else None
        result = _search(job, school, previous)
        if result is not None:
            _finish(job, school, result, previous)
    except Exception:
        log.exception("Generation %s failed", job.pk)
        _close(job, Generation.Status.FAILED, [gettext_noop("Під час розрахунку сталася помилка. Подробиці — у журналі обробника.")])
    return True


def _search(job, school, previous=None):
    """The solver's result, or None if the job was cancelled."""
    context = multiprocessing.get_context("spawn")
    results = context.Queue()
    process = context.Process(target=run, args=(school, job.seconds, settings.SOLVER_WORKERS, previous, results), daemon=True)
    process.start()
    try:
        # The limit covers the search; explaining a contradiction and starting up take longer.
        deadline = time.monotonic() + job.seconds + 120
        while time.monotonic() < deadline:
            try:
                result = results.get(timeout=0.5)
            except queues.Empty:
                if not Generation.objects.filter(pk=job.pk, status=Generation.Status.RUNNING).exists():
                    return None
                if not process.is_alive() and results.empty():
                    raise RuntimeError(f"Solver process exited with code {process.exitcode}")
            else:
                if isinstance(result, Exception):
                    raise result
                return result
        raise TimeoutError("Solver process did not finish in time")
    finally:
        process.terminate()
        process.join()


def _close(job, status, messages=(), **fields) -> bool:
    return bool(Generation.objects.filter(pk=job.pk, status=Generation.Status.RUNNING).update(
        status=status, messages=list(messages), finished=timezone.now(), **fields))


def _finish(job, school, result, previous=None):
    if result.status is SolverStatus.INFEASIBLE:
        _close(job, Generation.Status.INFEASIBLE, [stored(p.message) for p in result.problems])
        return
    if result.status is SolverStatus.TIME_LIMIT:
        _close(job, Generation.Status.TIME_LIMIT, [
            gettext_noop("Розклад не знайдено, але й несумісність умов не доведено. Збільште час пошуку.")])
        return
    with transaction.atomic():
        SchoolSettings.objects.select_for_update().get(pk=1)
        locks = draft.locked_lessons()
        if draft.build_school(locks) != school:
            _close(job, Generation.Status.FAILED, [CHANGED])
            return
        changes = _changes(school, previous, result.lessons) if job.keep else None
        if not _close(job, Generation.Status.SOLVED, optimal=result.optimal, changes=changes):
            return  # Cancelled at the last moment.
        draft.remember(draft.REPAIR if job.keep else gettext_noop("Автоматичне складання"))
        rooms = dict(Room.objects.values_list("name", "pk"))
        locked = {(x.requirement_id, x.slot, x.week) for x in locks}
        Lesson.objects.all().delete()
        Lesson.objects.bulk_create(_row(x, rooms, locked) for x in result.lessons)


def _changes(school, previous, lessons) -> dict:
    found, items = compare(known(school, previous), lessons), {str(w.pk): w for w in draft.workloads()}

    def place(x):
        return {"day": x.day, "period": x.period, "week": x.week, "room": x.room_id}

    def pairs(kind):
        return [{**draft._label(items[a.requirement_id]), "before": place(a), "after": place(b)} for a, b in kind]

    return {"moved": pairs(found.moved), "rooms": pairs(found.rooms), "added": len(found.added), "removed": len(found.removed)}


def _row(x: SolverLesson, rooms, locked):
    return Lesson(
        workload_id=int(x.requirement_id), day=x.day, period=x.period, week=x.week, room_id=rooms[x.room_id],
        locked=(x.requirement_id, x.slot, x.week) in locked)
