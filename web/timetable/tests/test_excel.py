import io
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from timetable import excel, records
from timetable.models import Generation, Lesson, Room, SchoolClass, SchoolSettings, Teacher, User, Workload

from .base import SchoolCase


def book(**sheets):
    result = Workbook()
    result.remove(result.active)
    for name, rows in sheets.items():
        sheet = result.create_sheet(name)
        for row in rows:
            sheet.append(row)
    stream = io.BytesIO()
    result.save(stream)
    return stream.getvalue()


WORK = ["ID", "Клас", "Підгрупа", "Предмет", "Учитель", "Щотижня уроків", "Через тиждень уроків"]


class HoursTests(SchoolCase):
    def test_text_and_back(self):
        for text, values in (
            ("Пн 1-3, 5; Ср", ["0-0", "0-1", "0-2", "0-4", *(f"2-{p}" for p in range(7))]), ("", []), ("Пт 7", ["4-6"])):
            self.assertEqual((records.parse_hours(text), records.format_hours(values)), (values, text))
        self.assertEqual(records.parse_hours("понеділок 1 – 2\nП'ятниця 3"), ["0-0", "0-1", "4-2"])
        for bad in ("Пн 8", "Пн 0", "Пн 3-1", "Сб", "xx 1", "Пн 1-", "5"):
            self.assertRaises(records.RecordError, records.parse_hours, bad)


