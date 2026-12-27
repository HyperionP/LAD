"""The worker with the real solver in its separate process."""

import threading
from unittest import mock

from django.test import TransactionTestCase
from django.urls import reverse

from timetable import draft, generation
from timetable.models import Bell, Generation, Lesson, SchoolSettings, Subject, Teacher

from .base import SchoolCase


class GenerationTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.scheduler)

    def start(self):
        self.change(action="generate", seconds=15)
        return Generation.objects.latest("pk")

    def finish(self, status):
        self.assertTrue(generation.work_once())
        job = Generation.objects.latest("pk")
        self.assertEqual(job.status, status, job.messages)
        return job

    def test_solution_fills_the_draft_and_can_be_undone(self):
        g1, g2 = self.groups(self.a)
        self.workload(self.a, self.t1, Subject.objects.create(name="Інформатика"), group=g1, per_week=0, alternate=1)
        self.workload(self.a, self.t2, Subject.objects.create(name="Технології"), group=g2, per_week=0, alternate=1)
        self.workload(self.b, self.t2, per_week=3, doubles=1)
        self.lesson(self.wa, 4, 5, self.r2, locked=True)
        self.lesson(self.wb, 0, 0)
        self.start()
        self.finish("solved")
        state = self.client.get(reverse("editor_state")).json()
        self.assertEqual((state["unplaced"], state["problems"], state["publishable"]), ([], [], True))
        self.assertEqual(
            list(Lesson.objects.filter(locked=True).values_list("workload_id", "day", "period", "room__name")),
            [(self.wa.pk, 4, 5, "102")])
        self.change(action="publish")
        self.change(action="undo")
        self.assertEqual(Lesson.objects.count(), 2)

    def test_contradiction_leaves_the_draft_alone(self):
        self.lesson(self.wa, 0, 0)
        Teacher.objects.filter(pk=self.t1.pk).update(unavailable=[f"{d}-{p}" for d in range(5) for p in range(7) if (d, p) > (0, 1)])
        self.start()
        job = self.finish("infeasible")
        self.assertIn("Олена Коваль: потрібно уроків — 3, доступно годин — 2", job.messages)
        self.assertEqual(Lesson.objects.count(), 1)

    def test_data_changed_during_the_search_discards_the_result(self):
        self.start()
        search = generation._search

        def change_then_search(job, school):
            Teacher.objects.filter(pk=self.t1.pk).update(unavailable=["0-0"])
            return search(job, school)

        with mock.patch.object(generation, "_search", change_then_search):
            job = self.finish("failed")
        self.assertEqual((job.messages, Lesson.objects.count()), ([generation.CHANGED], 0))

    def test_cancelled_job_is_not_run_or_applied(self):
        self.start()
        self.change(action="cancel")
        self.assertFalse(generation.work_once())
        self.start()

        def cancel_then_answer(job, school):
            generation.cancel()
            return draft.solver.solve(school, seconds=5)

        with mock.patch.object(generation, "_search", cancel_then_answer):
            self.finish("cancelled")
        self.assertEqual(Lesson.objects.count(), 0)

    def test_crash_is_reported_and_frees_the_draft(self):
        self.start()
        with mock.patch.object(generation, "_search", side_effect=RuntimeError("boom")), self.assertLogs(generation.log, "ERROR"):
            self.finish("failed")
        self.start()
        Generation.objects.update(status="running")
        generation.recover()
        self.assertEqual(Generation.objects.latest("pk").status, "failed")

    def test_nothing_to_schedule(self):
        self.wa.delete()
        self.wb.delete()
        self.assertIn("навантаження", self.change(409, action="generate", seconds=15)["error"])


class CancelRunningTests(TransactionTestCase):
    """A search in progress stops soon after cancellation."""

    def test_running_search_is_stopped(self):
        from django.core.management import call_command
        SchoolSettings.objects.get_or_create(pk=1)
        if not Bell.objects.exists():
            for hour in range(8, 15):
                Bell.objects.create(start=f"{hour}:00", end=f"{hour}:45")
        call_command("load_sample", stdout=open("/dev/null", "w"))
        job = Generation.objects.create(seconds=60)
        seen = []
        real = Generation.objects.filter

        def watch(*args, **kwargs):
            # The worker asks twice a second whether the job is still wanted.
            if kwargs.get("status") == "running" and "pk" in kwargs:
                seen.append(1)
                if len(seen) == 4:
                    generation.cancel()
            return real(*args, **kwargs)

        done = threading.Event()
        timer = threading.Timer(30, done.set)
        timer.start()
        with mock.patch.object(Generation.objects, "filter", watch):
            generation.work_once()
        timer.cancel()
        self.assertFalse(done.is_set(), "The search was not stopped")
        job.refresh_from_db()
        self.assertEqual(job.status, "cancelled")
