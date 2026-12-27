from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from lad_solver.sample import sample_school

from timetable.models import Group, Lesson, Room, RoomType, SchoolClass, SchoolSettings, Subject, Teacher, User, Workload

# Accounts for a developer's own computer only: created solely in debug mode.
DEMO_PASSWORD = "lad-demo-2026"


class Command(BaseCommand):
    help = "Заповнює порожню базу даними вигаданої школи."

    def add_arguments(self, parser):
        parser.add_argument("--demo-users", action="store_true", help="також додати облікові записи admin, scheduler і teacher")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["demo_users"] and not settings.DEBUG:
            raise CommandError("Демонстраційні облікові записи дозволено лише з LAD_DEBUG=1.")
        if any(model.objects.exists() for model in (Subject, Teacher, Room, SchoolClass)):
            raise CommandError("У базі вже є довідники. Приклад завантажується лише в порожню базу.")
        school = sample_school()
        SchoolSettings.objects.filter(pk=1).update(name="Вигадана школа")

        def slots(values):
            return sorted(f"{d}-{p}" for d, p in values)

        types = {name: RoomType.objects.create(name=name) for name in sorted({r.type for r in school.rooms})}
        rooms = {
            r.id: Room.objects.create(name=r.id, type=types[r.type], capacity=r.capacity, unavailable=slots(r.unavailable))
            for r in school.rooms}
        teachers = {
            t.id: Teacher.objects.create(name=t.id, unavailable=slots(t.unavailable), undesired=slots(t.undesired))
            for t in school.teachers}
        classes, groups = {}, {}
        for c in school.classes:
            classes[c.id] = SchoolClass.objects.create(name=c.id, size=c.size, max_per_day=c.max_per_day)
            for g in c.groups:
                groups[c.id, g.id] = Group.objects.create(school_class=classes[c.id], split=g.split, name=g.id, size=g.size)
        colors = [value for value, _ in Subject.COLORS]
        names = dict.fromkeys(r.subject for r in school.requirements)
        subjects = {n: Subject.objects.create(name=n, color=colors[i % len(colors)]) for i, n in enumerate(names)}
        workloads = {}
        for r in school.requirements:
            w = workloads[r.id] = Workload.objects.create(
                school_class=classes[r.class_id], group=groups.get((r.class_id, r.group_id)), subject=subjects[r.subject],
                teacher=teachers[r.teacher_id], per_week=r.per_week, doubles=r.doubles, alternate=r.alternate,
                alternate_doubles=r.alternate_doubles, room_type=types.get(r.room_type))
            w.preferred_rooms.set(rooms[name] for name in r.preferred_rooms)
        for x in school.locks:
            Lesson.objects.create(
                workload=workloads[x.requirement_id], day=x.day, period=x.period, week=x.week,
                room=rooms.get(x.room_id), locked=True)
        self.stdout.write(f"Додано: класів — {len(classes)}, учителів — {len(teachers)}, навантажень — {len(workloads)}.")
        if options["demo_users"]:
            User.objects.create_user("admin", password=DEMO_PASSWORD, is_admin=True)
            User.objects.create_user("scheduler", password=DEMO_PASSWORD, is_scheduler=True)
            user = User.objects.create_user("teacher", password=DEMO_PASSWORD)
            Teacher.objects.filter(pk=teachers["Олена Коваль"].pk).update(user=user)
