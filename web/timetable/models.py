import re

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop


# Code points put І and Ґ outside the alphabet, so letters are compared by their place in it.
_ALPHABET = {ord(letter): chr(0xE000 + i) for i, letter in enumerate("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя")}


def natural(item):
    """Sort key that puts 5-А before 10-А and follows the Ukrainian alphabet."""
    text = str(item).casefold().translate(_ALPHABET)
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", text) if part]


# Stored with publications in Ukrainian and translated when shown.
DAY_NAMES = (
    gettext_noop("Понеділок"), gettext_noop("Вівторок"), gettext_noop("Середа"), gettext_noop("Четвер"),
    gettext_noop("П’ятниця"), gettext_noop("Субота"))
WEEKS = (_("непарний тиждень"), _("парний тиждень"))


class User(AbstractUser):
    """One person may hold several roles. A teacher is a user linked to a Teacher."""

    is_admin = models.BooleanField(_("адміністратор"), default=False, help_text=_("Користувачі, ролі й налаштування закладу."))
    is_scheduler = models.BooleanField(
        _("укладач розкладу"), default=False, help_text=_("Довідники, навантаження, чернетка й публікація."))

    @property
    def can_administer(self):
        return self.is_admin or self.is_superuser

    @property
    def can_schedule(self):
        return self.is_scheduler or self.is_superuser


class LoginFailure(models.Model):
    key = models.CharField(max_length=300, db_index=True)
    at = models.DateTimeField(auto_now_add=True)


class SchoolSettings(models.Model):
    """The only row (pk=1). Locking it serialises changes to the draft."""

    name = models.CharField(_("назва закладу"), max_length=200, default="Моя школа")
    days = models.PositiveSmallIntegerField(_("навчальних днів"), default=5,
        choices=[(5, _("Понеділок – п’ятниця")), (6, _("Понеділок – субота"))])
    public_access = models.BooleanField(
        _("відкритий доступ до розкладу класів"), default=False,
        help_text=_("Учні й батьки бачать опубліковані розклади класів без входу, разом з іменами вчителів."))
    odd_week_from = models.DateField(
        _("день непарного тижня"), null=True, blank=True,
        help_text=_("Будь-яка дата непарного тижня. Потрібна, щоб показувати, який тиждень триває зараз."))

    @classmethod
    def get(cls):
        return cls.objects.get(pk=1)

    @property
    def day_names(self):
        return DAY_NAMES[: self.days]


class Bell(models.Model):
    start = models.TimeField(_("початок"))
    end = models.TimeField(_("кінець"))

    class Meta:
        ordering = ["start"]


