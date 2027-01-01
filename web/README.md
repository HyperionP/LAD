# LAD · Web application

**English** · [Українська](README.uk.md)

A Django application with reference data, a draft, automatic scheduling and publishing. The timetable is computed by the [solver](../solver/README.md) module.

## Running on your own computer

You need [uv](https://docs.astral.sh/uv/). Run the commands in the `web` folder. The database is the file `db.sqlite3`.

```bash
export LAD_DEBUG=1
uv run python manage.py migrate
uv run python manage.py load_sample --demo-users
uv run python manage.py runserver 8010
```

Start the worker in a separate terminal. Without it, automatic scheduling stays in the queue:

```bash
LAD_DEBUG=1 uv run python manage.py run_worker
```

`load_sample` fills an empty database with an invented Ukrainian school. `--demo-users` adds the accounts `admin`, `scheduler` and `teacher`; their password is in `timetable/management/commands/load_sample.py`. This option is disabled outside development mode. These commands print their output in Ukrainian.

## Installing on a server

You need Docker. In the root folder of the project:

1. Copy `.env.example` to `.env` and fill in the values.
2. Run `docker compose up -d --build`. Database migrations run by themselves.
3. Create the main administrator: `docker compose exec web python manage.py createsuperuser`.
4. Put an HTTPS proxy (such as Caddy or nginx) in front of the application. It must pass the `Host` header on and set `X-Forwarded-Proto` itself. Set `LAD_HTTPS=1` in `.env`. The application listens on `127.0.0.1` only.

Backing up the database:

```bash
docker compose exec -T db pg_dump -U lad -Fc lad > lad-backup.dump
```

Restoring into an empty database:

```bash
docker compose exec -T db pg_restore -U lad -d lad --clean --if-exists < lad-backup.dump
```

There must be exactly one `worker`: when it starts, it treats unfinished calculations as interrupted.

## Interface language

The default language is Ukrainian. The “English” button in the top menu switches the interface, and “Українська” switches it back. The choice is kept in the browser for a year and does not require signing in. LAD ignores the language of the browser itself.

Error messages, timetable checks, and Excel and PDF files are in English too. Names entered by the school are not translated. Import reads Excel files in both languages. Agents get messages in Ukrainian through MCP and the HTTP API.

## Building a timetable

1. The **administrator** sets the days, bell times and public access in “Settings” and creates users. One person may have several roles.
2. The **scheduler** fills in “Data”: room types, rooms, subjects, teachers, classes with groups, and workload.
3. In “Draft” they press “Build timetable”, move and lock lessons, and schedule again if needed. Locked lessons stay in place.
4. They publish the timetable. This is possible only when all lessons are placed and there are no violations. Earlier versions are kept.

## Changes during the year

When a teacher leaves or changes hours, or a room closes, do not build the timetable anew:

1. Make the change in “Data”. If lessons pass to another teacher, change the teacher in the existing workload. If you delete the workload and create a new one, its lessons disappear from the draft and LAD will not know where they were.
2. In “Draft” press “Update with fewest changes”. LAD fixes the violations, places the remaining lessons and moves as few others as possible. Locked lessons stay in place.
3. Look through “What changed”. Moved lessons are also marked in the grid. If the result does not suit you, press “Undo”.
4. Publish the timetable. Until then teachers see the previous version.

The starting point is the current draft, not the published version. If the draft is already different, first restore the version you need on the “Versions” page.

To avoid gaps for classes, LAD may move a few more lessons: one gap weighs as much as three moves. Other wishes, such as teachers' gaps and late starts, only decide between options with the same number of changes, so they may get worse.

## Substitutions

The “Substitutions” page shows the changes of one day. It is based on the published timetable, not the draft.

1. Press “Add absence”, choose the teacher and the days. For part of a day give lesson numbers. LAD does not store the reason.
2. For each lesson LAD offers the best substitute. Press “Assign”, or “All options” to see every free teacher and why the others cannot. A lesson can also be cancelled.
3. Print the sheet or download it as Excel.

Teachers of the same subject come first, then those who already have lessons that day, do not have this hour marked as undesired and have had fewer substitutions this month. LAD knows who teaches a subject from the published timetable. If a class is split, the teacher of the other group may take both groups when they fit in the room.

LAD does not offer teachers who are absent, teaching or unavailable at that hour. If a decision stops working, for example because the substitute falls ill or a new timetable is published, the lesson is marked as needing a decision again.

Substitutions do not change the published timetable or the statistics. Schedulers make the decisions and administrators see the whole sheet. Teachers see only their own absences and substitutions.

If there are lessons every other week, an administrator must first set “Day of an odd week” in the settings. A teacher who appears in absences or substitutions cannot be deleted. If such a teacher has left, mark all their hours as unavailable and they will no longer be offered.

## Statistics

The “Statistics” page covers the published timetable or the draft.

- **Overview:** totals, the busiest teachers, rooms, classes and subjects, and the number of simultaneous lessons by day.
- **Sections:** teachers, classes, rooms and subjects. Click a column heading to sort, or search for a row.
- **Details:** click a name. For a teacher, for example, you see their classes, subjects, rooms and days.

Every page can be downloaded as Excel or PDF, or printed. From the overview, all sections are downloaded together. A scheduler sees everything, an administrator sees the published timetable, and a teacher sees only their own numbers.

A lesson every other week counts as 0.5. Lessons of groups held at the same time are one lesson for pupils but separate hours for each teacher.

## Timetable of all teachers

The “All teachers” button is on the “Timetable” and “Draft” pages. Surnames with initials are on the left, days and lesson numbers are in the columns, and each cell shows the class. The sheet prints in landscape with all days fitting the width, and can be downloaded as Excel.

LAD works out the surname and initials from the full name; this is designed for Ukrainian names. If two teachers would be shortened to the same text, full names are shown.

## Excel

Use the page “Data → Excel” and the “Excel” buttons next to the timetable.

- **Data export.** The file holds subjects, rooms, teachers, classes, groups and workload. You can change it and upload it back. An empty template is available.
- **Import.** LAD first shows all changes, or errors with row numbers. Data changes only after you confirm, all of it or none. What is not in the file stays. A separate option replaces the whole workload.
- **Timetable export.** Sheets by class, teacher and room, and a full list of lessons. This file cannot be imported back into LAD.

Import reads `.xlsx` files of up to 5 MB with the same sheets and column names as the template. An administrator sets the days and bell times in the settings. An import cannot be undone, so download the current data before large changes.

## Agents: MCP and API

On the “Agents” page a scheduler creates a key with a name, an access level and an expiry. The key is shown once; the database stores only its hash. A key acts on behalf of the scheduler and stops working when it is revoked, when it expires, or when the user loses the role.

| Level | What is allowed |
| --- | --- |
| View | Data, draft, published timetable, free places for a lesson. |
| Change | Also changing data and the draft, and automatic scheduling. |
| Publish | Also publishing the timetable. |

**MCP** is served at `/mcp` (Streamable HTTP). To connect Claude Code:

```bash
claude mcp add --transport http lad https://ADDRESS/mcp --header "Authorization: Bearer KEY"
```

The client must be able to send a custom header. Signing in through OAuth is not supported.

**The HTTP API** has the same operations: `POST /api/v1/<operation>` with JSON in the body. The OpenAPI description is at `/api/v1/openapi.json`.

```bash
curl https://ADDRESS/api/v1/get_timetable -H "Authorization: Bearer KEY" -H "Content-Type: application/json" -d '{"source": "published", "class": "7-А"}'
```

Agents go through the same checks as people. Changes to the draft can be undone, changes to reference data cannot. Names from the database reach the agent and its provider, so grant access in line with the school's rules on personal data.

## Tests

```bash
LAD_DEBUG=1 uv run python manage.py test
```

The tests pass on SQLite and PostgreSQL. `LAD_DATABASE_URL` selects another database.

## Translation

Text in the code is in Ukrainian, and the English translation is in `locale/en/LC_MESSAGES/django.po`. After changing text on a page or in Python, run these commands and translate the new lines in the `.po` file in between. You need GNU gettext.

```bash
LAD_DEBUG=1 uv run python manage.py makemessages -l en --ignore .venv --no-location --no-wrap
LAD_DEBUG=1 uv run python manage.py compilemessages -l en --ignore .venv
```

The `.mo` file is kept in the repository too, so running LAD does not need gettext. In JavaScript both languages stand side by side: `t("Клас", "Class")`. Messages of the `solver` module also carry both languages. The tests find untranslated text on pages and in Python code.

## Structure

| File | Purpose |
| --- | --- |
| `timetable/models.py` | Reference data, workload, draft, calculations, publications. |
| `timetable/draft.py` | Rules of the draft: checking, moving, undoing, publishing. |
| `timetable/generation.py` | The queue of calculations and the worker. |
| `timetable/records.py` | Reading and saving data for Excel and the API. |
| `timetable/excel.py` | Excel workbooks: import and export. |
| `timetable/summary.py` | The timetable of all teachers on one sheet. |
| `timetable/substitutions.py` | Absences, ranking of substitutes, decisions. |
| `timetable/stats.py` | Statistics. |
| `timetable/pdf.py` | Statistics as PDF, with the DejaVu font in `timetable/fonts/`. |
| `timetable/tools.py` | Operations for agents, their schemas and access levels. |
| `timetable/api.py` | Keys, the HTTP API and the MCP server. |
| `timetable/languages.py` | Choosing the language and translating stored texts. |
| `timetable/access.py` | Access by role. |
| `timetable/static/timetable/` | The grid for viewing, and the editor. |
