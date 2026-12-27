from django.test import Client
from django.urls import reverse

from timetable.forms import LoginForm
from timetable.models import SchoolSettings, Teacher, User

from .base import SchoolCase


class AccessTests(SchoolCase):
    def pages(self):
        scheduler = [reverse(n) for n in ("editor", "editor_state", "versions")]
        scheduler += [reverse("data_list", args=[k]) for k in ("workload", "classes", "rooms")]
        scheduler += [reverse("data_new", args=["teachers"]), reverse("data_delete", args=["classes", self.a.pk])]
        admin = [reverse(n) for n in ("settings", "users", "user_new")]
        admin += [reverse("user_edit", args=[self.teacher.pk]), reverse("user_password", args=[self.teacher.pk])]
        return scheduler, admin

    def assert_status(self, urls, *expected):
        for url in urls:
            with self.subTest(url=url):
                self.assertIn(self.client.get(url).status_code, expected)

    def test_each_role_opens_only_its_pages(self):
        scheduler, admin = self.pages()
        self.assert_status(scheduler + admin, 302, 403)
        self.client.force_login(self.teacher)
        self.assert_status(scheduler + admin, 403)
        self.client.force_login(self.scheduler)
        self.assert_status(scheduler, 200)
        self.assert_status(admin, 403)
        self.client.force_login(self.admin)
        self.assert_status(admin, 200)
        self.assert_status(scheduler, 403)

    def test_draft_changes_need_the_role_and_a_csrf_token(self):
        for user in (None, self.teacher, self.admin):
            if user:
                self.client.force_login(user)
            self.change(403, action="clear")
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.scheduler)
        response = strict.post(reverse("editor_change"), '{"action": "clear"}', content_type="application/json")
        self.assertEqual(response.status_code, 403)

    def publish(self):
        self.fill()
        self.client.force_login(self.scheduler)
        self.change(action="publish")
        self.client.logout()

    def names(self, **query):
        response = self.client.get(reverse("home"), query)
        self.assertEqual(response.status_code, 200)
        data = response.context["data"]
        return set(data["views"]), {x["class"] for x in data["lessons"]}

    def test_published_timetable_is_limited_to_the_visitor(self):
        Teacher.objects.filter(pk=self.t2.pk).update(user=User.objects.create_user("other"))
        self.publish()
        self.assertRedirects(self.client.get(reverse("home")), reverse("login"))
        self.client.force_login(self.scheduler)
        self.assertEqual(self.names(), ({"class", "teacher", "room"}, {"7-А", "7-Б"}))
        self.client.force_login(self.teacher)
        self.assertEqual(self.names(), ({"teacher"}, {"7-А", "7-Б"}))
        self.assertEqual(self.client.get(reverse("home"), {"view": "classes"}).status_code, 302)
        self.client.force_login(User.objects.get(username="other"))
        self.assertEqual(self.names(), (set(["teacher"]), set()))
        self.client.force_login(User.objects.create_user("nobody"))
        self.assertEqual(self.client.get(reverse("home")).status_code, 403)

    def test_public_access_shows_classes_only_and_hides_internal_ids(self):
        self.publish()
        SchoolSettings.objects.update(public_access=True)
        self.assertEqual(self.names(), ({"class"}, {"7-А", "7-Б"}))
        page = self.client.get(reverse("home")).content.decode()
        self.assertNotIn("teacher_id", page)
        self.assertNotIn("workload", page)

    def test_only_a_scheduler_sees_old_versions(self):
        self.publish()
        SchoolSettings.objects.update(public_access=True)
        self.client.force_login(self.scheduler)
        self.change(action="publish")
        first = self.client.get(reverse("versions")).context["publications"][1].pk
        self.assertEqual(self.client.get(reverse("home"), {"version": first}).context["publication"].pk, first)
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse("home"), {"version": first}).context["publication"].pk, first)

    def test_login_pauses_after_repeated_failures(self):
        login = reverse("login")
        for _ in range(LoginForm.ATTEMPTS):
            self.client.post(login, {"username": "teacher", "password": "wrong"})
        response = self.client.post(login, {"username": "teacher", "password": "x"})
        self.assertContains(response, "Забагато невдалих спроб")
        self.assertEqual(self.client.post(login, {"username": "admin", "password": "x"}).status_code, 302)

    def test_admin_cannot_lock_themself_out_or_touch_the_superuser(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("user_edit", args=[self.admin.pk]), {"username": "admin", "is_active": "on"})
        self.assertContains(response, "Не можна позбавити себе")
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_admin)
        chief = User.objects.create_superuser("chief", password="x")
        for name in ("user_edit", "user_password"):
            self.assertRedirects(self.client.get(reverse(name, args=[chief.pk])), reverse("users"))

    def test_admin_creates_a_teacher_account(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("user_new"), {
            "username": "boiko", "password1": "дуже-довгий-пароль-7", "password2": "дуже-довгий-пароль-7", "teacher": self.t2.pk})
        self.assertRedirects(response, reverse("users"))
        self.assertEqual(Teacher.objects.get(pk=self.t2.pk).user.username, "boiko")
        # Saving again without changes keeps the link.
        user = User.objects.get(username="boiko")
        self.client.post(reverse("user_edit", args=[user.pk]), {"username": "boiko", "is_active": "on", "teacher": self.t2.pk})
        self.assertEqual(Teacher.objects.get(pk=self.t2.pk).user, user)
