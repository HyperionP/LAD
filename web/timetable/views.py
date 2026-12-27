import json
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import api as programs
from . import draft, excel, forms, generation, records
from .access import admin_only, scheduler_only
from .models import (
    AccessKey, Equipment, ImportFile, Publication, Room, RoomType, SchoolClass, SchoolSettings, Subject, Teacher, User, Workload,
    natural,
)

# --- Published timetable ----------------------------------------------------------


def current_week(settings):
    """0 for an odd week, 1 for an even one, None if not configured."""
    if settings.odd_week_from is None:
        return None
    start = settings.odd_week_from - timezone.timedelta(days=settings.odd_week_from.weekday())
    return (timezone.localdate() - start).days // 7 % 2


def _payload(data, lessons, views):
    keys = {"class": "class", "teacher": "teacher", "room": "room"}
    return {
        "days": data["days"], "bells": data["bells"],
        "views": {view: sorted({x[keys[view]] for x in lessons}) for view in views},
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
        return _workbook(excel.timetable_workbook(context["data"], context["data"]["views"]), "rozklad")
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
            return JsonResponse({"error": "Сеанс завершено або бракує прав. Увійдіть ще раз."}, status=403)
        try:
            body = json.loads(request.body) if request.method == "POST" else request.GET
            result = view(request, body)
        except draft.DraftError as error:
            return JsonResponse({"error": str(error)}, status=409)
        except (KeyError, TypeError, ValueError):
            return JsonResponse({"error": "Некоректний запит."}, status=400)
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
        raise draft.DraftError("Такого кабінету вже немає.")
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
        raise draft.DraftError("Цього навантаження вже немає.")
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
        generation.enqueue(request.user, int(body["seconds"]))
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
        messages.success(request, f"Версію {publication.pk} відновлено в чернетці. Перевірте її перед публікацією.")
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


def _load(w):
    parts = []
    if w.per_week:
        parts.append(f"{w.per_week} щотижня" + (f" (пар: {w.doubles})" if w.doubles else ""))
    if w.alternate:
        parts.append(f"{w.alternate} через тиждень" + (f" (пар: {w.alternate_doubles})" if w.alternate_doubles else ""))
    return " + ".join(parts)


# `uses` lists many-to-many relations that deletion would otherwise silently drop from a rule.
KINDS = {
    "classes": Kind(SchoolClass, forms.ClassForm, "Класи", "клас", [
        ("Назва", str), ("Учнів", lambda c: c.size), ("Уроків на день", lambda c: f"до {c.max_per_day}" if c.max_per_day else "—"),
        ("Підгрупи", lambda c: ", ".join(g.name for g in c.groups.all()) or "—"),
    ], queryset=lambda: SchoolClass.objects.prefetch_related("groups")),
    "teachers": Kind(Teacher, forms.TeacherForm, "Учителі", "учителя", [
        ("Ім’я", str), ("Недоступних годин", lambda t: len(t.unavailable) or "—"),
        ("Небажаних годин", lambda t: len(t.undesired) or "—"),
    ]),
    "subjects": Kind(Subject, forms.SubjectForm, "Предмети", "предмет", [("Назва", str), ("Колір", Subject.get_color_display)]),
    "rooms": Kind(Room, forms.RoomForm, "Кабінети", "кабінет", [
        ("Назва", str), ("Тип", lambda r: r.type), ("Місткість", lambda r: r.capacity),
        ("Обладнання", lambda r: ", ".join(e.name for e in r.equipment.all()) or "—"),
    ], uses=records.KINDS["rooms"].uses, queryset=lambda: Room.objects.select_related("type").prefetch_related("equipment")),
    "room-types": Kind(RoomType, forms.RoomTypeForm, "Типи кабінетів", "тип кабінету", [("Назва", str)]),
    "equipment": Kind(Equipment, forms.EquipmentForm, "Обладнання", "обладнання", [("Назва", str)], uses=["workload_set", "room_set"]),
    "workload": Kind(Workload, forms.WorkloadForm, "Навантаження", "навантаження", [
        ("Клас", lambda w: w.audience), ("Предмет", lambda w: w.subject), ("Учитель", lambda w: w.teacher),
        ("Уроків", _load), ("Розставлено", lambda w: f"{w.placed} з {w.per_week + w.alternate}"),
    ], queryset=_workloads_with_lessons, order=lambda w: (natural(w.school_class), str(w.subject), str(w.group))),
}


def _kind(name) -> Kind:
    if name not in KINDS:
        raise Http404
    return KINDS[name]


def _hours(items):
    return f"{sum(w.per_week + w.alternate / 2 for w in items):g}".replace(".", ",")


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
            messages.error(request, "Підгрупу використано в навантаженні, тому її не можна вилучити. Зміни не збережено.")
            return redirect(request.path)
        messages.success(request, f"Збережено: {saved}")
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
            messages.success(request, f"Вилучено: {name}")
        return redirect("data_list", kind)
    return render(request, "timetable/confirm_delete.html", {"kind": kind, "kinds": KINDS, "k": k, "instance": instance})


# --- Excel ------------------------------------------------------------------------


@scheduler_only
@require_GET
def excel_download(request, what):
    if what == "timetable":
        return _workbook(excel.timetable_workbook(draft.state(), excel.VIEWS), "chernetka")
    return _workbook(excel.data_workbook(empty=what == "template"), "shablon" if what == "template" else "dani")


@scheduler_only
def excel_import(request):
    """Upload shows what would change; a second step applies exactly that file."""
    form, report, waiting = forms.ImportForm(), None, None
    if request.method == "POST":
        try:
            if "apply" in request.POST:
                waiting = ImportFile.objects.filter(user=request.user, pk=request.POST["apply"]).first()
                if waiting is None:
                    messages.error(request, "Цей файл уже опрацьовано або замінено. Завантажте його ще раз.")
                    return redirect("excel")
                report = excel.import_data(bytes(waiting.content), waiting.replace_workload, confirmed=waiting.preview)
                if report.stale and not report.errors:
                    waiting.preview = report.digest
                    waiting.save()
                elif not report.errors:
                    waiting.delete()
                    messages.success(
                        request, f"Імпорт завершено. Додано: {len(report.created)}, змінено: {len(report.updated)}, "
                                 f"вилучено: {len(report.deleted)}.")
                    return redirect("data_list", "workload")
            else:
                form = forms.ImportForm(request.POST, request.FILES)
                if form.is_valid():
                    upload, replace = form.cleaned_data["file"], form.cleaned_data["replace_workload"]
                    if upload.size > excel.MAX_BYTES:
                        raise excel.FileError("Файл завеликий. Найбільший розмір — 5 МБ.")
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
            messages.success(request, "Ключ відкликано.")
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
            with draft.change("Зміна сітки уроків"):
                form.save()
                bells.save()
                dropped = draft.drop_outside_grid()
        except draft.DraftError as error:
            messages.error(request, str(error))
            return redirect("settings")
        messages.success(request, "Налаштування збережено.")
        if dropped:
            messages.warning(request, f"Уроків поза новою сіткою вилучено з чернетки: {dropped}.")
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
        messages.error(request, "Головного адміністратора може змінити лише він сам.")
        return redirect("users")
    form = (forms.UserForm if user else forms.NewUserForm)(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        if user == request.user and not (form.cleaned_data["is_active"] and (form.cleaned_data["is_admin"] or user.is_superuser)):
            form.add_error(None, "Не можна позбавити себе доступу адміністратора.")
        else:
            form.save()
            messages.success(request, "Користувача збережено.")
            return redirect("users")
    return render(request, "timetable/user_form.html", {"form": form, "edited": user})


@admin_only
def user_password(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user.is_superuser and not request.user.is_superuser:
        messages.error(request, "Пароль головного адміністратора може змінити лише він сам.")
        return redirect("users")
    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Пароль змінено: {user.username}")
        return redirect("users")
    return render(request, "timetable/user_form.html", {"form": form, "edited": user, "password": True})


@login_required
def after_login(request):
    return redirect("editor" if request.user.can_schedule else "home")
