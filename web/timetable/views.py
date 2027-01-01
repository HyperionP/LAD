import json
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_GET, require_POST

from . import api as programs
from . import draft, excel, forms, generation, pdf, records, stats, substitutions, summary
from .access import admin_only, scheduler_only
from .languages import local, number
from .models import (
    Absence, AccessKey, Equipment, ImportFile, Publication, Room, RoomType, SchoolClass, SchoolSettings, Subject, Teacher, User,
    Workload, natural,
)

# --- Published timetable ----------------------------------------------------------


def current_week(settings):
    """0 for an odd week, 1 for an even one, None if not configured."""
    return substitutions.week_of(settings, timezone.localdate())


def _payload(data, lessons, views):
    keys = {"class": "class", "teacher": "teacher", "room": "room"}
    return {
        "days": [local(day) for day in data["days"]], "bells": data["bells"],
        "views": {view: sorted({x[keys[view]] for x in lessons}, key=natural) for view in views},
        "lessons": [{k: v for k, v in x.items() if k not in ("teacher_id", "workload")} for x in lessons],
    }


def _workbook(content, name):
    response = HttpResponse(content, content_type=excel.CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{name}-{timezone.localdate():%Y-%m-%d}.xlsx"'
    return response


@require_GET
def home(request):
    """The published timetable, limited on the server to what this visitor may see."""
    settings, user = SchoolSettings.get(), request.user
    teacher = getattr(user, "teacher", None) if user.is_authenticated else None
    staff = user.is_authenticated and (user.can_schedule or user.can_administer)
    if not (staff or teacher or settings.public_access):
        if user.is_authenticated:
            return render(request, "timetable/home.html", {"no_access": True}, status=403)
        return redirect("login")

    publications = Publication.objects.select_related("created_by")
    version = request.GET.get("version")
    if version and user.is_authenticated and user.can_schedule and version.isdecimal():
        publication = get_object_or_404(publications, pk=version)
    else:
        publication = publications.first()
    context = {"publication": publication, "old": bool(version), "week": current_week(settings)}
    if publication:
        data = publication.data
        if staff:
            context["data"] = _payload(data, data["lessons"], ["class", "teacher", "room"])
        elif teacher and request.GET.get("view") != "classes":
            own = [x for x in data["lessons"] if x["teacher_id"] == teacher.pk]
            context["data"] = _payload(data, own, ["teacher"])
        elif settings.public_access:
            context["data"] = _payload(data, data["lessons"], ["class"])
        else:
            return redirect("home")
        context["alternating"] = any(x["week"] is not None for x in context["data"]["lessons"])
    if request.GET.get("format") == "xlsx" and context.get("data", {}).get("lessons"):
        return _workbook(excel.timetable_workbook(context["data"], context["data"]["views"]), _("rozklad"))
    context["switch"] = teacher is not None and not staff and settings.public_access
    return render(request, "timetable/home.html", context)


# --- Editor -----------------------------------------------------------------------


@scheduler_only
@require_GET
def editor(request):
    return render(request, "timetable/editor.html", {"seconds": generation.SECONDS, "has_data": Workload.objects.exists()})


def api(view):
    """JSON view for the editor. A refused change returns 409 with the reason."""
    @wraps(view)
    def wrapped(request):
        if not (request.user.is_authenticated and request.user.can_schedule):
            return JsonResponse({"error": _("Сеанс завершено або бракує прав. Увійдіть ще раз.")}, status=403)
        try:
            body = json.loads(request.body) if request.method == "POST" else request.GET
            result = view(request, body)
        except draft.DraftError as error:
            return JsonResponse({"error": str(error)}, status=409)
        except (KeyError, TypeError, ValueError):
            return JsonResponse({"error": _("Некоректний запит.")}, status=400)
        return JsonResponse(draft.state() if result is None else result)
    return wrapped


@require_GET
@api
def editor_state(request, body):
    return None


def _where(body):
    week = body.get("week")
    week = None if week in (None, "") else int(week)
    if week not in (None, 0, 1):
        raise ValueError(week)
    room = body.get("room") or None
    if room is not None and not Room.objects.filter(name=room).exists():
        raise draft.DraftError(_("Такого кабінету вже немає."))
    return week, room


@require_GET
@api
def editor_options(request, body):
    week, room = _where(body)
    if body.get("lesson"):
        moving, week, found = draft.lesson_options(draft.find_lesson(int(body["lesson"])), week, room)
        return {"slots": found, "moving": [x.pk for x in moving], "week": week}
    workload = draft.workloads().filter(pk=int(body["workload"])).first()
    if workload is None:
        raise draft.DraftError(_("Цього навантаження вже немає."))
    week, found = draft.new_options(workload, body["alternate"] == "true", int(body["length"]), week, room)
    return {"slots": found, "moving": [], "week": week}


@require_POST
@api
def editor_change(request, body):
    action = body["action"]
    if action in ("move", "place"):
        week, room = _where(body)
        day, period = int(body["day"]), int(body["period"])
        if action == "move":
            draft.move(int(body["lesson"]), day, period, week, room)
        else:
            draft.place(int(body["workload"]), bool(body["alternate"]), int(body["length"]), day, period, week, room)
    elif action == "remove":
        draft.remove(int(body["lesson"]))
    elif action == "lock":
        draft.set_locked(int(body["lesson"]), bool(body["locked"]))
    elif action == "undo":
        draft.undo()
    elif action == "clear":
        draft.clear()
    elif action == "generate":
        generation.enqueue(request.user, int(body["seconds"]), keep=body.get("keep") is True)
    elif action == "cancel":
        generation.cancel()
    elif action == "publish":
        draft.publish(request.user)
    else:
        raise ValueError(action)


@scheduler_only
def versions(request):
    if request.method == "POST":
        publication = get_object_or_404(Publication, pk=request.POST.get("version"))
        try:
            draft.restore(publication)
        except draft.DraftError as error:
            messages.error(request, str(error))
            return redirect("versions")
        messages.success(request, _("Версію %(number)s відновлено в чернетці. Перевірте її перед публікацією.") % {"number": publication.pk})
        return redirect("editor")
    return render(request, "timetable/versions.html", {
        "publications": Publication.objects.select_related("created_by").defer("data")[:100]})


# --- Reference data ---------------------------------------------------------------


class Kind:
    def __init__(self, model, form, title, one, columns, uses=(), queryset=None, order=natural):
        self.model, self.form, self.title, self.one, self.columns = model, form, title, one, columns
        self.uses, self.queryset, self.order = uses, queryset or model.objects.all, order


def _workloads_with_lessons():
    return draft.workloads().annotate(placed=Count("lessons"))


def _pairs(count):
    return _(" (пар: %(number)s)") % {"number": count} if count else ""


def _load(w):
    parts = []
    if w.per_week:
        parts.append(_("%(number)s щотижня") % {"number": w.per_week} + _pairs(w.doubles))
    if w.alternate:
        parts.append(_("%(number)s через тиждень") % {"number": w.alternate} + _pairs(w.alternate_doubles))
    return " + ".join(parts)


# `uses` lists many-to-many relations that deletion would otherwise silently drop from a rule.
KINDS = {
    "classes": Kind(SchoolClass, forms.ClassForm, _("Класи"), _("клас"), [
        (_("Назва"), str), (_("Учнів"), lambda c: c.size),
        (_("Уроків на день"), lambda c: _("до %(number)s") % {"number": c.max_per_day} if c.max_per_day else "—"),
        (_("Підгрупи"), lambda c: ", ".join(g.name for g in c.groups.all()) or "—"),
    ], queryset=lambda: SchoolClass.objects.prefetch_related("groups")),
    "teachers": Kind(Teacher, forms.TeacherForm, _("Учителі"), _("учителя"), [
        (_("Ім’я"), str), (_("Недоступних годин"), lambda t: len(t.unavailable) or "—"),
        (_("Небажаних годин"), lambda t: len(t.undesired) or "—"),
    ]),
    "subjects": Kind(Subject, forms.SubjectForm, _("Предмети"), _("предмет"), [(_("Назва"), str), (_("Колір"), Subject.get_color_display)]),
    "rooms": Kind(Room, forms.RoomForm, _("Кабінети"), _("кабінет"), [
        (_("Назва"), str), (_("Тип"), lambda r: r.type), (_("Місткість"), lambda r: r.capacity),
        (_("Обладнання"), lambda r: ", ".join(e.name for e in r.equipment.all()) or "—"),
    ], uses=records.KINDS["rooms"].uses, queryset=lambda: Room.objects.select_related("type").prefetch_related("equipment")),
    "room-types": Kind(RoomType, forms.RoomTypeForm, _("Типи кабінетів"), _("тип кабінету"), [(_("Назва"), str)]),
    "equipment": Kind(Equipment, forms.EquipmentForm, _("Обладнання"), _("обладнання"), [(_("Назва"), str)], uses=["workload_set", "room_set"]),
    "workload": Kind(Workload, forms.WorkloadForm, _("Навантаження"), _("навантаження"), [
        (_("Клас"), lambda w: w.audience), (_("Предмет"), lambda w: w.subject), (_("Учитель"), lambda w: w.teacher),
        (_("Уроків"), _load), (_("Розставлено"), lambda w: _("%(used)s з %(all)s") % {"used": w.placed, "all": w.per_week + w.alternate}),
    ], queryset=_workloads_with_lessons, order=lambda w: (natural(w.school_class), str(w.subject), str(w.group))),
}


def _kind(name) -> Kind:
    if name not in KINDS:
        raise Http404
    return KINDS[name]


def _hours(items):
    return number(f"{sum(w.per_week + w.alternate / 2 for w in items):g}")


@scheduler_only
@require_GET
def data_list(request, kind):
    k = _kind(kind)
    items = k.queryset()
    context = {"kind": kind, "k": k, "kinds": KINDS}
    if kind == "workload":
        for name, field in (("class", "school_class"), ("teacher", "teacher")):
            if (request.GET.get(name) or "").isdecimal():
                items = items.filter(**{field: request.GET[name]})
        context |= {"classes": sorted(SchoolClass.objects.all(), key=natural), "teachers": Teacher.objects.all(), "hours": _hours(items)}
    items = sorted(items, key=k.order)
    context["rows"] = [(item.pk, [get(item) for _, get in k.columns]) for item in items]
    return render(request, "timetable/data_list.html", context)


@scheduler_only
def data_edit(request, kind, pk=None):
    k = _kind(kind)
    instance = get_object_or_404(k.model, pk=pk) if pk else None
    initial = {}
    if instance is None and kind == "workload":  # Defaults kept by "save and add another".
        initial = {name: request.GET[name] for name in ("subject", "teacher", "room_type") if name in request.GET}
    form = k.form(request.POST or None, instance=instance, initial=initial)
    groups = None
    if kind == "classes":
        groups = forms.GroupFormSet(request.POST or None, instance=form.instance, prefix="groups")
    if request.method == "POST" and form.is_valid() and (groups is None or groups.is_valid()):
        try:
            with transaction.atomic():
                saved = form.save()
                if groups is not None:
                    groups.save()
        except ProtectedError:
            messages.error(request, _("Підгрупу використано в навантаженні, тому її не можна вилучити. Зміни не збережено."))
            return redirect(request.path)
        messages.success(request, _("Збережено: %(name)s") % {"name": saved})
        if "another" in request.POST:
            query = ""
            if kind == "workload":
                query = f"?subject={saved.subject_id}&teacher={saved.teacher_id}&room_type={saved.room_type_id or ''}"
            return redirect(f"/data/{kind}/new/{query}")
        return redirect("data_list", kind)
    return render(request, "timetable/data_form.html", {
        "kind": kind, "k": k, "kinds": KINDS, "form": form, "groups": groups, "instance": instance},
        status=422 if request.method == "POST" else 200)


@scheduler_only
def data_delete(request, kind, pk):
    k = _kind(kind)
    instance = get_object_or_404(k.model, pk=pk)
    if request.method == "POST":
        name = str(instance)
        try:
            records.delete(instance, k.uses)
        except records.RecordError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, _("Вилучено: %(name)s") % {"name": name})
        return redirect("data_list", kind)
    return render(request, "timetable/confirm_delete.html", {"kind": kind, "kinds": KINDS, "k": k, "instance": instance})


