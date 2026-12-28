import re

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


# Code points put І and Ґ outside the alphabet, so letters are compared by their place in it.
_ALPHABET = {ord(letter): chr(0xE000 + i) for i, letter in enumerate("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя")}


def natural(item):
    """Sort key that puts 5-А before 10-А and follows the Ukrainian alphabet."""
    text = str(item).casefold().translate(_ALPHABET)
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", text) if part]


DAY_NAMES = ("Понеділок", "Вівторок", "Середа", "Четвер", "П’ятниця", "Субота")
WEEKS = ("непарний тиждень", "парний тиждень")


class User(AbstractUser):
    """One person may hold several roles. A teacher is a user linked to a Teacher."""

    is_admin = models.BooleanField("адміністратор", default=False, help_text="Користувачі, ролі й налаштування закладу.")
    is_scheduler = models.BooleanField(
        "укладач розкладу", default=False, help_text="Довідники, навантаження, чернетка й публікація.")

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

    name = models.CharField("назва закладу", max_length=200, default="Моя школа")
    days = models.PositiveSmallIntegerField("навчальних днів", choices=[(5, "Понеділок – п’ятниця"), (6, "Понеділок – субота")], default=5)
    public_access = models.BooleanField(
        "відкритий доступ до розкладу класів", default=False,
        help_text="Учні й батьки бачать опубліковані розклади класів без входу, разом з іменами вчителів.")
    odd_week_from = models.DateField(
        "день непарного тижня", null=True, blank=True,
        help_text="Будь-яка дата непарного тижня. Потрібна, щоб показувати, який тиждень триває зараз.")

    @classmethod
    def get(cls):
        return cls.objects.get(pk=1)

    @property
    def day_names(self):
        return DAY_NAMES[: self.days]


class Bell(models.Model):
    start = models.TimeField("початок")
    end = models.TimeField("кінець")

    class Meta:
        ordering = ["start"]


class Subject(models.Model):
    COLORS = [("violet", "фіолетовий"), ("blue", "синій"), ("teal", "зелений"), ("amber", "жовтий"), ("rose", "рожевий")]
    name = models.CharField("назва", max_length=100, unique=True)
    color = models.CharField("колір", max_length=10, choices=COLORS, default="violet")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RoomType(models.Model):
    name = models.CharField("назва", max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Equipment(models.Model):
    name = models.CharField("назва", max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Room(models.Model):
    name = models.CharField("назва або номер", max_length=50, unique=True)
    type = models.ForeignKey(RoomType, models.PROTECT, verbose_name="тип")
    capacity = models.PositiveSmallIntegerField("місткість", validators=[MinValueValidator(1)], default=30)
    equipment = models.ManyToManyField(Equipment, blank=True, verbose_name="обладнання")
    unavailable = models.JSONField("недоступні години", default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Teacher(models.Model):
    name = models.CharField("ім’я та прізвище", max_length=150, unique=True)
    user = models.OneToOneField(User, models.SET_NULL, null=True, blank=True, verbose_name="обліковий запис")
    unavailable = models.JSONField("недоступні години", default=list, blank=True)
    undesired = models.JSONField("небажані години", default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SchoolClass(models.Model):
    name = models.CharField("назва", max_length=20, unique=True)
    size = models.PositiveSmallIntegerField("кількість учнів", validators=[MinValueValidator(1)], default=28)
    max_per_day = models.PositiveSmallIntegerField(
        "найбільше уроків на день", null=True, blank=True, validators=[MinValueValidator(1)],
        help_text="Порожнє поле — без обмеження.")
    unavailable = models.JSONField("недоступні години", default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Group(models.Model):
    school_class = models.ForeignKey(SchoolClass, models.CASCADE, related_name="groups")
    split = models.CharField("поділ", max_length=30)
    name = models.CharField("підгрупа", max_length=30)
    size = models.PositiveSmallIntegerField("учнів", validators=[MinValueValidator(1)], default=14)

    class Meta:
        ordering = ["split", "name"]
        constraints = [models.UniqueConstraint(fields=["school_class", "name"], name="unique_group_in_class")]

    def __str__(self):
        return f"{self.school_class.name} · {self.name}"


class Workload(models.Model):
    school_class = models.ForeignKey(SchoolClass, models.PROTECT, verbose_name="клас")
    group = models.ForeignKey(Group, models.PROTECT, null=True, blank=True, verbose_name="підгрупа")
    subject = models.ForeignKey(Subject, models.PROTECT, verbose_name="предмет")
    teacher = models.ForeignKey(Teacher, models.PROTECT, verbose_name="учитель")
    per_week = models.PositiveSmallIntegerField("щотижня уроків", default=1)
    doubles = models.PositiveSmallIntegerField("з них пар", default=0, help_text="Пара — два уроки поспіль в одному кабінеті.")
    alternate = models.PositiveSmallIntegerField(
        "через тиждень уроків", default=0, help_text="1,5 уроку на тиждень — це 1 щотижня та 1 через тиждень.")
    alternate_doubles = models.PositiveSmallIntegerField("з них пар", default=0)
    room_type = models.ForeignKey(RoomType, models.PROTECT, null=True, blank=True, verbose_name="тип кабінету")
    equipment = models.ManyToManyField(Equipment, blank=True, verbose_name="потрібне обладнання")
    rooms = models.ManyToManyField(
        Room, blank=True, related_name="required_by", verbose_name="лише ці кабінети",
        help_text="Обов’язкова умова. Порожньо — будь-який кабінет, що відповідає типу, обладнанню й місткості.")
    preferred_rooms = models.ManyToManyField(
        Room, blank=True, related_name="preferred_by", verbose_name="бажані кабінети")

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
            raise ValidationError("Вкажіть хоча б один урок.")
        if 2 * (self.doubles or 0) > (self.per_week or 0):
            raise ValidationError({"doubles": "Для кожної пари потрібно два щотижневі уроки."})
        if 2 * (self.alternate_doubles or 0) > (self.alternate or 0):
            raise ValidationError({"alternate_doubles": "Для кожної пари потрібно два уроки через тиждень."})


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
        QUEUED = "queued", "у черзі"
        RUNNING = "running", "триває"
        SOLVED = "solved", "готово"
        INFEASIBLE = "infeasible", "умови несумісні"
        TIME_LIMIT = "time_limit", "час вичерпано"
        FAILED = "failed", "помилка"
        CANCELLED = "cancelled", "скасовано"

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
        READ = 1, "лише перегляд"
        EDIT = 2, "перегляд і зміна даних та чернетки"
        PUBLISH = 3, "перегляд, зміна й публікація"

    user = models.ForeignKey(User, models.CASCADE, related_name="access_keys")
    name = models.CharField("назва", max_length=100, help_text="Де використовується ключ, наприклад «Claude на ноутбуці».")
    level = models.PositiveSmallIntegerField("дозволено", choices=Level, default=Level.READ)
    digest = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(null=True)
    last_used = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-pk"]