class Subject(models.Model):
    COLORS = [("violet", _("фіолетовий")), ("blue", _("синій")), ("teal", _("зелений")), ("amber", _("жовтий")), ("rose", _("рожевий"))]
    name = models.CharField(_("назва"), max_length=100, unique=True)
    color = models.CharField(_("колір"), max_length=10, choices=COLORS, default="violet")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RoomType(models.Model):
    name = models.CharField(_("назва"), max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Equipment(models.Model):
    name = models.CharField(_("назва"), max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Room(models.Model):
    name = models.CharField(_("назва або номер"), max_length=50, unique=True)
    type = models.ForeignKey(RoomType, models.PROTECT, verbose_name=_("тип"))
    capacity = models.PositiveSmallIntegerField(_("місткість"), validators=[MinValueValidator(1)], default=30)
    equipment = models.ManyToManyField(Equipment, blank=True, verbose_name=_("обладнання"))
    unavailable = models.JSONField(_("недоступні години"), default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Teacher(models.Model):
    name = models.CharField(_("ім’я та прізвище"), max_length=150, unique=True)
    user = models.OneToOneField(User, models.SET_NULL, null=True, blank=True, verbose_name=_("обліковий запис"))
    unavailable = models.JSONField(_("недоступні години"), default=list, blank=True)
    undesired = models.JSONField(_("небажані години"), default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SchoolClass(models.Model):
    name = models.CharField(_("назва"), max_length=20, unique=True)
    size = models.PositiveSmallIntegerField(_("кількість учнів"), validators=[MinValueValidator(1)], default=28)
    max_per_day = models.PositiveSmallIntegerField(
        _("найбільше уроків на день"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("Порожнє поле — без обмеження."))
    unavailable = models.JSONField(_("недоступні години"), default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Group(models.Model):
    school_class = models.ForeignKey(SchoolClass, models.CASCADE, related_name="groups")
    split = models.CharField(_("поділ"), max_length=30)
    name = models.CharField(_("підгрупа"), max_length=30)
    size = models.PositiveSmallIntegerField(_("учнів"), validators=[MinValueValidator(1)], default=14)

    class Meta:
        ordering = ["split", "name"]
        constraints = [models.UniqueConstraint(fields=["school_class", "name"], name="unique_group_in_class")]

    def __str__(self):
        return f"{self.school_class.name} · {self.name}"


class Workload(models.Model):
    school_class = models.ForeignKey(SchoolClass, models.PROTECT, verbose_name=_("клас"))
    group = models.ForeignKey(Group, models.PROTECT, null=True, blank=True, verbose_name=_("підгрупа"))
    subject = models.ForeignKey(Subject, models.PROTECT, verbose_name=_("предмет"))
    teacher = models.ForeignKey(Teacher, models.PROTECT, verbose_name=_("учитель"))
    per_week = models.PositiveSmallIntegerField(_("щотижня уроків"), default=1)
    doubles = models.PositiveSmallIntegerField(_("з них пар"), default=0, help_text=_("Пара — два уроки поспіль в одному кабінеті."))
    alternate = models.PositiveSmallIntegerField(
        _("через тиждень уроків"), default=0, help_text=_("1,5 уроку на тиждень — це 1 щотижня та 1 через тиждень."))
    alternate_doubles = models.PositiveSmallIntegerField(_("з них пар"), default=0)
    room_type = models.ForeignKey(RoomType, models.PROTECT, null=True, blank=True, verbose_name=_("тип кабінету"))
    equipment = models.ManyToManyField(Equipment, blank=True, verbose_name=_("потрібне обладнання"))
    rooms = models.ManyToManyField(
        Room, blank=True, related_name="required_by", verbose_name=_("лише ці кабінети"),
        help_text=_("Обов’язкова умова. Порожньо — будь-який кабінет, що відповідає типу, обладнанню й місткості."))
    preferred_rooms = models.ManyToManyField(
        Room, blank=True, related_name="preferred_by", verbose_name=_("бажані кабінети"))

    class Meta:
        ordering = ["school_class__name", "subject__name", "group__name"]
        constraints = [
            models.CheckConstraint(condition=Q(per_week__gt=0) | Q(alternate__gt=0), name="workload_not_empty"),
            models.CheckConstraint(
                condition=Q(per_week__gte=models.F("doubles") * 2) & Q(alternate__gte=models.F("alternate_doubles") * 2),
                name="workload_doubles_fit"),
        ]

    def __str__(self):
        return f"{self.subject}, {self.audience}"

    @property
    def audience(self):
        return f"{self.school_class.name} ({self.group.name})" if self.group else self.school_class.name

    def clean(self):
        if not (self.per_week or self.alternate):
            raise ValidationError(_("Вкажіть хоча б один урок."))
        if 2 * (self.doubles or 0) > (self.per_week or 0):
            raise ValidationError({"doubles": _("Для кожної пари потрібно два щотижневі уроки.")})
        if 2 * (self.alternate_doubles or 0) > (self.alternate or 0):
            raise ValidationError({"alternate_doubles": _("Для кожної пари потрібно два уроки через тиждень.")})


class Lesson(models.Model):
    """A lesson placed in the working draft."""

    workload = models.ForeignKey(Workload, models.CASCADE, related_name="lessons")
    day = models.PositiveSmallIntegerField()
    period = models.PositiveSmallIntegerField()
    week = models.PositiveSmallIntegerField(null=True)  # None: every week, 0: odd, 1: even.
    room = models.ForeignKey(Room, models.SET_NULL, null=True)
    locked = models.BooleanField(default=False)


class DraftSnapshot(models.Model):
    """The draft before a change, for undo."""

    label = models.CharField(max_length=200)
    lessons = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)


class Generation(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", _("у черзі")
        RUNNING = "running", _("триває")
        SOLVED = "solved", _("готово")
        INFEASIBLE = "infeasible", _("умови несумісні")
        TIME_LIMIT = "time_limit", _("час вичерпано")
        FAILED = "failed", _("помилка")
        CANCELLED = "cancelled", _("скасовано")

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    status = models.CharField(max_length=12, choices=Status, default=Status.QUEUED)
    seconds = models.PositiveSmallIntegerField()
    keep = models.BooleanField(default=False)  # Repair the draft with as few changes as possible.
    changes = models.JSONField(null=True)  # What such a repair changed.
    optimal = models.BooleanField(default=False)
    messages = models.JSONField(default=list)
    created_by = models.ForeignKey(User, models.SET_NULL, null=True)
    created = models.DateTimeField(auto_now_add=True)
    started = models.DateTimeField(null=True)
    finished = models.DateTimeField(null=True)


class Publication(models.Model):
    """A published timetable, stored whole so later data changes do not alter it."""

    data = models.JSONField()
    created_by = models.ForeignKey(User, models.SET_NULL, null=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class ImportFile(models.Model):
    """An uploaded workbook waiting for confirmation; one per user."""

    user = models.OneToOneField(User, models.CASCADE)
    content = models.BinaryField()
    replace_workload = models.BooleanField(default=False)
    preview = models.CharField(max_length=64)  # Digest of the changes shown to the user.
    created = models.DateTimeField(auto_now_add=True)


class AccessKey(models.Model):
    """Lets a program act for a user. Only a hash of the key is stored."""

    class Level(models.IntegerChoices):
        READ = 1, _("лише перегляд")
        EDIT = 2, _("перегляд і зміна даних та чернетки")
        PUBLISH = 3, _("перегляд, зміна й публікація")

    user = models.ForeignKey(User, models.CASCADE, related_name="access_keys")
    name = models.CharField(_("назва"), max_length=100, help_text=_("Де використовується ключ, наприклад «Claude на ноутбуці»."))
    level = models.PositiveSmallIntegerField(_("дозволено"), choices=Level, default=Level.READ)
    digest = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(null=True)
    last_used = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-pk"]


class Absence(models.Model):
    """A teacher is away. The reason is deliberately not stored: it is often about health."""

    teacher = models.ForeignKey(Teacher, models.PROTECT, verbose_name=_("учитель"), related_name="absences")
    start = models.DateField(_("перший день"))
    end = models.DateField(_("останній день"))
    # Numbers as people count them, only for an absence within one day.
    first_lesson = models.PositiveSmallIntegerField(
        _("з уроку"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("Для відсутності на частину дня. Порожньо — з першого уроку."))
    last_lesson = models.PositiveSmallIntegerField(
        _("до уроку"), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_("Включно. Порожньо — до останнього уроку."))

    class Meta:
        ordering = ["start", "teacher__name"]

    def __str__(self):
        return self.teacher.name

    def covers(self, date, period):
        return (self.start <= date <= self.end and period + 1 >= (self.first_lesson or 1)
                and (self.last_lesson is None or period + 1 <= self.last_lesson))

    def clean(self):
        if not (self.start and self.end):
            return
        if self.end < self.start:
            raise ValidationError({"end": _("Останній день не може бути раніше за перший.")})
        if (self.first_lesson or self.last_lesson) and self.start != self.end:
            raise ValidationError(_("Номери уроків можна вказати лише для відсутності на один день."))
        if self.first_lesson and self.last_lesson and self.last_lesson < self.first_lesson:
            raise ValidationError({"last_lesson": _("Останній урок не може бути раніше за перший.")})
        others = Absence.objects.exclude(pk=self.pk).filter(start__lte=self.end, end__gte=self.start)
        if self.teacher_id and others.filter(teacher=self.teacher_id).exists():
            raise ValidationError(_("Для цього вчителя вже записано відсутність у ці дні. Змініть наявний запис."))


class Substitution(models.Model):
    """What was decided about one lesson of an absent teacher. It names the lesson itself,
    because the timetable may be published anew."""

    absence = models.ForeignKey(Absence, models.CASCADE, related_name="substitutions")
    date = models.DateField()
    period = models.PositiveSmallIntegerField()
    class_name = models.CharField(max_length=20)
    group_name = models.CharField(max_length=30, blank=True)
    subject = models.CharField(max_length=100)
    room = models.CharField(max_length=50, blank=True)
    teacher = models.ForeignKey(Teacher, models.PROTECT, null=True, related_name="substitutions")  # None: cancelled.
    created_by = models.ForeignKey(User, models.SET_NULL, null=True)
    created = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["absence", "date", "period"], name="one_decision_per_lesson")]
