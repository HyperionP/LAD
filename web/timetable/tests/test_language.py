import ast
import gettext
import io
import json
import re
from pathlib import Path

import lad_solver as solver
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation
from openpyxl import load_workbook

from timetable import draft, excel, generation, languages, records, stats
from timetable.models import (
    Absence, DraftSnapshot, Equipment, Generation, Group, Lesson, Publication, Room, RoomType, SchoolClass, SchoolSettings, Subject,
    Teacher, User, Workload,
)
from timetable.views import KINDS

UKRAINIAN = re.compile("[А-Яа-яІіЇїЄєҐґ]+[^<>]*")
APP = Path(draft.__file__).parent


class LanguageCase(TestCase):
    """A school whose own data is in Latin letters, so any Ukrainian on a page is ours."""

    def setUp(self):
        SchoolSettings.objects.update(name="School", odd_week_from="2026-09-01")
        kind = RoomType.objects.create(name="ordinary")
        self.room = Room.objects.create(name="101", type=kind, capacity=30, unavailable=["0-0", "0-1", "2-3"])
        Room.objects.create(name="102", type=kind, capacity=30).equipment.add(Equipment.objects.create(name="Projector"))
        self.school_class = SchoolClass.objects.create(name="7-A", size=20, max_per_day=6)
        groups = [Group.objects.create(school_class=self.school_class, split="s", name=n, size=10) for n in ("g1", "g2")]
        self.ann, bob = (Teacher.objects.create(name=n) for n in ("Ann Smith", "Bob Brown"))
        self.maths = Subject.objects.create(name="Maths", color="teal")
        self.workload = Workload.objects.create(
            school_class=self.school_class, teacher=self.ann, subject=self.maths, per_week=3, doubles=1, alternate=1)
        for group, teacher in zip(groups, (self.ann, bob)):
            Workload.objects.create(
                school_class=self.school_class, group=group, teacher=teacher, subject=self.maths, per_week=1)
        self.user = User.objects.create_superuser("root", password="x")
        self.client.force_login(self.user)

    def english(self):
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})

    def assert_english(self, text, where):
        text = text.replace("Українська", "").replace("Олена Петрівна Коваль", "").replace("Коваль О.П.", "")
        self.assertIsNone(UKRAINIAN.search(text), where)


