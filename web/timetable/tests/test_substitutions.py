import io
from datetime import date

from django.urls import reverse
from openpyxl import load_workbook

from timetable import draft, substitutions
from timetable.models import (
    Absence, Group, Lesson, Publication, SchoolSettings, Subject, Substitution, Teacher,
)
from timetable.substitutions import Day, SubstitutionError, decide

from .base import SchoolCase

MONDAY, TUESDAY, NEXT_MONDAY, SATURDAY = date(2030, 9, 2), date(2030, 9, 3), date(2030, 9, 9), date(2030, 9, 7)


class SubstitutionCase(SchoolCase):
    def setUp(self):
        super().setUp()
        self.t3, self.t4 = (Teacher.objects.create(name=n) for n in ("Дарина Білик", "Юлія Кравець"))
        self.art = Subject.objects.create(name="Мистецтво")
        self.client.force_login(self.scheduler)

    def publish(self):
        """A publication of whatever is in the draft, complete or not."""
        lessons = [
            {**draft._label(x.workload), "teacher_id": x.workload.teacher_id, "room": x.room.name, "day": x.day,
             "period": x.period, "week": x.week}
            for x in Lesson.objects.select_related("workload__subject", "workload__teacher", "workload__group", "room")]
        return Publication.objects.create(data={**draft.grid(), "school": "", "lessons": lessons, "draft": draft.dump()})

    def absent(self, teacher=None, start=MONDAY, end=None, **fields):
        return Absence.objects.create(teacher=teacher or self.t1, start=start, end=end or start, **fields)

    def names(self, day, row=0):
        return [x.teacher.name for x in day.candidates(day.rows[row])[0]]

    def reasons(self, day, row=0):
        return {t.name: reason for t, reason in day.candidates(day.rows[row])[1]}


