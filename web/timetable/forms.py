from django import forms
from django.contrib.auth.forms import AuthenticationForm, BaseUserCreationForm
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory, modelformset_factory
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .languages import local
from .models import (
    Absence, AccessKey, Bell, Equipment, Group, LoginFailure, Room, RoomType, SchoolClass, SchoolSettings, Subject, Teacher, User,
    Workload, natural,
)


class LoginForm(AuthenticationForm):
    """Pauses sign-in for a name after repeated failures from one address."""

    ATTEMPTS, PAUSE = 10, timezone.timedelta(minutes=15)

    def clean(self):
        name = (self.cleaned_data.get("username") or "").casefold()
        key = f"{self.request.META.get('REMOTE_ADDR')} {name}"[:300]
        LoginFailure.objects.filter(at__lt=timezone.now() - self.PAUSE).delete()
        if LoginFailure.objects.filter(key=key).count() >= self.ATTEMPTS:
            raise ValidationError(_("Забагато невдалих спроб. Спробуйте за 15 хвилин."))
        try:
            result = super().clean()
        except ValidationError:
            LoginFailure.objects.create(key=key)
            raise
        LoginFailure.objects.filter(key=key).delete()
        return result


class SlotsWidget(forms.CheckboxSelectMultiple):
    template_name = "timetable/slots_widget.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        days, chosen = [local(day) for day in SchoolSettings.get().day_names], set(value or ())
        context["days"] = days
        context["rows"] = [
            (number + 1, bell, [(f"{d}-{number}", day, f"{d}-{number}" in chosen) for d, day in enumerate(days)])
            for number, bell in enumerate(Bell.objects.all())
        ]
        return context


class SlotsField(forms.MultipleChoiceField):
    """Hours of the week as a grid of checkboxes, stored as ["day-period", ...]."""

    widget = SlotsWidget

    def __init__(self, **kwargs):
        super().__init__(required=False, choices=self._choices, **kwargs)

    @staticmethod
    def _choices():
        return [(f"{d}-{p}", "") for d in range(SchoolSettings.get().days) for p in range(Bell.objects.count())]


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ["name", "color"]


class RoomTypeForm(forms.ModelForm):
    class Meta:
        model = RoomType
        fields = ["name"]


class EquipmentForm(forms.ModelForm):
    class Meta:
        model = Equipment
        fields = ["name"]


class RoomForm(forms.ModelForm):
    unavailable = SlotsField(label=_("Недоступні години"))

    class Meta:
        model = Room
        fields = ["name", "type", "capacity", "equipment", "unavailable"]
        widgets = {"equipment": forms.CheckboxSelectMultiple}


class TeacherForm(forms.ModelForm):
    unavailable = SlotsField(label=_("Недоступні години"), help_text=_("Уроків у цей час не буде."))
    undesired = SlotsField(label=_("Небажані години"), help_text=_("Уроки в цей час ставитимуться лише за потреби."))

    class Meta:
        model = Teacher
        fields = ["name", "unavailable", "undesired"]
        help_texts = {"name": _("Наприклад, Олена Петрівна Коваль. У зведеному розкладі буде «Коваль О.П.»")}


class ClassForm(forms.ModelForm):
    unavailable = SlotsField(label=_("Недоступні години"))

    class Meta:
        model = SchoolClass
        fields = ["name", "size", "max_per_day", "unavailable"]


class BaseGroupFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        splits = {}
        for form in self.forms:
            data = getattr(form, "cleaned_data", None)
            if data and not data.get("DELETE") and data.get("split"):
                splits[data["split"]] = splits.get(data["split"], 0) + 1
        for split, count in splits.items():
            if count < 2:
                raise ValidationError(_("Поділ «%(split)s» має складатися щонайменше з двох підгруп.") % {"split": split})


GroupFormSet = inlineformset_factory(
    SchoolClass, Group, fields=["split", "name", "size"], formset=BaseGroupFormSet, extra=2)