class ChoiceTests(LanguageCase):
    def test_ukrainian_is_the_default_whatever_the_browser_says(self):
        response = self.client.get(reverse("editor"), headers={"Accept-Language": "en"})
        self.assertContains(response, '<html lang="uk">')
        self.assertContains(response, "Скласти розклад")

    def test_choice_is_kept_and_can_be_reversed(self):
        response = self.client.post(reverse("set_language"), {"language": "en", "next": "/stats/?source=draft"})
        self.assertRedirects(response, "/stats/?source=draft")
        self.assertContains(self.client.get(reverse("editor")), "Build timetable")
        self.client.post(reverse("set_language"), {"language": "uk", "next": "/"})
        self.assertContains(self.client.get(reverse("editor")), "Скласти розклад")

    def test_unknown_language_and_foreign_address_are_ignored(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "xx"
        self.assertContains(self.client.get(reverse("editor")), '<html lang="uk">')
        response = self.client.post(reverse("set_language"), {"language": "en", "next": "https://example.com/"})
        self.assertRedirects(response, "/", fetch_redirect_response=False)

    def test_visitors_can_switch_before_signing_in(self):
        self.client.logout()
        self.english()
        self.assertContains(self.client.get(reverse("login")), "Sign in")


class EnglishTests(LanguageCase):
    def setUp(self):
        super().setUp()
        self.english()

    def publish(self):
        for day, period, week in ((1, 0, None), (1, 1, None), (3, 0, None), (4, 0, 0)):
            Lesson.objects.create(workload=self.workload, room=self.room, day=day, period=period, week=week)
        data = {**draft.grid(), "school": "School", "draft": draft.dump(), "lessons": [
            {**draft._label(x.workload), "teacher_id": x.workload.teacher_id, "room": "101", "day": x.day,
             "period": x.period, "week": x.week} for x in Lesson.objects.select_related("workload__subject")]}
        return Publication.objects.create(data=data, created_by=self.user)

    def test_no_page_has_ukrainian_left(self):
        pages = [reverse(x) for x in (
            "home", "editor", "editor_state", "versions", "summary", "stats", "excel", "access_keys", "settings", "users",
            "user_new", "password", "substitutions", "absence_new")]
        pages += [reverse("user_edit", args=[self.user.pk]), reverse("user_password", args=[self.user.pk]), "/nowhere/"]
        for kind in ("classes", "teachers", "subjects", "rooms", "room-types", "equipment", "workload"):
            item = KINDS[kind].model.objects.first()
            pages += [reverse("data_list", args=[kind]), reverse("data_new", args=[kind]),
                      reverse("data_edit", args=[kind, item.pk]), reverse("data_delete", args=[kind, item.pk])]
        for published in (False, True):
            if published:
                self.publish()
                pages += ["/summary/?source=draft", "/stats/?source=draft"]
                absence = Absence.objects.create(teacher=self.ann, start="2030-09-03", end="2030-09-04")
                pages += ["/substitutions/?date=2030-09-03", "/substitutions/?date=2030-09-07",
                          reverse("substitution_choice", args=["2030-09-03", absence.pk, 0]),
                          reverse("absence_edit", args=[absence.pk]), reverse("absence_delete", args=[absence.pk])]
                for section in ("teachers", "classes", "rooms", "subjects"):
                    with translation.override("en"):
                        name = next(iter(stats.Statistics.of_draft().by[section]))
                    pages += [reverse("stats_section", args=[section]), reverse("stats_detail", args=[section, stats.key(name)])]
            for page in pages:
                with self.subTest(page=page, published=published):
                    response = self.client.get(page)
                    self.assertIn(response.status_code, (200, 404))
                    is_json = "json" in response["Content-Type"]
                    text = json.dumps(response.json(), ensure_ascii=False) if is_json else response.content.decode()
                    self.assert_english(text, page)

    def test_downloads(self):
        self.publish()
        Absence.objects.create(teacher=self.ann, start="2030-09-03", end="2030-09-03")
        for page in ("/substitutions/?date=2030-09-03&format=xlsx", "/?format=xlsx", "/summary/?format=xlsx", "/stats/?format=xlsx", reverse("excel_data"),
                     reverse("excel_template"), reverse("excel_timetable")):
            with self.subTest(page=page):
                book = load_workbook(io.BytesIO(self.client.get(page).content))
                for sheet in book:
                    self.assert_english(sheet.title, page)
                    for row in sheet.iter_rows(values_only=True):
                        self.assert_english(" ".join(str(x) for x in row if x is not None), page)
        response = self.client.get("/stats/?format=pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn("statistics-all-", response["Content-Disposition"])

    def test_stored_texts_follow_the_reader(self):
        """A repair, its messages and undo steps may be read by someone else."""
        Teacher.objects.update(unavailable=[f"{d}-{p}" for d in range(5) for p in range(draft.Bell.objects.count())])
        generation.enqueue(self.user, 15)
        generation.work_once()
        draft.clear()
        for language, message, undo in (
            ("en", "Ann Smith: lessons needed", "Clearing the draft"), ("uk", "Ann Smith: потрібно уроків", "Очищення чернетки"),
        ):
            with translation.override(language):
                state = draft.state()
                self.assertTrue(any(x.startswith(message) for x in state["generation"]["messages"]), state["generation"])
                self.assertEqual(state["undo"], undo)

    def test_undo_label_keeps_what_it_was_about(self):
        lesson = Lesson.objects.create(workload=self.workload, room=self.room, day=1, period=0)
        draft.set_locked(lesson.pk, True)
        self.assertEqual(DraftSnapshot.objects.get().label, "Закріплення: Maths, 7-A")
        self.assertEqual(self.client.get(reverse("editor_state")).json()["undo"], "Locking: Maths, 7-A")

    def test_messages_stored_before_translation_are_still_shown(self):
        Generation.objects.create(seconds=15, status="failed", messages=["Розрахунок перервано. Запустіть його ще раз.", "Інше"])
        self.assertEqual(self.client.get(reverse("editor_state")).json()["generation"]["messages"],
                         ["The calculation was interrupted. Start it again.", "Інше"])

    def test_publication_keeps_ukrainian_days(self):
        Workload.objects.exclude(pk=self.workload.pk).delete()
        Workload.objects.update(per_week=1, doubles=0, alternate=0)
        Group.objects.all().delete()
        Lesson.objects.create(workload=self.workload, room=self.room, day=1, period=0)
        response = self.client.post(reverse("editor_change"), {"action": "publish"}, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Publication.objects.get().data["days"][0], "Понеділок")
        self.assertContains(self.client.get("/"), "Monday")


class ExcelLanguageTests(LanguageCase):
    def test_files_of_either_language_are_read_in_either(self):
        for written in ("uk", "en"):
            with translation.override(written):
                content = excel.data_workbook()
            for read in ("uk", "en"):
                with self.subTest(written=written, read=read), translation.override(read):
                    report = excel.import_data(content, True)
                    self.assertEqual((report.errors, report.changes), ([], 0))
                    self.assertGreater(report.unchanged, 5)

    def test_columns_stay_distinct_in_each_language(self):
        for language in ("uk", "en"):
            with translation.override(language):
                for kind, spec in records.KINDS.items():
                    labels = [str(f.label).casefold() for f in spec.fields]
                    self.assertEqual(len(labels), len(set(labels)), (language, kind))

    def test_hours(self):
        wanted = ["0-0", "0-1", "2-4"]
        for text in ("Пн 1-2; Ср 5", "Mon 1-2; Wed 5", "monday 1-2; середа 5"):
            self.assertEqual(records.parse_hours(text), wanted)
        with translation.override("en"):
            self.assertEqual(records.format_hours(wanted), "Mon 1-2; Wed 5")


class CatalogueTests(TestCase):
    def test_every_text_has_a_compiled_translation(self):
        with open(settings.BASE_DIR / "locale/en/LC_MESSAGES/django.mo", "rb") as file:
            known = {key for key, text in gettext.GNUTranslations(file)._catalog.items() if text}
        used = set()
        for path in APP.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "gettext_noop")
                        and isinstance(node.args[0], ast.Constant)):
                    used.add(node.args[0].value)
        for path in APP.glob("templates/**/*.html"):
            text = path.read_text()
            used |= set(re.findall(r'(?:\{% translate |_\()"([^"]+)"', text))
            for block in re.findall(r"\{% blocktranslate[^%]*%\}(.*?)\{% endblocktranslate %\}", text, re.S):
                used.add(re.sub(r"\{\{ (\w+) \}\}", r"%(\1)s", block))
        self.assertGreater(len(used), 300)
        self.assertEqual(used - known, set(), "Run makemessages, translate, then compilemessages")

    def test_solver_messages_have_both_languages(self):
        school = solver.School(
            days=("Понеділок",), periods=2, classes=(solver.SchoolClass("7-A", 20, max_per_day=1),),
            teachers=(solver.Teacher("Ann", frozenset({(0, 0)})),), rooms=(solver.Room("1", "x", 10),),
            requirements=(solver.Requirement("r", "Maths", "7-A", "Ann", 1, alternate=2, alternate_doubles=1),))
        lessons = [solver.Lesson("r", 0, p, "1", w) for p in (0, 1) for w in (None, 0)] + [solver.Lesson("r", 0, 0)]
        problems = solver.check(school, lessons) + solver.precheck(school)
        self.assertGreater(len({p.code for p in problems}), 6)
        for p in problems:
            self.assertRegex(p.message, UKRAINIAN)
            self.assertNotRegex(p.message.en, UKRAINIAN)
            self.assertEqual(languages.local(p.message), str(p.message))