# --- Substitutions ----------------------------------------------------------------


def _date(text):
    try:
        found = timezone.datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise Http404 from None
    if not 2000 <= found.year <= 2100:
        raise Http404
    return found


def _school_day(date, step):
    """The date itself (step 0) or its neighbour, skipping days without lessons."""
    days = SchoolSettings.get().days
    date += timezone.timedelta(days=step)
    while date.weekday() >= days:
        date += timezone.timedelta(days=step or 1)
    return date


def _day_url(date):
    return f"{reverse('substitutions')}?date={date:%Y-%m-%d}"


@login_required
@require_GET
def substitution_day(request):
    """The changes of one day. Teachers see only the lines that concern them."""
    user, own = request.user, getattr(request.user, "teacher", None)
    staff = user.can_schedule or user.can_administer
    if not (staff or own):
        raise PermissionDenied
    today = timezone.localdate()
    date = _date(request.GET["date"]) if request.GET.get("date") else _school_day(today, 0)
    day = substitutions.Day(date)
    rows = day.rows if staff else [
        x for x in day.rows if x.absence.teacher_id == own.pk or x.decision and x.decision.teacher_id == own.pk]
    if rows and request.GET.get("format") == "xlsx":
        content = excel.substitutions_workbook(day, rows, SchoolSettings.get().name)
        response = HttpResponse(content, content_type=excel.CONTENT_TYPE)
        response["Content-Disposition"] = f'attachment; filename="{_("zaminy")}-{date:%Y-%m-%d}.xlsx"'
        return response
    context = {
        "day": day, "today": today, "open": sum(x.open for x in rows), "staff": staff,
        "previous": _school_day(date, -1), "next": _school_day(date, 1),
        "rows": [(x, day.time(x), day.candidates(x)[0][:1] if user.can_schedule and x.open and x.lesson else []) for x in rows]}
    if user.can_schedule:
        context["upcoming"] = (
            Absence.objects.filter(end__gte=today).exclude(pk__in=[x.pk for x in day.absences]).select_related("teacher"))
    return render(request, "timetable/substitutions.html", context)


