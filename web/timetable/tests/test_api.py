import json

from django.urls import reverse
from django.utils import timezone

from timetable import api, generation, tools
from timetable.models import AccessKey, Lesson, Publication, Subject, User, Workload

from .base import SchoolCase

READ, EDIT, PUBLISH = tools.READ, tools.EDIT, tools.PUBLISH


class ApiCase(SchoolCase):
    def setUp(self):
        super().setUp()
        self.key = self.make(PUBLISH)

    def make(self, level, user=None, expires=None):
        return api.create_key(user or self.scheduler, "test", level, expires)

    def post(self, name, arguments=None, status=200, key=None):
        response = self.client.post(
            f"/api/v1/{name}", json.dumps(arguments or {}), content_type="application/json",
            headers={"Authorization": f"Bearer {key or self.key}"})
        self.assertEqual(response.status_code, status, response.content.decode()[:600])
        return response.json()

    def rpc(self, method, params=None, key=None, status=200, headers=(), **extra):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}} | extra
        response = self.client.post("/mcp", json.dumps(body), content_type="application/json", headers={
            "Authorization": f"Bearer {key or self.key}", "Accept": "application/json, text/event-stream", **dict(headers)})
        self.assertEqual(response.status_code, status, response.content.decode()[:600])
        return response.json() if response.content else None


class KeyTests(ApiCase):
    def test_only_a_valid_key_of_an_active_scheduler_works(self):
        past = timezone.now() - timezone.timedelta(seconds=1)
        retired = User.objects.create_user("retired", is_scheduler=True, is_active=False)
        for key in ("wrong", self.make(READ, expires=past), self.make(READ, self.teacher), self.make(READ, self.admin),
                    self.make(READ, retired)):
            self.post("get_overview", status=401, key=key)
            self.rpc("tools/list", status=401, key=key)
        # A browser session is not enough, so other sites cannot use its cookies.
        self.client.force_login(self.scheduler)
        self.assertEqual(self.client.post("/api/v1/get_overview").status_code, 401)
        self.assertEqual(self.client.post("/mcp").status_code, 401)
        self.post("get_overview")
        self.assertIsNotNone(AccessKey.objects.get(digest=api.digest(self.key)).last_used)

    def test_level_limits_operations(self):
        reader, editor = self.make(READ), self.make(EDIT)
        names = {t["name"] for t in self.rpc("tools/list", key=reader)["result"]["tools"]}
        self.assertEqual(names, {"get_overview", "list_data", "get_timetable", "find_places"})
        self.post("undo", status=403, key=reader)
        self.assertTrue(self.rpc("tools/call", {"name": "clear_draft"}, key=reader)["result"]["isError"])
        self.fill()
        self.post("publish", status=403, key=editor)
        self.assertTrue(self.rpc("tools/call", {"name": "publish"}, key=editor)["result"]["isError"])
        self.assertEqual(Publication.objects.count(), 0)
        self.post("publish")
        self.assertEqual(Publication.objects.get().created_by, self.scheduler)

    def test_page_shows_a_key_once_and_revokes_it(self):
        self.client.force_login(self.scheduler)
        response = self.client.post(reverse("access_keys"), {"name": "Агент", "level": EDIT, "days": 30})
        key = response.context["new_key"]
        self.assertContains(response, key)
        self.assertNotContains(self.client.get(reverse("access_keys")), key)
        self.assertFalse(AccessKey.objects.filter(digest=key).exists())
        saved = AccessKey.objects.get(name="Агент")
        self.assertEqual((saved.expires - timezone.now()).days, 29)
        self.post("undo", status=422, key=key)
        other = User.objects.create_user("other", is_scheduler=True)
        self.client.force_login(other)
        self.client.post(reverse("access_keys"), {"revoke": saved.pk})
        self.assertTrue(AccessKey.objects.filter(pk=saved.pk).exists())
        self.client.force_login(self.scheduler)
        self.client.post(reverse("access_keys"), {"revoke": saved.pk})
        self.post("undo", status=401, key=key)


