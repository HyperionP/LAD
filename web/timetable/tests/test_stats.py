import io
from unittest import mock

from django.urls import reverse
from openpyxl import load_workbook

from timetable import excel, pdf, stats
from timetable.models import Subject, Teacher, User, natural

from .base import SchoolCase


class StatisticsCase(SchoolCase):
    def rows(self, data, section):
        table = data.table(section)
        labels = [c.label for c in table.columns]
        return {row[0]: dict(zip(labels, row)) for row in table.rows}

    def alternate(self):
        """Every other week the second teacher takes class 7-А."""
        w = self.workload(self.a, self.t2, per_week=0, alternate=1)
        return self.lesson(w, 0, 3, self.r2, week=0)


class NumbersTests(StatisticsCase):
    def test_teachers(self):
        self.lesson(self.wa, 0, 0)
        self.lesson(self.wa, 0, 3)
        self.lesson(self.wb, 2, 0, self.r2)
        self.alternate()
        rows = self.rows(stats.Statistics.of_draft(), "teachers")
        self.assertEqual(rows["Олена Коваль"], {
            "Учитель": "Олена Коваль", "Уроків на тиждень": 3, "За планом": 3, "Класів": 2, "Предметів": 1,
            "Кабінетів": 2, "Робочих днів": 2, "Найбільше за день": 2, "Вікон на тиждень": 2})
        self.assertEqual(rows["Петро Бойко"]["Уроків на тиждень"], 0.5)

    def test_gap_of_one_week_counts_as_half(self):
        self.workload(self.a, self.t2, subject=Subject.objects.create(name="Фізика"), per_week=1)
        w = self.t2.workload_set.get()
        self.lesson(w, 0, 0)
        w2 = self.workload(self.b, self.t2, per_week=0, alternate=1)
        self.lesson(w2, 0, 2, week=1)
        self.assertEqual(self.rows(stats.Statistics.of_draft(), "teachers")["Петро Бойко"]["Вікон на тиждень"], 0.5)

    def test_parallel_groups_are_one_lesson_for_pupils_and_two_for_teachers(self):
        g1, g2 = self.groups(self.a)
        it = Subject.objects.create(name="Інформатика")
        self.lesson(self.workload(self.a, self.t1, it, group=g1, per_week=1), 0, 0, self.r1)
        self.lesson(self.workload(self.a, self.t2, it, group=g2, per_week=1), 0, 0, self.r2)
        data = stats.Statistics.of_draft()
        row = self.rows(data, "classes")["7-А"]
        self.assertEqual((row["Уроків для учнів"], row["Годин учителів"], row["За планом"]), (1, 2, 4))
        self.assertEqual(self.rows(data, "subjects")["Інформатика"]["Уроків на тиждень"], 2)

    def test_room_use_counts_only_available_hours_and_lists_unused_rooms(self):
        self.r1.unavailable = [f"{d}-{p}" for d in range(4) for p in range(7)]
        self.r1.save()
        self.lesson(self.wa, 4, 0)
        rows = self.rows(stats.Statistics.of_draft(), "rooms")
        self.assertEqual((rows["101"]["Завантаження"], rows["101"]["Вільних уроків"]), (14.3, 6))
        self.assertEqual((rows["102"]["Завантаження"], rows["102"]["Вільних уроків"]), (0, 35))
        self.r2.unavailable = [f"{d}-{p}" for d in range(5) for p in range(7)]
        self.r2.save()
        self.assertEqual(self.rows(stats.Statistics.of_draft(), "rooms")["102"]["Завантаження"], 0)

    def test_empty_draft_and_totals(self):
        for report in stats.Statistics.of_draft().everything():
            self.assertTrue(report.tables)
        self.fill()
        data = stats.Statistics.of_draft()
        for section in ("teachers", "rooms", "subjects"):
            self.assertEqual(sum(r["Уроків на тиждень"] for r in self.rows(data, section).values()), 3)
        report = data.detail("teachers", "Олена Коваль")
        self.assertEqual([row[:2] for row in report.tables[0].rows], [["7-А", 2], ["7-Б", 1]])
        self.assertEqual(sum(row[3] for row in report.tables[-1].rows), 3)

    def test_names_follow_the_ukrainian_alphabet(self):
        names = ["Їжак", "Ґава", "10-А", "Яна", "Ірина", "Дарина", "5-А", "Галина", "Йосип", "Іван"]
        self.assertEqual(sorted(names, key=natural), [
            "5-А", "10-А", "Галина", "Ґава", "Дарина", "Іван", "Ірина", "Їжак", "Йосип", "Яна"])

    def test_sorting(self):
        self.fill()
        data = stats.Statistics.of_draft()
        self.assertEqual([r[0] for r in data.table("classes").rows], ["7-А", "7-Б"])
        self.assertEqual([r[0] for r in data.table("classes", 2).rows], ["7-Б", "7-А"])
        self.assertEqual([r[0] for r in data.table("classes", 99).rows], ["7-А", "7-Б"])