@scheduler_only
def substitution_choice(request, day, absence, period):
    date = _date(day)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "withdraw":
                substitutions.withdraw(date, absence, period)
            elif action == "cancel":
                substitutions.decide(request.user, date, absence, period, None)
            elif (request.POST.get("teacher") or "").isdecimal():
                teacher = get_object_or_404(Teacher, pk=request.POST["teacher"])
                substitutions.decide(request.user, date, absence, period, teacher)
            else:
                raise Http404
        except substitutions.SubstitutionError as error:
            messages.error(request, str(error))
        return redirect(_day_url(date))
    found = substitutions.Day(date)
    row = found.find(absence, period)
    if row is None or row.lesson is None:
        messages.error(request, _("Цього уроку вже немає. Перелік оновлено."))
        return redirect(_day_url(date))
    candidates, others = found.candidates(row)
    return render(request, "timetable/substitution_choice.html", {
        "day": found, "row": row, "time": found.time(row), "candidates": candidates, "others": others})


@scheduler_only
def absence_edit(request, pk=None):
    instance = get_object_or_404(Absence, pk=pk) if pk else None
    initial = {}
    if instance is None and request.GET.get("date"):
        initial["start"] = _date(request.GET["date"])
    form = forms.AbsenceForm(request.POST or None, instance=instance, initial=initial)
    if request.method == "POST" and form.is_valid():
        dropped = substitutions.save_absence(form)
        messages.success(request, _("Збережено: %(name)s") % {"name": form.instance})
        if dropped:
            messages.warning(request, _("Знято замін, які більше не потрібні: %(number)s") % {"number": dropped})
        return redirect(_day_url(_school_day(form.instance.start, 0)))
    return render(request, "timetable/absence_form.html", {"form": form, "instance": instance},
                  status=422 if request.method == "POST" else 200)


