import json

from django.test import TestCase
from django.urls import reverse

from timetable.models import Group, Lesson, Room, RoomType, SchoolClass, Subject, Teacher, User, Workload


class SchoolCase(TestCase):
    """Two classes, two teachers, two rooms; mathematics for both classes."""

    def setUp(self):
        self.ordinary = RoomType.objects.create(name="звичайний")
        self.r1 = Room.objects.create(name="101", type=self.ordinary, capacity=30)
        self.r2 = Room.objects.create(name="102", type=self.ordinary, capacity=30)
        self.a, self.b = (SchoolClass.objects.create(name=n, size=20) for n in ("7-А", "7-Б"))
        self.t1, self.t2 = (Teacher.objects.create(name=n) for n in ("Олена Коваль", "Петро Бойко"))
        self.maths = Subject.objects.create(name="Математика")
        self.wa = self.workload(self.a, self.t1, per_week=2)
        self.wb = self.workload(self.b, self.t1, per_week=1)
        self.admin = User.objects.create_user("admin", password="x", is_admin=True)
        self.scheduler = User.objects.create_user("scheduler", password="x", is_scheduler=True)
        self.teacher = User.objects.create_user("teacher", password="x")
        Teacher.objects.filter(pk=self.t1.pk).update(user=self.teacher)

    def workload(self, school_class, teacher, subject=None, **fields):
        return Workload.objects.create(
            school_class=school_class, teacher=teacher, subject=subject or self.maths, **fields)

    def groups(self, school_class):
        return [Group.objects.create(school_class=school_class, split="s", name=n, size=10) for n in ("гр 1", "гр 2")]

    def lesson(self, workload, day=0, period=0, room=None, **fields):
        return Lesson.objects.create(workload=workload, day=day, period=period, room=room or self.r1, **fields)

    def change(self, status=200, **body):
        response = self.client.post(reverse("editor_change"), json.dumps(body), content_type="application/json")
        self.assertEqual(response.status_code, status, response.content.decode()[:500])
        return response.json()

    def options(self, **query):
        response = self.client.get(reverse("editor_options"), query)
        self.assertEqual(response.status_code, 200, response.content.decode()[:500])
        return response.json()["slots"]

    def fill(self):
        self.lesson(self.wa, 0, 0)
        self.lesson(self.wa, 1, 0)
        self.lesson(self.wb, 2, 0)