class OperationTests(ApiCase):
    def test_an_agent_can_go_from_empty_data_to_publication(self):
        self.post("delete_data", {"kind": "workload", "ids": [self.wa.pk, self.wb.pk]})
        self.post("save_data", {"kind": "subjects", "items": [{"name": "Інформатика"}, {"name": "Технології"}]})
        self.post("save_data", {"kind": "groups", "items": [
            {"class": "7-А", "name": n, "split": "s", "size": 10} for n in ("гр 1", "гр 2")]})
        self.post("save_data", {"kind": "workload", "items": [
            {"class": "7-А", "group": "гр 1", "subject": "Інформатика", "teacher": "Олена Коваль", "per_week": 1},
            {"class": "7-А", "group": "гр 2", "subject": "Технології", "teacher": "Петро Бойко", "per_week": 1}]})
        self.post("start_generation", {"seconds": 15})
        self.assertFalse(self.post("get_overview")["draft"]["generation"]["finished"])
        generation.work_once()
        draft = self.post("get_overview")["draft"]
        self.assertEqual((draft["generation"]["status"], draft["ready_to_publish"]), ("solved", True))
        self.post("publish")
        lessons = self.post("get_timetable", {"source": "published", "class": "7-А"})["lessons"]
        self.assertEqual({(x["day"], x["lesson"]) for x in lessons}, {(lessons[0]["day"], lessons[0]["lesson"])})
        self.assertNotIn("lesson_id", lessons[0])

    def test_lessons_use_peoples_numbering(self):
        unplaced = self.post("get_timetable", {"source": "draft", "class": "7-Б"})["unplaced"][0]
        self.assertEqual((unplaced["workload_id"], unplaced["count"]), (self.wb.pk, 1))
        self.post("place_lesson", {"workload_id": self.wb.pk, "day": 1, "lesson": 2, "room": "102"})
        lesson = Lesson.objects.get()
        self.assertEqual((lesson.day, lesson.period), (0, 1))
        shown = self.post("get_timetable", {"source": "draft", "room": "102"})["lessons"][0]
        self.assertEqual((shown["day"], shown["lesson"], shown["week"]), (1, 2, None))
        found = self.post("find_places", {"workload_id": self.wa.pk})
        self.assertIn({"day": 1, "lesson": 2, "reason": "Олена Коваль має урок у 7-Б"}, found["blocked"])
        self.assertEqual(len(found["free"]), 34)
        self.assertIn("має урок", self.post(
            "place_lesson", {"workload_id": self.wa.pk, "day": 1, "lesson": 2}, status=422)["error"])
        self.post("move_lesson", {"lesson_id": lesson.pk, "day": 5, "lesson": 7})
        self.post("lock_lesson", {"lesson_id": lesson.pk, "locked": True})
        self.post("remove_lesson", {"lesson_id": lesson.pk}, status=422)
        for _ in range(3):
            self.post("undo")
        self.assertEqual(Lesson.objects.count(), 0)

    def test_repair_reports_changes_in_peoples_numbering(self):
        self.fill()
        self.post("save_data", {"kind": "teachers", "items": [{"name": "Олена Коваль", "unavailable": "Ср"}]})
        self.post("start_generation", {"seconds": 15, "keep_current": True})
        generation.work_once()
        draft = self.post("get_overview")["draft"]
        self.assertTrue(draft["generation"]["kept_current"])
        moved = draft["changes_by_latest_repair"]["moved"]
        self.assertEqual([(x["class"], x["before"]["day"], x["before"]["lesson"]) for x in moved], [("7-Б", 3, 1)])

    def test_every_other_week(self):
        w = self.workload(self.a, self.t2, per_week=0, alternate=1)
        where = {"workload_id": w.pk, "day": 1, "lesson": 1, "every_other_week": True, "week": "even"}
        self.post("place_lesson", where)
        self.assertEqual(Lesson.objects.get().week, 1)
        self.assertEqual(self.post("get_timetable", {"source": "draft", "class": "7-А"})["lessons"][0]["week"], "even")

    def test_save_is_all_or_nothing_and_keeps_other_fields(self):
        items = [{"name": "Фізика"}, {"id": 10**9, "name": "Х"}]
        self.assertIn("items[1]", self.post("save_data", {"kind": "subjects", "items": items}, status=422)["error"])
        self.assertFalse(Subject.objects.filter(name="Фізика").exists())
        dry = self.post("save_data", {"kind": "subjects", "items": [{"name": "Фізика"}], "dry_run": True})
        self.assertEqual(dry, {"saved": False, "items": [{"action": "create", "title": "Фізика"}]})
        self.assertFalse(Subject.objects.filter(name="Фізика").exists())
        self.wa.preferred_rooms.add(self.r2)
        saved = self.post("save_data", {"kind": "workload", "items": [{"id": self.wa.pk, "teacher": "Петро Бойко"}]})
        self.assertEqual(saved["items"][0]["changes"], [{"field": "Учитель", "before": "Олена Коваль", "after": "Петро Бойко"}])
        w = Workload.objects.get(pk=self.wa.pk)
        self.assertEqual((w.per_week, w.teacher, list(w.preferred_rooms.all())), (2, self.t2, [self.r2]))
        self.post("save_data", {"kind": "teachers", "items": [{"name": "Олена Коваль", "unavailable": "Пн 1-2"}]})
        self.t1.refresh_from_db()
        self.assertEqual(self.t1.unavailable, ["0-0", "0-1"])

    def test_delete_is_all_or_nothing(self):
        self.assertIn("використовується", self.post(
            "delete_data", {"kind": "teachers", "ids": [self.t2.pk, self.t1.pk]}, status=422)["error"])
        self.t2.refresh_from_db()
        groups = self.groups(self.a)
        self.assertIn("двох підгруп", self.post("delete_data", {"kind": "groups", "ids": [groups[0].pk]}, status=422)["error"])

    def test_bad_input_is_explained(self):
        for name, arguments in (
            ("get_timetable", {}), ("get_timetable", {"source": "draft", "class": "9-Я"}), ("get_timetable", {"source": "x"}),
            ("list_data", {"kind": "rooms", "teacher": "Х"}), ("list_data", {"kind": "nope"}), ("find_places", {}),
            ("move_lesson", {"lesson_id": 1, "day": 0, "lesson": 1}), ("move_lesson", {"lesson_id": 1, "day": 1, "lesson": 1}),
            ("place_lesson", {"workload_id": self.wa.pk, "day": 6, "lesson": 1}),
            ("place_lesson", {"workload_id": self.wa.pk, "day": 1, "lesson": 1, "room": "x"}),
            ("save_data", {"kind": "subjects", "items": [{"name": "a\0b"}]}),
            ("save_data", {"kind": "rooms", "items": [{"name": "9", "type": "я" * 200}]}),
            ("save_data", {"kind": "subjects", "items": [{"name": "Х", "size": 1}]}), ("start_generation", {"seconds": 7}),
            ("undo", {"extra": 1}), ("get_timetable", {"source": "published"}),
        ):
            with self.subTest(name=name, arguments=arguments):
                self.assertTrue(self.post(name, arguments, status=422)["error"])
        self.post("nope", status=404)
        response = self.client.post("/api/v1/undo", "{", content_type="application/json", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(response.status_code, 400)

    def test_openapi_lists_every_operation(self):
        paths = self.client.get("/api/v1/openapi.json").json()["paths"]
        self.assertEqual(set(paths), {f"/{name}" for name in tools.TOOLS})


class McpTests(ApiCase):
    def test_handshake(self):
        result = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], api.VERSIONS[0])
        self.assertEqual(self.rpc("ping")["result"], {})
        response = self.client.post("/mcp", '{"jsonrpc":"2.0","method":"notifications/initialized"}', content_type="application/json",
                                    headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual((response.status_code, response.content), (202, b""))
        self.assertEqual(self.client.get("/mcp", headers={"Authorization": f"Bearer {self.key}"}).status_code, 405)

    def test_tool_calls(self):
        listed = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertEqual(set(listed), set(tools.TOOLS))
        self.assertTrue(listed["get_overview"]["annotations"]["readOnlyHint"])
        self.assertTrue(listed["publish"]["annotations"]["destructiveHint"])
        result = self.rpc("tools/call", {"name": "list_data", "arguments": {"kind": "classes"}})["result"]
        self.assertEqual([x["name"] for x in result["structuredContent"]["items"]], ["7-А", "7-Б"])
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        refused = self.rpc("tools/call", {"name": "publish"})["result"]
        self.assertTrue(refused["isError"])
        self.assertIn("розставлено", refused["content"][0]["text"])

    def test_protocol_errors(self):
        self.assertEqual(self.rpc("nope")["error"]["code"], -32601)
        self.assertEqual(self.rpc("tools/call", {"name": "nope"})["error"]["code"], -32602)
        self.rpc("ping", jsonrpc="1.0", status=400)
        self.rpc("ping", headers={"Origin": "https://evil.example"}, status=403)
        self.rpc("ping", headers={"Origin": "http://testserver"})
        self.rpc("ping", headers={"MCP-Protocol-Version": "1999-01-01"}, status=400)