@scheduler_only
def absence_delete(request, pk):
    instance = get_object_or_404(Absence.objects.select_related("teacher"), pk=pk)
    if request.method == "POST":
        start, name = instance.start, str(instance)
        instance.delete()
        messages.success(request, _("Вилучено: %(name)s") % {"name": name})
        return redirect(_day_url(_school_day(start, 0)))
    return render(request, "timetable/absence_delete.html", {"absence": instance, "number": instance.substitutions.count()})


# --- Statistics -------------------------------------------------------------------


def _chosen_source(request):
    """The latest publication, whether to use the draft instead, and what to call it."""
    publication = Publication.objects.first()
    is_draft = request.user.can_schedule and (request.GET.get("source") == "draft" or publication is None)
    if is_draft:
        return publication, True, str(_("чернетка"))
    return publication, False, publication and (
        _("версія %(number)s від %(date)s") % {
            "number": publication.pk, "date": f"{timezone.localtime(publication.created):%d.%m.%Y}"})


@login_required
@require_GET
def teachers_summary(request):
    """All teachers' week on one landscape sheet."""
    if not (request.user.can_schedule or request.user.can_administer):
        raise PermissionDenied
    publication, is_draft, source = _chosen_source(request)
    data = summary.summary(draft.state() if is_draft else publication.data) if is_draft or publication else None
    if data and data["rows"] and request.GET.get("format") == "xlsx":
        return _workbook(excel.summary_workbook(data, SchoolSettings.get().name, source), _("rozklad-uchyteliv"))
    return render(request, "timetable/summary.html", {
        "data": data, "source": source, "is_draft": is_draft, "publication": publication,
        "numbers": range(1, data["periods"] + 1) if data else [], "note": summary.WEEKS_NOTE})