class RulesTests(SubstitutionCase):
    def test_only_lessons_of_that_day_and_time(self):
        for day, period in ((0, 0), (0, 2), (1, 0)):
            self.lesson(self.wa, day, period)
        self.publish()
        self.assertEqual(Day(MONDAY).rows, [])
        absence = self.absent()
        self.assertEqual([x.number for x in Day(MONDAY).rows], [1, 3])
        self.assertEqual(Day(TUESDAY).rows, [])
        self.assertEqual(Day(NEXT_MONDAY).rows, [])
        Absence.objects.filter(pk=absence.pk).update(first_lesson=2)
        self.assertEqual([x.number for x in Day(MONDAY).rows], [3])
        Absence.objects.filter(pk=absence.pk).update(first_lesson=None, last_lesson=2)
        self.assertEqual([x.number for x in Day(MONDAY).rows], [1])

    def test_draft_does_not_matter(self):
        self.lesson(self.wa)
        self.publish()
        Lesson.objects.all().delete()
        self.absent()
        self.assertEqual(len(Day(MONDAY).rows), 1)

    def test_who_cannot(self):
        self.lesson(self.wa, 0, 0)
        self.lesson(self.workload(self.b, self.t2, per_week=1), 0, 0, self.r2)
        self.publish()
        self.absent()
        self.absent(self.t3)
        Teacher.objects.filter(pk=self.t4.pk).update(unavailable=["0-0"])
        day = Day(MONDAY)
        self.assertEqual(self.names(day), [])
        self.assertEqual(self.reasons(day), {
            "Петро Бойко": "Петро Бойко має урок у 7-Б", "Дарина Білик": "Дарина Білик: відсутність у цей час",
            "Юлія Кравець": "Юлія Кравець не працює в цей час"})
        for teacher in (self.t1, self.t2, self.t3, self.t4):
            teacher.refresh_from_db()
            with self.assertRaises(SubstitutionError):
                decide(self.scheduler, MONDAY, Absence.objects.get(teacher=self.t1).pk, 0, teacher)
        self.assertFalse(Substitution.objects.exists())

    def test_ranking(self):
        """Same subject first, then those at school, then the fewest substitutions."""
        self.lesson(self.wa, 0, 0)
        self.lesson(self.wa, 1, 0)
        self.lesson(self.workload(self.b, self.t4, per_week=1), 3, 1)  # Mathematics, but not at school on Monday.
        self.lesson(self.workload(self.b, self.t2, self.art, per_week=1), 0, 1)
        self.lesson(self.workload(self.b, self.t3, self.art, per_week=1), 0, 2)
        self.publish()
        absence = self.absent(end=TUESDAY)
        self.assertEqual(self.names(Day(MONDAY)), ["Юлія Кравець", "Дарина Білик", "Петро Бойко"])
        decide(self.scheduler, TUESDAY, absence.pk, 0, self.t3)
        self.assertEqual(self.names(Day(MONDAY)), ["Юлія Кравець", "Петро Бойко", "Дарина Білик"])
        Teacher.objects.filter(pk=self.t2.pk).update(undesired=["0-0"])
        self.assertEqual(self.names(Day(MONDAY)), ["Юлія Кравець", "Дарина Білик", "Петро Бойко"])

    def test_one_teacher_cannot_cover_two_lessons_at_once(self):
        self.lesson(self.wa, 0, 0)
        self.lesson(self.workload(self.b, self.t2, per_week=1), 0, 0, self.r2)
        self.publish()
        first, second = self.absent(), self.absent(self.t2)
        decide(self.scheduler, MONDAY, first.pk, 0, self.t3)
        with self.assertRaisesMessage(SubstitutionError, "Дарина Білик уже замінює в 7-А"):
            decide(self.scheduler, MONDAY, second.pk, 0, self.t3)
        decide(self.scheduler, MONDAY, first.pk, 0, self.t3)  # Repeating the same decision is fine.
        decide(self.scheduler, MONDAY, first.pk, 0, self.t4)
        decide(self.scheduler, MONDAY, second.pk, 0, self.t3)
        self.assertEqual([x.open for x in Day(MONDAY).rows], [False, False])

    def test_groups_can_be_taught_together_if_they_fit(self):
        one, two = self.groups(self.a)
        for group, teacher, room in ((one, self.t1, self.r1), (two, self.t2, self.r2)):
            self.lesson(self.workload(self.a, teacher, group=group, per_week=1), 0, 0, room)
        self.publish()
        absence = self.absent()
        candidate = Day(MONDAY).candidates(Day(MONDAY).rows[0])[0][0]
        self.assertEqual((candidate.teacher, candidate.together), (self.t2, True))
        decide(self.scheduler, MONDAY, absence.pk, 0, self.t2)
        row = Day(MONDAY).rows[0]
        self.assertEqual((row.room, row.result, row.open), ("102", "Петро Бойко (підгрупи разом)", False))
        Group.objects.update(size=16)
        self.assertIn("не вмістяться", Day(MONDAY).rows[0].problem)

    def test_alternating_weeks(self):
        self.lesson(self.workload(self.a, self.t1, per_week=0, alternate=1), 0, 0, week=1)
        self.publish()
        self.absent(end=NEXT_MONDAY)
        self.assertTrue(Day(MONDAY).week_unknown)
        SchoolSettings.objects.update(odd_week_from=TUESDAY)
        self.assertEqual((len(Day(MONDAY).rows), len(Day(NEXT_MONDAY).rows)), (0, 1))

    def test_decision_that_stopped_working_is_reported(self):
        self.lesson(self.wa, 0, 0)
        self.publish()
        absence = self.absent()
        decide(self.scheduler, MONDAY, absence.pk, 0, self.t2)
        self.assertFalse(Day(MONDAY).rows[0].open)
        later = self.absent(self.t2)
        self.assertIn("відсутність", Day(MONDAY).rows[0].problem)
        later.delete()
        Lesson.objects.update(period=3, room=self.r2)
        self.publish()
        rows = Day(MONDAY).rows
        self.assertEqual([(x.number, x.lesson is None, x.open) for x in rows], [(1, True, True), (4, False, True)])
        with self.assertRaises(SubstitutionError):
            decide(self.scheduler, MONDAY, absence.pk, 0, self.t3)
        substitutions.withdraw(MONDAY, absence.pk, 0)
        self.assertEqual(len(Day(MONDAY).rows), 1)

    def test_room_follows_the_published_timetable(self):
        self.lesson(self.wa, 0, 0)
        self.publish()
        decide(self.scheduler, MONDAY, self.absent().pk, 0, self.t2)
        Lesson.objects.update(room=self.r2)
        self.publish()
        self.assertEqual((Day(MONDAY).rows[0].room, Day(MONDAY).rows[0].open), ("102", False))

    def test_past_day_uses_the_timetable_of_that_time(self):
        self.lesson(self.wa, 0, 0)
        old = self.publish()
        Publication.objects.filter(pk=old.pk).update(created="2026-09-01T08:00:00Z")
        Lesson.objects.update(period=4)
        new = self.publish()
        Publication.objects.filter(pk=new.pk).update(created="2026-10-01T08:00:00Z")
        self.assertEqual(Day(date(2026, 9, 7)).publication, old)
        self.assertEqual(Day(date(2026, 10, 5)).publication, new)
        self.assertEqual(Day(date(2026, 8, 3)).publication, old)


