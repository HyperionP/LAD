import io

from django.urls import reverse
from openpyxl import load_workbook

from timetable import draft, excel
from timetable.models import Teacher
from timetable.summary import short_name, summary

from .base import SchoolCase


class SummaryTests(SchoolCase):
    def test_short_names(self):
        for full, short in (
            ("Олена Коваль", "Коваль О."), ("Коваль Олена", "Коваль О."), ("Олена Петрівна Коваль", "Коваль О.П."),
            ("Коваль Олена Петрівна", "Коваль О.П."), ("Шевченко Ілля Ілліч", "Шевченко І.І."), ("Нечуй-Левицький Іван", "Нечуй-Левицький І."),
            ("Іван Іван", "Іван І."), ("Мар'яна В'юн", "В’юн М."), ("Коваль О.П.", "Коваль О.П."), ("Вакансія", "Вакансія"),
            ("Вакансія фізика школа", "Вакансія фізика школа"), ("Марія Юріївна Дяків", "Дяків М.Ю."),
            ("Юрій Кузьмич Гнат", "Гнат Ю.К."), ("", ""),
        ):
            with self.subTest(full=full):
                self.assertEqual(short_name(full), short)

    def test_cells_weeks_and_unused_periods(self):
        self.lesson(self.wa, 0, 1)
        self.lesson(self.wb, 4, 2)
        self.lesson(self.workload(self.a, self.t2, per_week=0, alternate=1), 1, 0, self.r2, week=1)
        data = summary(draft.state())
        self.assertEqual((data["periods"], data["alternating"]), (3, True))
        self.assertEqual([r["name"] for r in data["rows"]], ["Бойко П.", "Коваль О."])
        self.assertEqual({i: c for i, c in enumerate(data["rows"][0]["cells"]) if c}, {3: ["—", "7-А"]})
        self.assertEqual({i: c for i, c in enumerate(data["rows"][1]["cells"]) if c}, {1: ["7-А"], 14: ["7-Б"]})

    def test_same_short_names_stay_full(self):
        Teacher.objects.filter(pk=self.t2.pk).update(name="Оксана Коваль")
        self.fill()
        self.lesson(self.workload(self.a, self.t2, per_week=1), 3, 0)
        self.assertEqual([r["name"] for r in summary(draft.state())["rows"]], ["Оксана Коваль", "Олена Коваль"])

    def test_workbook_is_one_landscape_page_wide(self):
        self.fill()
        sheet = load_workbook(io.BytesIO(excel.summary_workbook(summary(draft.state()), "Школа", "чернетка"))).active
        self.assertEqual((sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight), ("landscape", 1, 0))
        self.assertEqual([c.value for c in sheet[3]], ["Учитель", "Понеділок", "Вівторок", "Середа", "Четвер", "П’ятниця"])
        self.assertEqual([c.value for c in sheet[5]], ["Коваль О.", "7-А", "7-А", "7-Б", None, None])

    def test_page_source_and_access(self):
        url = reverse("summary")
        self.client.force_login(self.scheduler)
        self.assertContains(self.client.get(url), "Уроків ще немає")
        self.fill()
        self.change(action="publish")
        self.change(action="clear")
        self.assertContains(self.client.get(url), "Коваль О.")
        self.assertEqual(self.client.get(url, {"format": "xlsx"})["Content-Type"], excel.CONTENT_TYPE)
        self.assertNotContains(self.client.get(url, {"source": "draft"}), "Коваль О.")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url, {"source": "draft"}), "Коваль О.")
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