@login_required
@require_GET
def statistics(request, section=None, key=None):
    """Statistics for schedulers and administrators; a teacher sees only their own."""
    user, own = request.user, getattr(request.user, "teacher", None)
    staff = user.can_schedule or user.can_administer
    if not (staff or own):
        raise PermissionDenied
    if section is not None and section not in stats.SECTIONS:
        raise Http404
    if not staff and section is not None:
        return redirect("stats")

    publication, is_draft, source = _chosen_source(request)
    context = {"staff": staff, "is_draft": is_draft, "publication": publication, "section": section}
    if not (is_draft or publication):
        return render(request, "timetable/stats.html", context)
    query = "?source=draft" if is_draft and publication else ""

    sort = request.GET.get("sort", "")
    sort = int(sort) if sort.removeprefix("-").isdecimal() and len(sort) < 4 else None
    if not staff:
        data = stats.Statistics.of_teacher(publication, own)
        name = next(iter(data.by["teachers"]), own.name)
        report = data.detail("teachers", name)
    else:
        data = stats.Statistics.of_draft() if is_draft else stats.Statistics.of_publication(publication)
        if key is not None:
            name = data.find(section, key)
            if name is None:
                raise Http404
            report = data.detail(section, name)
        else:
            report = data.section(section, sort) if section else data.overview()

    output = request.GET.get("format")
    if output in ("xlsx", "pdf"):
        reports = data.everything() if staff and section is None else [report]
        school, file = SchoolSettings.get().name, f"{_('statystyka')}-{section or (_('usi') if staff else _('moya'))}"
        if output == "xlsx":
            return _workbook(excel.statistics_workbook(reports, school, source), file)
        response = HttpResponse(pdf.render(reports, school, source), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{file}-{timezone.localdate():%Y-%m-%d}.pdf"'
        return response

    def url(name):
        return reverse("stats_detail", args=[name.section, stats.key(name)]) + query

    def cell(table, column, value, top):
        size = min(100, 100 * value / top) if column.kind != "text" and top else 0
        return {
            "text": stats.show(value, column.kind), "url": url(value) if staff and isinstance(value, stats.Name) else None,
            "number": column.kind != "text", "bar": f"{size:.0f}" if column.bar else None,
            "heat": f"{0.45 * size:.0f}" if table.heat and column.kind != "text" else None}

    tables = []
    for table in report.tables:
        numbers = [v for row in table.rows for c, v in zip(table.columns, row) if c.kind != "text"]
        tops = [
            100 if c.kind == "percent" else max(numbers if table.heat else [row[i] for row in table.rows], default=0)
            if c.kind != "text" else 0 for i, c in enumerate(table.columns)]
        head = []
        for position, column in enumerate(table.columns, 1):
            item = {"label": column.label, "number": column.kind != "text"}
            if section and key is None:
                now = data.sorted_by
                descending = now > 0 if abs(now) == position else column.kind != "text"
                parameters = request.GET.copy()
                parameters["sort"] = f"{'-' if descending else ''}{position}"
                item |= {"url": "?" + parameters.urlencode(), "order": (
                    None if abs(now) != position else "descending" if now < 0 else "ascending")}
            head.append(item)
        tables.append({
            "title": table.title, "note": table.note, "heat": table.heat, "head": head, "wide": table.heat,
            "url": reverse("stats_section", args=[table.section]) + query if table.section and section is None else None,
            "rows": [[cell(table, c, v, t) for c, v, t in zip(table.columns, row, tops)] for row in table.rows]})

    context |= {
        "report": report, "tables": tables, "source": source, "query": query,
        "facts": [(c.label, stats.show(v, c.kind)) for c, v in report.facts],
        "sections": [(k, s.title) for k, s in stats.SECTIONS.items()], "detail": key is not None or not staff}
    downloads = request.GET.copy()
    for output in ("xlsx", "pdf"):
        downloads["format"] = output
        context[f"{output}_url"] = "?" + downloads.urlencode()
    if key is not None:
        names = [stats.Name(x, section) for x in data.by[section]]
        at = names.index(name)
        context |= {
            "section_title": stats.SECTIONS[section].title, "choices": [(url(x), x, x == name) for x in names],
            "previous": (url(names[at - 1]), names[at - 1]) if at else None,
            "next": (url(names[at + 1]), names[at + 1]) if at + 1 < len(names) else None}
    return render(request, "timetable/stats.html", context)


# --- Excel ------------------------------------------------------------------------


@scheduler_only
@require_GET
def excel_download(request, what):
    if what == "timetable":
        return _workbook(excel.timetable_workbook(draft.state(), excel.VIEWS), _("chernetka"))
    return _workbook(excel.data_workbook(empty=what == "template"), _("shablon") if what == "template" else _("dani"))


@scheduler_only
def excel_import(request):
    """Upload shows what would change; a second step applies exactly that file."""
    form, report, waiting = forms.ImportForm(), None, None
    if request.method == "POST":
        try:
            if "apply" in request.POST:
                waiting = ImportFile.objects.filter(user=request.user, pk=request.POST["apply"]).first()
                if waiting is None:
                    messages.error(request, _("Цей файл уже опрацьовано або замінено. Завантажте його ще раз."))
                    return redirect("excel")
                report = excel.import_data(bytes(waiting.content), waiting.replace_workload, confirmed=waiting.preview)
                if report.stale and not report.errors:
                    waiting.preview = report.digest
                    waiting.save()
                elif not report.errors:
                    waiting.delete()
                    messages.success(
                        request, _("Імпорт завершено. Додано: %(created)s, змінено: %(updated)s, вилучено: %(deleted)s.") % {
                            "created": len(report.created), "updated": len(report.updated), "deleted": len(report.deleted)})
                    return redirect("data_list", "workload")
            else:
                form = forms.ImportForm(request.POST, request.FILES)
                if form.is_valid():
                    upload, replace = form.cleaned_data["file"], form.cleaned_data["replace_workload"]
                    if upload.size > excel.MAX_BYTES:
                        raise excel.FileError(_("Файл завеликий. Найбільший розмір — 5 МБ."))
                    content = upload.read()
                    report = excel.import_data(content, replace)
                    ImportFile.objects.filter(user=request.user).delete()
                    if report.changes and not report.errors:
                        waiting = ImportFile.objects.create(
                            user=request.user, content=content, replace_workload=replace, preview=report.digest)
        except (excel.FileError, draft.DraftError) as error:
            messages.error(request, str(error))
            return redirect("excel")
    return render(request, "timetable/excel.html", {
        "form": form, "report": report, "waiting": waiting, "kind": "excel", "kinds": KINDS})


# --- Access keys for programs -----------------------------------------------------


@scheduler_only
def access_keys(request):
    form, key = forms.AccessKeyForm(request.POST if "name" in request.POST else None), None
    if request.method == "POST" and "revoke" in request.POST:
        if request.POST["revoke"].isdecimal():
            AccessKey.objects.filter(user=request.user, pk=request.POST["revoke"]).delete()
            messages.success(request, _("Ключ відкликано."))
        return redirect("access_keys")
    if request.method == "POST" and form.is_valid():
        days = form.cleaned_data["days"]
        expires = timezone.now() + timezone.timedelta(days=days) if days else None
        key = programs.create_key(request.user, form.cleaned_data["name"], form.cleaned_data["level"], expires)
        form = forms.AccessKeyForm()
    response = render(request, "timetable/access_keys.html", {
        "form": form, "new_key": key, "keys": request.user.access_keys.all(), "now": timezone.now(),
        "mcp_url": request.build_absolute_uri("/mcp"), "api_url": request.build_absolute_uri("/api/v1/openapi.json")})
    response["Cache-Control"] = "no-store"
    return response


# --- Administration ---------------------------------------------------------------


@admin_only
def school_settings(request):
    from .models import Bell

    form = forms.SettingsForm(request.POST or None, instance=SchoolSettings.get())
    bells = forms.BellFormSet(request.POST or None, queryset=Bell.objects.all(), prefix="bells")
    if request.method == "POST" and form.is_valid() and bells.is_valid():
        try:
            with draft.change(gettext_noop("Зміна сітки уроків")):
                form.save()
                bells.save()
                dropped = draft.drop_outside_grid()
        except draft.DraftError as error:
            messages.error(request, str(error))
            return redirect("settings")
        messages.success(request, _("Налаштування збережено."))
        if dropped:
            messages.warning(request, _("Уроків поза новою сіткою вилучено з чернетки: %(number)s.") % {"number": dropped})
        return redirect("settings")
    return render(request, "timetable/settings.html", {"form": form, "bells": bells})


@admin_only
@require_GET
def users(request):
    return render(request, "timetable/users.html", {"users": User.objects.select_related("teacher").order_by("username")})


@admin_only
def user_edit(request, pk=None):
    user = get_object_or_404(User, pk=pk) if pk else None
    if user and user.is_superuser and not request.user.is_superuser:
        messages.error(request, _("Головного адміністратора може змінити лише він сам."))
        return redirect("users")
    form = (forms.UserForm if user else forms.NewUserForm)(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        if user == request.user and not (form.cleaned_data["is_active"] and (form.cleaned_data["is_admin"] or user.is_superuser)):
            form.add_error(None, _("Не можна позбавити себе доступу адміністратора."))
        else:
            form.save()
            messages.success(request, _("Користувача збережено."))
            return redirect("users")
    return render(request, "timetable/user_form.html", {"form": form, "edited": user})


@admin_only
def user_password(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user.is_superuser and not request.user.is_superuser:
        messages.error(request, _("Пароль головного адміністратора може змінити лише він сам."))
        return redirect("users")
    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Пароль змінено: %(name)s") % {"name": user.username})
        return redirect("users")
    return render(request, "timetable/user_form.html", {"form": form, "edited": user, "password": True})


@login_required
def after_login(request):
    return redirect("editor" if request.user.can_schedule else "home")