class PageTests(SubstitutionCase):
    def setUp(self):
        super().setUp()
        self.lesson(self.wa, 0, 0)
        self.lesson(self.wa, 1, 0)
        self.publish()

    def page(self, day=MONDAY, **query):
        return self.client.get(reverse("substitutions"), {"date": day.isoformat(), **query})

    def post(self, absence, **body):
        return self.client.post(reverse("substitution_choice", args=[MONDAY.isoformat(), absence.pk, 0]), body, follow=True)

    def test_from_absence_to_sheet(self):
        response = self.client.post(reverse("absence_new"), {"teacher": self.t1.pk, "start": "2030-09-02"}, follow=True)
        absence = Absence.objects.get()
        self.assertEqual(absence.end, MONDAY)
        self.assertContains(response, "не призначено")
        self.assertContains(response, "Призначити: ")
        choice = self.client.get(reverse("substitution_choice", args=["2030-09-02", absence.pk, 0]))
        self.assertContains(choice, "Дарина Білик")
        self.assertContains(self.post(absence, teacher=self.t3.pk), "Рішення прийнято щодо всіх уроків.")
        sheet = load_workbook(io.BytesIO(self.page(format="xlsx").content)).active
        self.assertEqual([x.value for x in sheet[4]], [
            1, draft.grid()["bells"][0], "7-А", "Математика", "Олена Коваль", "Дарина Білик", "101"])
        self.assertContains(self.post(absence, action="cancel"), "урок скасовано")
        self.assertContains(self.post(absence, action="withdraw"), "не призначено")
        self.assertEqual(Substitution.objects.count(), 0)

    def test_refused_teacher(self):
        self.lesson(self.workload(self.b, self.t2, per_week=1), 0, 0, self.r2)
        self.publish()
        self.assertContains(self.post(self.absent(), teacher=self.t2.pk), "Петро Бойко має урок у 7-Б")
        self.assertFalse(Substitution.objects.exists())

    def test_form_errors(self):
        self.absent()
        for fields, text in (
            ({"start": "2030-09-10", "end": "2030-09-09"}, "не може бути раніше за перший"),
            ({"start": "2030-09-10", "end": "2030-09-11", "first_lesson": 2}, "лише для відсутності на один день"),
            ({"start": "2030-09-10", "first_lesson": 3, "last_lesson": 2}, "Останній урок не може"),
            ({"start": "2030-08-30", "end": "2030-09-05"}, "вже записано відсутність"),
            ({}, "обов"),
        ):
            with self.subTest(fields=fields):
                response = self.client.post(reverse("absence_new"), {"teacher": self.t1.pk, **fields})
                self.assertContains(response, text, status_code=422)
        self.assertEqual(Absence.objects.count(), 1)

    def test_shorter_absence_drops_only_what_it_no_longer_covers(self):
        absence = self.absent(end=TUESDAY)
        for day in (MONDAY, TUESDAY):
            decide(self.scheduler, day, absence.pk, 0, self.t2)
        response = self.client.post(reverse("absence_edit", args=[absence.pk]), {
            "teacher": self.t1.pk, "start": "2030-09-03", "end": "2030-09-03"}, follow=True)
        self.assertContains(response, "Знято замін, які більше не потрібні: 1")
        self.assertEqual(Substitution.objects.get().date, TUESDAY)

    def test_changing_the_teacher_drops_decisions(self):
        absence = self.absent()
        decide(self.scheduler, MONDAY, absence.pk, 0, self.t3)
        self.client.post(reverse("absence_edit", args=[absence.pk]), {"teacher": self.t2.pk, "start": "2030-09-02"})
        self.assertFalse(Substitution.objects.exists())

    def test_deleting(self):
        absence = self.absent()
        decide(self.scheduler, MONDAY, absence.pk, 0, self.t2)
        url = reverse("absence_delete", args=[absence.pk])
        self.assertContains(self.client.get(url), "зникнуть призначені заміни: 1")
        self.client.post(url)
        self.assertFalse(Substitution.objects.exists())

    def test_teacher_in_use_is_not_deleted(self):
        decide(self.scheduler, MONDAY, self.absent().pk, 0, self.t3)
        response = self.client.post(reverse("data_delete", args=["teachers", self.t3.pk]), follow=True)
        self.assertContains(response, "використовується в інших даних")
        self.assertTrue(Teacher.objects.filter(pk=self.t3.pk).exists())

    def test_access(self):
        absence = self.absent()
        decide(self.scheduler, MONDAY, absence.pk, 0, self.t2)
        other = self.absent(self.t4)
        private = [reverse("absence_new"), reverse("absence_edit", args=[absence.pk]), reverse("absence_delete", args=[absence.pk]),
                   reverse("substitution_choice", args=["2030-09-02", absence.pk, 0])]
        self.client.force_login(self.admin)
        self.assertContains(self.page(), "Петро Бойко")
        self.assertNotContains(self.page(), "Юлія Кравець")
        for user in (self.admin, self.teacher):
            self.client.force_login(user)
            for url in private:
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.teacher)
        self.assertContains(self.page(), "Петро Бойко")
        Teacher.objects.filter(pk=self.t1.pk).update(user=None)
        Teacher.objects.filter(pk=self.t3.pk).update(user=self.teacher)
        self.assertNotContains(self.page(), "Петро Бойко")
        self.assertNotContains(self.page(), other.teacher.name)
        Teacher.objects.update(user=None)
        self.assertEqual(self.page().status_code, 403)
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_odd_dates(self):
        for text in ("x", "2030-13-01", "0001-01-01", "9999-12-31"):
            self.assertEqual(self.client.get(reverse("substitutions"), {"date": text}).status_code, 404)
        response = self.page(SATURDAY)
        self.assertContains(response, "Цього дня уроків немає.")
        self.assertContains(response, "?date=2030-09-06")
        self.assertContains(response, "?date=2030-09-09")

    def test_without_publication(self):
        Publication.objects.all().delete()
        self.absent()
        self.assertContains(self.page(), "Розклад ще не опубліковано")