class ImportTests(SchoolCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.scheduler)

    def upload(self, content, **data):
        return self.client.post(reverse("excel"), {"file": SimpleUploadedFile("x.xlsx", content), **data})

    def apply(self, response):
        return self.client.post(reverse("excel"), {"apply": response.context["waiting"].pk}, follow=True)

    def errors(self, content):
        return "\n".join(self.upload(content).context["report"].errors)

    def test_preview_changes_nothing_until_confirmed(self):
        content = book(
            Класи=[["Назва", "Учнів"], ["7-А", 25], ["10-А", 30]], Предмети=[["Назва", "Колір"], ["Фізика", "Синій"]],
            Навантаження=[WORK, [None, "10-А", None, "Фізика", "Петро Бойко", "1,5", None]])
        response = self.upload(content)
        report = response.context["report"]
        self.assertEqual((report.errors, len(report.created)), ([], 3))
        self.assertEqual(report.updated, [("Класи", "7-А", (("Учнів", "20", "25"),))])
        self.assertContains(response, "20 → 25")
        self.assertEqual((SchoolClass.objects.count(), Workload.objects.count()), (2, 2))
        self.assertContains(self.apply(response), "Імпорт завершено")
        w = Workload.objects.get(school_class__name="10-А")
        self.assertEqual((w.per_week, w.alternate, w.subject.color), (1, 1, "blue"))
        # Fields without a column keep their values, and the same file changes nothing more.
        self.assertContains(self.upload(content), "Змін немає")

    def test_file_is_applied_once_and_only_by_its_owner(self):
        response = self.upload(book(Предмети=[["Назва"], ["Фізика"]]))
        other = User.objects.create_user("other", is_scheduler=True)
        self.client.force_login(other)
        self.assertContains(self.apply(response), "уже опрацьовано")
        self.client.force_login(self.scheduler)
        self.assertContains(self.apply(response), "Імпорт завершено")
        self.assertContains(self.apply(response), "уже опрацьовано")

    def test_changes_that_differ_from_the_preview_are_shown_again(self):
        response = self.upload(book(Класи=[["Назва", "Учнів"], ["7-А", 25]]))
        SchoolClass.objects.filter(pk=self.a.pk).update(size=22)
        again = self.apply(response)
        self.assertContains(again, "22 → 25")
        self.a.refresh_from_db()
        self.assertEqual(self.a.size, 22)
        self.apply(again)
        self.a.refresh_from_db()
        self.assertEqual(self.a.size, 25)

    def test_all_errors_are_listed_with_rows_and_nothing_is_saved(self):
        text = self.errors(book(
            Вчителі=[["нічого"]], Кабінети=[["Назва", "Тип", "Недоступні години"], ["200", "звичайний", "Пн 9"], ["201", None, None]],
            Підгрупи=[["Клас", "Підгрупа", "Поділ"], ["7-А", "гр 1", "s"]],
            Навантаження=[WORK, [None, "7-А", None, "Хімія", "Петро Бойко", 1, 0], [None, "7-А", "гр 9", "Математика", "Петро Бойко", 1, 0],
                          [None, "7-А", None, "Математика", "Петро Бойко", 0, 0], [None, "7-А", None, "Математика", "Петро Бойко", "два", 0]]))
        for part in ("Кабінети, рядок 2: у годинах", "Кабінети, рядок 3: не заповнено «Тип»", "Навантаження, рядок 2: Предмет: «Хімія» немає",
                     "рядок 3: у класі 7-А немає підгрупи «гр 9»", "рядок 4: Вкажіть хоча б один урок", "рядок 5: «Щотижня уроків»: очікується число"):
            self.assertIn(part, text)
        self.assertEqual((Room.objects.count(), Workload.objects.count()), (2, 2))

    def test_structure_problems(self):
        self.assertIn("щонайменше з двох", self.errors(book(Підгрупи=[["Клас", "Підгрупа", "Поділ"], ["7-А", "гр 1", "s"]])))
        self.assertIn("невідомі стовпці: Вік", self.errors(book(Учителі=[["Назва", "Вік"], ["Х", 1]])))
        self.assertIn("бракує стовпців: Назва", self.errors(book(Учителі=[["Недоступні години"], ["Пн"]])))
        self.assertIn("повторюється", self.errors(book(Учителі=[["Назва"], ["Х"], ["Х"]])))
        import datetime
        self.assertIn("Excel перетворив", self.errors(book(Класи=[["Назва"], [datetime.date(2026, 5, 1)]])))
        self.assertIn("задовге", self.errors(book(Предмети=[["Назва"], ["я" * 1001]])))
        for content in (b"not a workbook", book(Інше=[["x"]])):
            self.assertRedirects(self.upload(content), reverse("excel"))
        with mock.patch.object(excel, "MAX_UNPACKED", 100):
            self.assertRaises(excel.FileError, excel.import_data, book(Класи=[["Назва"]]), False)
        with mock.patch.object(excel, "MAX_ROWS", 2):
            self.assertIn("забагато рядків", self.errors(book(Предмети=[["Назва"], ["а"], ["б"], ["в"]])))

    def test_ids_recognise_a_rename_and_a_changed_teacher(self):
        self.lesson(self.wa)
        report = excel.import_data(book(
            Класи=[["ID", "Назва"], [self.a.pk, "8-А"]],
            Навантаження=[WORK, [self.wa.pk, "8-А", None, "Математика", "Петро Бойко", 2, 0]]), False)
        self.assertEqual((report.errors, report.created), ([], []))
        self.assertEqual([x[1] for x in report.updated], ["7-А", "8-А, Математика, Олена Коваль"])

    def test_foreign_ids_do_not_mix_up_rows(self):
        # Ids from another database happen to belong to other items here.
        report = excel.import_data(book(Класи=[["ID", "Назва"], [self.b.pk, "7-А"], [self.a.pk, "7-Б"]]), False)
        self.assertEqual((report.errors, report.changes, report.unchanged), ([], 0, 2))

    def test_replacing_workload_names_what_is_lost(self):
        self.fill()
        content = book(Навантаження=[WORK, [None, "7-А", None, "Математика", "Олена Коваль", 2, 0]])
        self.assertEqual(self.upload(content).context["report"].changes, 0)
        response = self.upload(content, replace_workload="on")
        self.assertContains(response, "зникне уроків: 1")
        self.assertEqual(Workload.objects.count(), 2)
        self.apply(response)
        self.assertEqual(list(Workload.objects.all()), [self.wa])

    def test_import_waits_for_generation(self):
        Generation.objects.create(seconds=15)
        response = self.client.post(
            reverse("excel"), {"file": SimpleUploadedFile("x.xlsx", book(Предмети=[["Назва"], ["Х"]]))}, follow=True)
        self.assertContains(response, "Триває складання")

    def test_text_is_never_a_formula(self):
        Teacher.objects.create(name='=HYPERLINK("http://x","y")')
        sheet = load_workbook(io.BytesIO(excel.data_workbook()))["Учителі"]
        cell = next(c for c in sheet["B"] if str(c.value).startswith("="))
        self.assertEqual(cell.data_type, "s")
        self.assertEqual(excel.import_data(excel.data_workbook(), True).changes, 0)

    def test_only_schedulers_use_excel(self):
        for user in (self.teacher, self.admin):
            self.client.force_login(user)
            for name in ("excel", "excel_data", "excel_template", "excel_timetable", "access_keys"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_published_workbook_obeys_the_same_limits_as_the_page(self):
        self.fill()
        self.change(action="publish")
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("home"), {"format": "xlsx"})
        self.assertEqual(response["Content-Type"], excel.CONTENT_TYPE)
        self.assertEqual(load_workbook(io.BytesIO(response.content)).sheetnames, ["Учителі", "Уроки"])
        SchoolSettings.objects.update(public_access=True)
        self.client.logout()
        sheets = load_workbook(io.BytesIO(self.client.get(reverse("home"), {"format": "xlsx"}).content))
        self.assertEqual(sheets.sheetnames, ["Класи", "Уроки"])
        self.assertEqual([c.value for c in sheets["Класи"][2]], ["Понеділок", 1, "08:30–09:15", "Математика\nОлена Коваль, 101", None])

    def test_template_and_draft_download(self):
        self.lesson(self.wa)
        for name in ("excel_template", "excel_data", "excel_timetable"):
            load_workbook(io.BytesIO(self.client.get(reverse(name)).content))
        self.assertEqual(excel.import_data(excel.data_workbook(empty=True), False).changes, 0)


class RoundTripTests(TestCase):
    def test_full_school_moves_to_an_empty_database(self):
        call_command("load_sample", stdout=io.StringIO())
        before = {kind: [{k: v for k, v in r.items() if k != "id"} for r in records.read(kind)] for kind in records.KINDS}
        content = excel.data_workbook()
        self.assertEqual(excel.import_data(content, True).changes, 0)
        Lesson.objects.all().delete()
        Workload.objects.all().delete()
        for kind in ("groups", "classes", "teachers", "rooms", "subjects"):
            records.KINDS[kind].model.objects.all().delete()
        preview = excel.import_data(content, True)
        self.assertEqual(preview.errors, [])
        excel.import_data(content, True, confirmed=preview.digest)
        after = {kind: [{k: v for k, v in r.items() if k != "id"} for r in records.read(kind)] for kind in records.KINDS}
        self.assertEqual(after, before)