class WorkloadForm(forms.ModelForm):
    audience = forms.ChoiceField(label=_("Клас або підгрупа"))

    class Meta:
        model = Workload
        fields = ["subject", "teacher", "per_week", "doubles", "alternate", "alternate_doubles",
                  "room_type", "equipment", "rooms", "preferred_rooms"]
        widgets = {name: forms.CheckboxSelectMultiple for name in ("equipment", "rooms", "preferred_rooms")}

    field_order = ["audience"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "—")]
        for c in sorted(SchoolClass.objects.prefetch_related("groups"), key=natural):
            choices.append((f"c{c.pk}", c.name))
            choices += [(f"g{g.pk}", f"{c.name} · {g.name}") for g in c.groups.all()]
        self.fields["audience"].choices = choices
        w = self.instance
        if w.pk:
            self.initial["audience"] = f"g{w.group_id}" if w.group_id else f"c{w.school_class_id}"

    def clean_audience(self):
        kind, pk = self.cleaned_data["audience"][0], self.cleaned_data["audience"][1:]
        if kind == "g":
            self.instance.group = Group.objects.select_related("school_class").get(pk=pk)
            self.instance.school_class = self.instance.group.school_class
        else:
            self.instance.group, self.instance.school_class = None, SchoolClass.objects.get(pk=pk)
        return self.cleaned_data["audience"]


class AbsenceForm(forms.ModelForm):
    class Meta:
        model = Absence
        fields = ["teacher", "start", "end", "first_lesson", "last_lesson"]
        widgets = {name: forms.DateInput({"type": "date"}, format="%Y-%m-%d") for name in ("start", "end")}
        help_texts = {"end": _("Порожньо — той самий день.")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["end"].required = False

    def clean(self):
        data = super().clean()
        if "end" not in self.errors and not data.get("end"):
            data["end"] = data.get("start")
        return data


class ImportForm(forms.Form):
    file = forms.FileField(label=_("Файл .xlsx"), widget=forms.ClearableFileInput({"accept": ".xlsx"}))
    replace_workload = forms.BooleanField(
        label=_("Замінити навантаження повністю"), required=False,
        help_text=_("Навантаження, якого немає у файлі, буде вилучено разом із його уроками в чернетці."))


class AccessKeyForm(forms.ModelForm):
    days = forms.TypedChoiceField(
        label=_("Діє"), coerce=int, initial=90, choices=[(30, _("30 днів")), (90, _("90 днів")), (365, _("рік")), (0, _("безстроково"))])

    class Meta:
        model = AccessKey
        fields = ["name", "level"]


class SettingsForm(forms.ModelForm):
    class Meta:
        model = SchoolSettings
        fields = ["name", "days", "public_access", "odd_week_from"]
        widgets = {"odd_week_from": forms.DateInput({"type": "date"}, format="%Y-%m-%d")}


class BaseBellFormSet(forms.BaseModelFormSet):
    def clean(self):
        super().clean()
        times = sorted(
            (form.cleaned_data["start"], form.cleaned_data["end"]) for form in self.forms
            if getattr(form, "cleaned_data", None) and not form.cleaned_data.get("DELETE")
            and form.cleaned_data.get("start") and form.cleaned_data.get("end"))
        if not times:
            raise ValidationError(_("Потрібен хоча б один урок."))
        if any(start >= end for start, end in times):
            raise ValidationError(_("Урок має закінчуватися пізніше, ніж починається."))
        if any(a[1] > b[0] for a, b in zip(times, times[1:])):
            raise ValidationError(_("Уроки не можуть перетинатися в часі."))


_time = forms.TimeInput({"type": "time"}, format="%H:%M")
BellFormSet = modelformset_factory(
    Bell, fields=["start", "end"], formset=BaseBellFormSet, extra=1, can_delete=True, widgets={"start": _time, "end": _time})


class RolesMixin(forms.ModelForm):
    teacher = forms.ModelChoiceField(
        Teacher.objects.none(), label=_("Учитель"), required=False, empty_label=_("— не вчитель —"),
        help_text=_("Користувач бачитиме власний опублікований розклад цього вчителя."))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = getattr(self.instance, "teacher", None) if self.instance.pk else None
        free = Teacher.objects.filter(user=None)
        self.fields["teacher"].queryset = free | Teacher.objects.filter(pk=current.pk) if current else free
        self.initial["teacher"] = current

    def save(self, commit=True):
        user = super().save(commit)
        Teacher.objects.filter(user=user).update(user=None)
        if teacher := self.cleaned_data["teacher"]:
            Teacher.objects.filter(pk=teacher.pk).update(user=user)
        return user


FIELDS = ["username", "first_name", "last_name", "is_admin", "is_scheduler"]


class NewUserForm(RolesMixin, BaseUserCreationForm):
    class Meta:
        model = User
        fields = FIELDS


class UserForm(RolesMixin):
    class Meta:
        model = User
        fields = [*FIELDS, "is_active"]
