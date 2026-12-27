from django.urls import reverse

from timetable.models import DraftSnapshot, Generation, Lesson, Publication, Room, SchoolClass, Teacher

from .base import SchoolCase


class DraftTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.scheduler)

    def where(self):
        return sorted(Lesson.objects.values_list("workload_id", "day", "period", "week", "room__name"))

    def place(self, workload, day, period, status=200, alternate=False, length=1, **more):
        return self.change(
            status, action="place", workload=workload.pk, alternate=alternate, length=length, day=day, period=period, **more)

    def test_place_move_and_undo(self):
        state = self.place(self.wa, 0, 0)
        self.assertEqual([(x["workload"], x["count"]) for x in state["unplaced"]], [(self.wa.pk, 1), (self.wb.pk, 1)])
        lesson = state["lessons"][0]["id"]
        self.change(action="move", lesson=lesson, day=3, period=2, room="102")
        self.assertEqual(self.where(), [(self.wa.pk, 3, 2, None, "102")])
        self.change(action="undo")
        self.assertEqual(self.where(), [(self.wa.pk, 0, 0, None, "101")])
        self.change(action="undo")
        self.assertEqual(self.where(), [])
        self.assertIn("Немає змін", self.change(409, action="undo")["error"])

    def test_clashes_are_explained_and_refused(self):
        other = self.workload(self.b, self.t2, per_week=5)
        self.lesson(self.wa, 0, 0)
        self.assertEqual(
            self.options(workload=self.wb.pk, alternate="false", length=1)["0-0"], {"reason": "Олена Коваль має урок у 7-А"})
        self.assertEqual(self.options(workload=other.pk, alternate="false", length=1)["0-0"], {"room": "102"})
        self.assertEqual(
            self.options(workload=other.pk, alternate="false", length=1, room="101")["0-0"],
            {"reason": "Кабінет 101 зайнятий у 7-А"})
        self.assertIn("має урок у 7-А", self.place(self.wb, 0, 0, status=409)["error"])
        self.assertEqual(Lesson.objects.count(), 1)
        self.assertEqual(DraftSnapshot.objects.count(), 0)

    def test_availability_and_daily_limit(self):
        Teacher.objects.filter(pk=self.t1.pk).update(unavailable=["0-0"])
        SchoolClass.objects.filter(pk=self.a.pk).update(max_per_day=1)
        self.lesson(self.wa, 1, 0)
        found = self.options(workload=self.wa.pk, alternate="false", length=1)
        self.assertIn("не працює", found["0-0"]["reason"])
        self.assertIn("забагато уроків", found["1-3"]["reason"])
        self.assertEqual(found["2-0"], {"room": "101"})

    def test_a_full_workload_cannot_get_more_lessons(self):
        self.lesson(self.wb, 0, 0)
        self.assertIn("вже розставлено", self.place(self.wb, 1, 0, status=409)["error"])

    def test_locked_lessons_stay(self):
        lesson = self.lesson(self.wa, 0, 0)
        self.change(action="lock", lesson=lesson.pk, locked=True)
        self.change(409, action="move", lesson=lesson.pk, day=1, period=1)
        self.change(409, action="remove", lesson=lesson.pk)
        self.lesson(self.wa, 1, 0)
        self.change(action="clear")
        self.assertEqual(self.where(), [(self.wa.pk, 0, 0, None, "101")])

    def test_a_pair_is_placed_moved_and_removed_as_one(self):
        w = self.workload(self.a, self.t2, per_week=3, doubles=1)
        state = self.place(w, 0, 0, length=2)
        self.assertEqual([x["period"] for x in state["lessons"]], [0, 1])
        self.assertIn("пари", self.options(lesson=state["lessons"][0]["id"])["0-6"]["reason"])
        self.change(action="move", lesson=state["lessons"][1]["id"], day=2, period=1)
        self.assertEqual([x[1:3] for x in self.where()], [(2, 1), (2, 2)])
        self.change(action="remove", lesson=Lesson.objects.first().pk)
        self.assertEqual(self.where(), [])

    def test_odd_and_even_weeks_share_a_slot(self):
        one = self.workload(self.a, self.t1, per_week=0, alternate=1)
        two = self.workload(self.a, self.t1, per_week=0, alternate=1)
        self.place(one, 0, 0, alternate=True, week=0)
        self.place(two, 0, 0, status=409, alternate=True, week=0)
        state = self.place(two, 0, 0, alternate=True, week=1)
        self.assertEqual({x["week"] for x in state["lessons"]}, {0, 1})
        lesson = next(x["id"] for x in state["lessons"] if x["week"] == 1)
        self.change(action="move", lesson=lesson, day=1, period=0, week=0)
        self.assertEqual(Lesson.objects.get(pk=lesson).week, 0)

    def test_groups_must_study_together_before_publication(self):
        g1, g2 = self.groups(self.a)
        self.fill()
        x = self.workload(self.a, self.t1, group=g1)
        y = self.workload(self.a, self.t2, group=g2)
        self.place(x, 3, 0)
        state = self.place(y, 3, 1)
        self.assertFalse(state["publishable"])
        self.assertTrue(any("інша підгрупа навчається" in p for p in state["problems"]))
        self.change(409, action="publish")
        lesson = Lesson.objects.get(workload=y)
        self.assertTrue(self.change(action="move", lesson=lesson.pk, day=3, period=0)["publishable"])

    def test_publication_is_a_separate_version(self):
        self.assertIn("розставлено", self.change(409, action="publish")["error"])
        self.fill()
        self.change(action="publish")
        self.change(action="clear")
        SchoolClass.objects.filter(pk=self.a.pk).update(name="8-А")
        response = self.client.get(reverse("home"))
        self.assertEqual({x["class"] for x in response.context["data"]["lessons"]}, {"7-А", "7-Б"})
        self.client.post(reverse("versions"), {"version": Publication.objects.get().pk})
        self.assertEqual(Lesson.objects.count(), 3)

    def test_changes_wait_for_generation(self):
        lesson = self.lesson(self.wa, 0, 0)
        self.assertTrue(self.change(action="generate", seconds=15)["generation"]["active"])
        for body in ({"action": "move", "lesson": lesson.pk, "day": 1, "period": 1}, {"action": "clear"},
                     {"action": "undo"}, {"action": "publish"}, {"action": "generate", "seconds": 15}):
            self.assertIn("Триває складання", self.change(409, **body)["error"])
        self.change(action="cancel")
        self.assertEqual(Generation.objects.get().status, "cancelled")
        self.change(action="move", lesson=lesson.pk, day=1, period=1)

    def test_malformed_requests_are_rejected(self):
        for body in ({}, {"action": "nope"}, {"action": "move", "lesson": "x", "day": 0, "period": 0},
                     {"action": "generate"}, {"action": "place", "workload": self.wa.pk}):
            self.change(400, **body)
        self.change(409, action="move", lesson=999999, day=0, period=0)
        self.place(self.wa, 9, 9, status=409)
        self.place(self.wa, 0, 0, status=409, room="немає")
        response = self.client.post(reverse("editor_change"), "[]", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_removed_room_leaves_the_lesson_and_reports_it(self):
        self.lesson(self.wa, 0, 0)
        Room.objects.filter(pk=self.r1.pk).delete()
        state = self.client.get(reverse("editor_state")).json()
        self.assertTrue(any("Не призначено кабінет" in p for p in state["problems"]))