class PageTests(StatisticsCase):
    def setUp(self):
        super().setUp()
        self.fill()
        self.client.force_login(self.scheduler)

    def publish(self):
        self.change(action="publish")

    def test_every_page_and_format_opens(self):
        self.publish()
        urls = [reverse("stats"), *(reverse("stats_section", args=[s]) for s in stats.SECTIONS)]
        for section, name in (("teachers", "Олена Коваль"), ("teachers", "Петро Бойко"), ("classes", "7-А"), ("rooms", "101"),
                              ("subjects", "Математика")):
            urls.append(reverse("stats_detail", args=[section, stats.key(name)]))
        for url in urls:
            for source in ("", "draft"):
                with self.subTest(url=url, source=source):
                    response = self.client.get(url, {"source": source})
                    self.assertEqual(response.status_code, 200)
                    book = self.client.get(url, {"source": source, "format": "xlsx"})
                    self.assertEqual(book["Content-Type"], excel.CONTENT_TYPE)
                    self.assertEqual(self.client.get(url, {"source": source, "format": "pdf"}).content[:5], b"%PDF-")
        for path in ("nope/", "teachers/nope/"):
            self.assertEqual(self.client.get(reverse("stats") + path).status_code, 404)

    def test_links_keep_the_draft_and_names_stay_out_of_addresses(self):
        self.publish()
        link = reverse("stats_detail", args=["teachers", stats.key("Олена Коваль")])
        page = self.client.get(reverse("stats_section", args=["teachers"]), {"source": "draft"})
        self.assertContains(page, f'<a href="{link}?source=draft">Олена Коваль</a>', html=True)
        self.assertContains(page, "?source=draft&amp;sort=2")
        self.assertContains(self.client.get(reverse("stats")), f'<a href="{link}">Олена Коваль</a>', html=True)

    def test_published_numbers_do_not_follow_the_draft(self):
        self.publish()
        self.change(action="clear")
        url = reverse("stats_section", args=["teachers"])
        self.assertEqual(self.client.get(url).context["report"].tables[0].rows[0][1], 3)
        self.assertEqual(self.client.get(url, {"source": "draft"}).context["report"].tables[0].rows[0][1], 0)

    def test_sort_applies_to_the_page_and_the_workbook(self):
        url = reverse("stats_section", args=["classes"])
        self.assertContains(self.client.get(url, {"sort": "2"}), 'aria-sort="ascending"')
        sheet = load_workbook(io.BytesIO(self.client.get(url, {"sort": "2", "format": "xlsx"}).content)).active
        names = [c.value for c in sheet["A"]]
        self.assertLess(names.index("7-Б"), names.index("7-А"))
        for bad in ("x", "--1", "²", "0", "-", "9999999"):
            self.assertEqual(self.client.get(url, {"sort": bad}).status_code, 200)

    def test_teacher_sees_only_own_numbers(self):
        self.lesson(self.workload(self.a, self.t2, per_week=1), 3, 3)
        self.publish()
        Teacher.objects.filter(pk=self.t1.pk).update(name="Олена Нова")
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("stats"), {"source": "draft"})
        self.assertContains(response, "Моя статистика")
        self.assertNotContains(response, "Петро Бойко")
        self.assertNotContains(response, "Чернетка")
        self.assertEqual(dict(response.context["facts"])["Уроків на тиждень"], "3")
        self.assertRedirects(self.client.get(reverse("stats_section", args=["teachers"])), reverse("stats"))
        other = reverse("stats_detail", args=["teachers", stats.key("Петро Бойко")])
        self.assertRedirects(self.client.get(other, {"format": "pdf"}), reverse("stats"))
        book = load_workbook(io.BytesIO(self.client.get(reverse("stats"), {"format": "xlsx"}).content))
        self.assertEqual(book.sheetnames, ["Олена Коваль"])
        self.assertNotIn("Петро Бойко", str([c.value for row in book.active for c in row]))

    def test_access(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("stats"), {"source": "draft"}), "коли розклад буде опубліковано")
        self.client.force_login(User.objects.create_user("nobody"))
        self.assertEqual(self.client.get(reverse("stats")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("stats")).status_code, 302)


class FileTests(StatisticsCase):
    def test_workbook_holds_numbers_and_safe_text(self):
        Teacher.objects.create(name="=1+1")
        self.r1.name = "1/2 [A]:*?"
        self.r1.save()
        self.fill()
        data = stats.Statistics.of_draft()
        book = load_workbook(io.BytesIO(excel.statistics_workbook(data.everything(), "Школа", "чернетка")))
        self.assertEqual(book.sheetnames, ["Огляд", "Учителі", "Класи", "Кабінети", "Предмети"])
        cells = {c.value: c for row in book["Учителі"] for c in row}
        self.assertEqual(cells["=1+1"].data_type, "s")
        row = next(r for r in book["Кабінети"].iter_rows() if r[0].value == self.r1.name)
        self.assertEqual((row[2].value, round(row[3].value, 3), row[3].number_format), (3, 0.086, "0.0%"))
        load_workbook(io.BytesIO(excel.statistics_workbook([data.detail("rooms", self.r1.name)], "Школа", "x")))

    def test_long_names_fit_the_pdf(self):
        Teacher.objects.create(name="Дуже-довге " * 13)
        data = stats.Statistics.of_draft()
        with mock.patch("fpdf.fpdf.LOGGER.warning") as warning:
            self.assertEqual(pdf.render(data.everything(), "Ш" * 200, "чернетка")[:5], b"%PDF-")
        warning.assert_not_called()
