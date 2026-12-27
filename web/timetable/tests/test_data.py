from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from timetable.models import Bell, Group, Lesson, Room, SchoolClass, SchoolSettings, Workload

from .base import SchoolCase


class DataTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.scheduler)

    def workload_form(self, **fields):
        return {"audience": f"c{self.a.pk}", "subject": self.maths.pk, "teacher": self.t2.pk, "per_week": 1,
                "doubles": 0, "alternate": 0, "alternate_doubles": 0, **fields}

    def test_every_list_and_form_opens(self):
        self.groups(self.a)
        for kind, pk in (("classes", self.a.pk), ("teachers", self.t1.pk), ("subjects", self.maths.pk),
                         ("rooms", self.r1.pk), ("room-types", self.ordinary.pk), ("workload", self.wa.pk)):
            for url in (reverse("data_list", args=[kind]), reverse("data_new", args=[kind]), reverse("data_edit", args=[kind, pk])):
                self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(reverse("data_list", args=["nope"])).status_code, 404)

    def test_workload_for_a_group(self):
        group = self.groups(self.a)[0]
        self.client.post(reverse("data_new", args=["workload"]), self.workload_form(audience=f"g{group.pk}", rooms=[self.r2.pk]))
        w = Workload.objects.latest("pk")
        self.assertEqual((w.school_class, w.group, list(w.rooms.all())), (self.a, group, [self.r2]))
        self.client.post(reverse("data_edit", args=["workload", w.pk]), self.workload_form())
        w.refresh_from_db()
        self.assertIsNone(w.group)

    def test_impossible_workloads_are_refused(self):
        for fields in ({"per_week": 0}, {"per_week": 3, "doubles": 2}, {"alternate": 1, "alternate_doubles": 1}, {"audience": ""}):
            response = self.client.post(reverse("data_new", args=["workload"]), self.workload_form(**fields))
            self.assertEqual(response.status_code, 422, fields)

    def groups_form(self, *rows, initial=0):
        data = {"name": self.a.name, "size": 20, "groups-TOTAL_FORMS": len(rows), "groups-INITIAL_FORMS": initial}
        for i, row in enumerate(rows):
            data |= {f"groups-{i}-{k}": v for k, v in row.items()}
        return data

    def test_class_with_groups_and_unavailable_hours(self):
        url = reverse("data_edit", args=["classes", self.a.pk])
        one, two = ({"split": "англ", "name": n, "size": 10} for n in ("англ 1", "англ 2"))
        self.assertEqual(self.client.post(url, self.groups_form(one)).status_code, 422)
        self.client.post(url, self.groups_form(one, two) | {"unavailable": ["0-0", "4-6"]})
        self.a.refresh_from_db()
        self.assertEqual((self.a.groups.count(), self.a.unavailable), (2, ["0-0", "4-6"]))
        self.assertEqual(self.client.post(url, self.groups_form() | {"unavailable": ["9-9"]}).status_code, 422)

    def test_used_group_cannot_be_deleted(self):
        g1, g2 = self.groups(self.a)
        self.workload(self.a, self.t2, group=g1)
        rows = [{"id": g.pk, "split": "s", "name": g.name, "size": 10, "DELETE": "on"} for g in (g1, g2)]
        self.client.post(reverse("data_edit", args=["classes", self.a.pk]), self.groups_form(*rows, initial=2))
        self.assertEqual(Group.objects.count(), 2)

    def test_used_data_cannot_be_deleted(self):
        self.wa.rooms.add(self.r1)
        for kind, item in (("classes", self.a), ("teachers", self.t1), ("subjects", self.maths),
                           ("rooms", self.r1), ("room-types", self.ordinary)):
            response = self.client.post(reverse("data_delete", args=[kind, item.pk]), follow=True)
            self.assertContains(response, "використовується в інших даних")
        self.assertTrue(Room.objects.filter(pk=self.r1.pk).exists())
        self.client.post(reverse("data_delete", args=["rooms", self.r2.pk]))
        self.assertFalse(Room.objects.filter(pk=self.r2.pk).exists())

    def test_classes_are_in_natural_order(self):
        SchoolClass.objects.create(name="10-А")
        rows = self.client.get(reverse("data_list", args=["classes"])).context["rows"]
        self.assertEqual([cells[0] for _, cells in rows], ["7-А", "7-Б", "10-А"])

    def test_names_are_escaped(self):
        SchoolClass.objects.create(name="<b>x</b>")
        self.assertNotContains(self.client.get(reverse("data_list", args=["classes"])), "<b>x</b>")

    def settings_form(self, bells, delete=(), **fields):
        data = {"name": "Школа", "days": 5, "bells-TOTAL_FORMS": len(bells), "bells-INITIAL_FORMS": Bell.objects.count(), **fields}
        ids = list(Bell.objects.values_list("pk", flat=True))
        for i, (start, end) in enumerate(bells):
            data |= {f"bells-{i}-start": start, f"bells-{i}-end": end, f"bells-{i}-id": ids[i] if i < len(ids) else ""}
            if i in delete:
                data[f"bells-{i}-DELETE"] = "on"
        return data

    def test_shorter_day_drops_lessons_outside_the_grid(self):
        self.client.force_login(self.admin)
        self.lesson(self.wa, 0, 0)
        self.lesson(self.wa, 0, 6)
        bells = [(f"{b.start:%H:%M}", f"{b.end:%H:%M}") for b in Bell.objects.all()]
        url = reverse("settings")
        self.assertContains(self.client.post(url, self.settings_form([bells[0], bells[0], *bells[2:]])), "перетинатися")
        response = self.client.post(url, self.settings_form(bells, delete=[6]), follow=True)
        self.assertContains(response, "вилучено з чернетки: 1")
        self.assertEqual((Bell.objects.count(), Lesson.objects.get().period), (6, 0))
        self.assertEqual(SchoolSettings.get().name, "Школа")


class SampleTests(TestCase):
    def test_sample_loads_once(self):
        call_command("load_sample", verbosity=0, stdout=open("/dev/null", "w"))
        self.assertEqual(SchoolClass.objects.count(), 12)
        self.assertRaises(CommandError, call_command, "load_sample")
