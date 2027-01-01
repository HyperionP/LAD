"""Workbooks: reference data in both directions, and timetables for reading."""

import hashlib
import io
import zipfile
from dataclasses import dataclass, field

from django.db import transaction
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import draft, records
from .languages import local, versions
from .models import WEEKS, Subject, Workload, natural
from .summary import WEEKS_NOTE

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BYTES, MAX_UNPACKED, MAX_ROWS, MAX_ERRORS = 5_000_000, 60_000_000, 5000, 100
COLORS = dict(Subject.COLORS)
HEAD = PatternFill("solid", fgColor="EEEBFF")
THIN = Side(style="thin", color="C9CFDC")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

HELP = (
    _("Як користуватися цим файлом"),
    _("Кожен аркуш — окремий довідник. Не змінюйте назв аркушів і заголовків. Зайві аркуші та стовпці можна вилучити: чого немає у файлі, те не зміниться."),
    _("Рядки зіставляються за назвою, а навантаження — за класом, підгрупою, предметом і вчителем. Нові рядки додаються, наявні оновлюються."),
    _("Стовпець ID заповнює LAD. За ним розпізнаються перейменування. У нових рядках лишіть його порожнім."),
    _("Порожня комірка очищає значення або повертає типове."),
    _("Кілька кабінетів чи видів обладнання розділяйте крапкою з комою: 101; 102."),
    _("Години пишіть так: Пн 1-3, 5; Ср — у понеділок уроки 1–3 і 5 та вся середа."),
    _("1,5 уроку на тиждень можна записати як 1,5 у стовпці «Щотижня уроків» або як 1 щотижня та 1 через тиждень."),
    _("Типи кабінетів та обладнання створюються автоматично. Дні й дзвінки задає адміністратор у налаштуваннях."),
)


def _write(cell, value):
    """Text stays text: a name such as "=1+1" must never become a formula."""
    if isinstance(value, Promise):
        value = str(value)
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def _bytes(book) -> bytes:
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


# --- Reference data ---------------------------------------------------------------

def _cell(f, value):
    if value is None:
        return None
    if f.type == "names":
        return "; ".join(value) or None
    if f.type == "color":
        return str(COLORS[value])
    return None if value == "" else value


def data_workbook(empty: bool = False) -> bytes:
    book = Workbook()
    page = book.active
    page.title = str(_("Довідка"))
    page.column_dimensions["A"].width = 110
    for number, text in enumerate(HELP, 1):
        _write(page.cell(number, 1), text)
        page.cell(number, 1).alignment = Alignment(wrap_text=True, vertical="top")
    page["A1"].font = Font(bold=True, size=14)

    for kind, spec in records.KINDS.items():
        sheet = book.create_sheet(str(spec.label))
        for column, label in enumerate(["ID", *(f.label for f in spec.fields)], 1):
            cell = sheet.cell(1, column)
            _write(cell, label)
            cell.font, cell.fill, cell.border = Font(bold=True), HEAD, BOX
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            sheet.column_dimensions[get_column_letter(column)].width = 7 if column == 1 else max(14, min(30, len(label) + 4))
            if column > 1 and spec.fields[column - 2].type != "integer":
                # Excel would otherwise turn a class such as 5-1 into a date.
                for row in range(2, 502):
                    sheet.cell(row, column).number_format = "@"
        sheet.freeze_panes = "B2"
        for row, record in enumerate(() if empty else records.read(kind), 2):
            for column, value in enumerate([record["id"], *(_cell(f, record[f.name]) for f in spec.fields)], 1):
                _write(sheet.cell(row, column), value)
        if kind == "subjects":
            choice = DataValidation(type="list", formula1=f'"{",".join(map(str, COLORS.values()))}"', allow_blank=True)
            sheet.add_data_validation(choice)
            choice.add("C2:C501")
    return _bytes(book)


class FileError(Exception):
    """The file as a whole cannot be read."""


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    created: list[tuple[str, str]] = field(default_factory=list)  # sheet, title
    updated: list[tuple[str, str, tuple]] = field(default_factory=list)  # sheet, title, changes
    deleted: list[str] = field(default_factory=list)
    lost_lessons: int = 0
    unchanged: int = 0
    stale: bool = False  # Data changed after the preview, so nothing was applied.

    @property
    def changes(self) -> int:
        return len(self.created) + len(self.updated) + len(self.deleted)

    @property
    def digest(self) -> str:
        shown = repr((self.created, self.updated, self.deleted, self.lost_lessons))
        return hashlib.sha256(shown.encode()).hexdigest()


def _shown(value) -> str:
    if isinstance(value, list):
        value = "; ".join(value)
    return "—" if value in (None, "") else str(value)


def _open(content: bytes):
    if len(content) > MAX_BYTES:
        raise FileError(_("Файл завеликий. Найбільший розмір — 5 МБ."))
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED:
                raise FileError(_("Файл завеликий після розпакування."))
        return load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except FileError:
        raise
    except Exception:  # Damaged files fail in many different ways inside the parser.
        raise FileError(_("Не вдалося прочитати файл. Збережіть його у форматі .xlsx і спробуйте ще раз.")) from None


def _text(value):
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise records.RecordError(_("Excel перетворив значення на дату або інший тип. Задайте комірці текстовий формат і введіть його ще раз"))
    return str(value).strip() or None


def _value(f, raw):
    text = _text(raw)
    if text is None:
        return None
    if f.type == "integer":
        try:
            number = float(text.replace(",", "."))
        except ValueError:
            raise records.RecordError(_("«%(label)s»: очікується число, а не «%(text)s»") % {"label": f.label, "text": text}) from None
        if number < 0 or not (number.is_integer() or f.name == "per_week" and (2 * number).is_integer()):
            raise records.RecordError(_("«%(label)s»: значення «%(text)s» не підходить") % {"label": f.label, "text": text})
        return number if number % 1 else int(number)
    if f.type == "names":
        return [x.strip() for x in text.split(";") if x.strip()]
    if f.type == "color":
        return {name: key for key, label in COLORS.items() for name in versions(label)}.get(text.casefold(), text)
    return text


def _rows(sheet, spec):
    """(row number, record or error) for each filled row."""
    rows = sheet.iter_rows(values_only=True, max_row=MAX_ROWS + 2, max_col=60)
    header = [" ".join(str(x).split()) if x is not None else None for x in next(rows, ())]
    known = {"ID": None} | {name: f for f in spec.fields for name in versions(f.label)}
    if unknown := [x for x in header if x and x not in known]:
        raise records.RecordError(_("невідомі стовпці: %(names)s") % {"names": ", ".join(unknown)})
    present = {known[x].name for x in header if x and x != "ID"}
    if missing := [str(f.label) for f in spec.fields if (f.required or f.name in spec.key) and f.name not in present]:
        raise records.RecordError(_("бракує стовпців: %(names)s") % {"names": ", ".join(missing)})
    for number, cells in enumerate(rows, 2):
        filled = {label: cells[i] for i, label in enumerate(header) if label and i < len(cells)}
        if all(value is None or str(value).strip() == "" for label, value in filled.items() if label != "ID"):
            continue
        if number > MAX_ROWS + 1:
            raise records.RecordError(_("забагато рядків, дозволено до %(number)s") % {"number": MAX_ROWS})
        try:
            record = {known[label].name: _value(known[label], raw) for label, raw in filled.items() if label != "ID"}
            pk = _text(filled.get("ID"))
            if pk and pk.isdecimal() and len(pk) < 18:
                record["id"] = int(pk)
            if (per_week := record.get("per_week")) and per_week % 1:
                if record.get("alternate"):
                    raise records.RecordError(_("вкажіть або 1,5 щотижня, або окремо уроки через тиждень"))
                record |= {"per_week": int(per_week), "alternate": 1}
            yield number, record
        except records.RecordError as error:
            yield number, error


def import_data(content: bytes, replace_workload: bool, confirmed: str | None = None) -> Report:
    """Read a workbook and save everything or nothing. Without `confirmed`, the digest
    of a previous report, or if the changes now differ from it, only reports."""
    book, report = _open(content), Report()
    titles = {" ".join(name.split()).casefold(): name for name in book.sheetnames}
    sheets = {  # Files may come from the interface in any language.
        kind: titles[name.casefold()]
        for kind, spec in records.KINDS.items() for name in versions(spec.label) if name.casefold() in titles}
    if not sheets:
        names = ", ".join(str(spec.label) for spec in records.KINDS.values())
        raise FileError(_("У файлі немає жодного потрібного аркуша. Очікуються: %(names)s.") % {"names": names})
    if replace_workload and "workload" not in sheets:
        raise FileError(_("Щоб замінити навантаження, у файлі має бути аркуш «Навантаження»."))

    with transaction.atomic(), draft.change():
        for kind in sheets:
            spec, seen = records.KINDS[kind], set()
            try:
                for number, record in _rows(book[sheets[kind]], spec):
                    try:
                        if isinstance(record, records.RecordError):
                            raise record
                        change = records.save(kind, record, strict=False, seen=seen)
                    except records.RecordError as error:
                        report.errors.append(_("%(sheet)s, рядок %(number)s: %(error)s") % {
                            "sheet": spec.label, "number": number, "error": error})
                        if len(report.errors) >= MAX_ERRORS:
                            report.errors.append(_("Є й інші помилки. Виправте ці та завантажте файл ще раз."))
                            break
                    else:
                        if change.created:
                            report.created.append((str(spec.label), change.title))
                        elif change.fields:
                            report.updated.append((
                                str(spec.label), change.title, tuple((a, _shown(b), _shown(c)) for a, b, c in change.fields)))
                        else:
                            report.unchanged += 1
            except records.RecordError as error:
                report.errors.append(f"{spec.label}: {error}")
            if len(report.errors) >= MAX_ERRORS:
                break
            if kind == "workload" and replace_workload and not report.errors:
                gone = Workload.objects.exclude(pk__in=seen)
                report.deleted = [records.title(kind, records.to_record(kind, x)) for x in gone]
                report.lost_lessons = sum(x.lessons.count() for x in gone)
                gone.delete()
        if not report.errors:
            report.errors += records.check_splits()
        report.stale = confirmed is not None and confirmed != report.digest
        if report.errors or confirmed is None or report.stale:
            transaction.set_rollback(True)
    book.close()
    return report


# --- Timetables -------------------------------------------------------------------

VIEWS = {"class": _("Класи"), "teacher": _("Учителі"), "room": _("Кабінети")}


def _audience(x):
    return x["class"] + (f" ({x['group']})" if x["group"] else "")


def timetable_workbook(data: dict, views) -> bytes:
    """One sheet per view with a column for each class, teacher or room, and a flat list."""
    book = Workbook()
    book.remove(book.active)
    wrap = Alignment(wrap_text=True, vertical="top")
    for view in views:
        sheet = book.create_sheet(str(VIEWS[view]))
        names = sorted({x[view] for x in data["lessons"] if x[view]}, key=natural)
        cells = {}
        for x in sorted(data["lessons"], key=lambda x: (x["week"] or 0, natural(x["group"] or ""))):
            who = {
                "class": [x["group"], x["teacher"], x["room"]],
                "teacher": [_audience(x), x["room"]],
                "room": [_audience(x), x["teacher"]],
            }[view]
            text = f"{x['subject']}\n{', '.join(filter(None, who))}"
            if x["week"] is not None:
                text += f"\n[{WEEKS[x['week']]}]"
            cells.setdefault((x["day"], x["period"], x[view]), []).append(text)
        for column, label in enumerate([_("День"), _("Урок"), _("Час"), *names], 1):
            cell = sheet.cell(1, column)
            _write(cell, label)
            cell.font, cell.fill, cell.border = Font(bold=True), HEAD, BOX
            sheet.column_dimensions[get_column_letter(column)].width = (13, 6, 13)[column - 1] if column < 4 else 26
        row = 2
        for day, day_name in enumerate(map(local, data["days"])):
            for period, bell in enumerate(data["bells"]):
                values = [day_name, period + 1, bell, *("\n".join(cells.get((day, period, n), [])) or None for n in names)]
                for column, value in enumerate(values, 1):
                    cell = sheet.cell(row, column)
                    _write(cell, value)
                    cell.alignment, cell.border = wrap, BOX
                row += 1
        sheet.freeze_panes = "D2"
        sheet.page_setup.orientation, sheet.page_setup.paperSize = "landscape", sheet.PAPERSIZE_A4
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.print_title_rows, sheet.print_title_cols = "1:1", "A:C"

    sheet = book.create_sheet(str(_("Уроки")))
    head = [_("День"), _("Урок"), _("Час"), _("Тиждень"), _("Клас"), _("Підгрупа"), _("Предмет"), _("Учитель"), _("Кабінет")]
    rows = [
        [local(data["days"][x["day"]]), x["period"] + 1, data["bells"][x["period"]],
         _("щотижня") if x["week"] is None else WEEKS[x["week"]], x["class"], x["group"], x["subject"], x["teacher"], x["room"]]
        for x in sorted(data["lessons"], key=lambda x: (x["day"], x["period"], natural(x["class"]), x["group"] or ""))]
    for number, values in enumerate([head, *rows], 1):
        for column, value in enumerate(values, 1):
            _write(sheet.cell(number, column), value)
    for column, width in enumerate((13, 6, 13, 12, 9, 12, 26, 26, 14), 1):
        sheet.cell(1, column).font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:I{len(rows) + 1}"
    return _bytes(book)


def summary_workbook(data: dict, school: str, source: str) -> bytes:
    """The week of all teachers, one A4 landscape page wide."""
    book = Workbook()
    sheet, periods, last = book.active, data["periods"], 1 + len(data["days"]) * data["periods"]
    sheet.title = str(_("Учителі"))
    center, bold = Alignment(horizontal="center", vertical="center", wrap_text=True), Font(bold=True, size=10)
    thick = Side(style="medium", color="525E75")

    def border(column):
        return Border(left=thick if column > 1 and (column - 2) % periods == 0 else THIN, top=THIN, bottom=THIN,
                      right=thick if column == last else THIN)

    _write(sheet.cell(1, 1), f"{_('Розклад учителів')} · {school} · {source}")
    sheet.cell(1, 1).font = Font(bold=True, size=13)
    if data["alternating"]:
        _write(sheet.cell(2, 1), WEEKS_NOTE)
        sheet.cell(2, 1).font = Font(color="525E75", size=9)
    _write(sheet.cell(3, 1), _("Учитель"))
    sheet.merge_cells(start_row=3, end_row=4, start_column=1, end_column=1)
    for day, name in enumerate(data["days"]):
        start = 2 + day * periods
        _write(sheet.cell(3, start), name)
        sheet.merge_cells(start_row=3, end_row=3, start_column=start, end_column=start + periods - 1)
        for period in range(periods):
            sheet.cell(4, start + period).value = period + 1
    for row in (3, 4):
        for column in range(1, last + 1):
            cell = sheet.cell(row, column)
            cell.font, cell.fill, cell.alignment, cell.border = bold, HEAD, center, border(column)
    for number, row in enumerate(data["rows"], 5):
        name = sheet.cell(number, 1)
        _write(name, row["name"])
        name.font, name.border, name.alignment = bold, border(1), Alignment(vertical="center")
        for column, lines in enumerate(row["cells"], 2):
            cell = sheet.cell(number, column)
            _write(cell, "\n".join(lines) or None)
            cell.font, cell.alignment, cell.border = Font(size=8 if len(lines) > 1 else 10), center, border(column)
        sheet.row_dimensions[number].height = 24 if any(len(lines) > 1 for lines in row["cells"]) else 18
    sheet.column_dimensions["A"].width = max([14, *(len(row["name"]) + 3 for row in data["rows"])])
    for column in range(2, last + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 5.7
    sheet.freeze_panes = "B5"
    sheet.page_setup.orientation, sheet.page_setup.paperSize = "landscape", sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = "3:4"
    sheet.print_options.horizontalCentered = True
    margins = sheet.page_margins
    margins.left = margins.right = margins.top = margins.bottom = 0.3
    return _bytes(book)


# --- Statistics -------------------------------------------------------------------

def substitutions_workbook(day, rows, school: str) -> bytes:
    """The change sheet of one day, one A4 landscape page wide."""
    book = Workbook()
    sheet = book.active
    sheet.title = str(_("Заміни"))
    _write(sheet.cell(1, 1), f"{_('Заміни')} · {day.name}, {day.date:%d.%m.%Y} · {school}")
    sheet.cell(1, 1).font = Font(bold=True, size=13)
    heads = (_("Урок"), _("Час"), _("Клас"), _("Предмет"), _("Відсутність"), _("Заміна"), _("Кабінет"))
    lines = [(x.number, day.time(x), x.audience, x.subject, x.absence.teacher.name, x.result, x.room) for x in rows]
    for number, line in enumerate((heads, *lines), 3):
        for column, value in enumerate(line, 1):
            cell = sheet.cell(number, column)
            _write(cell, value)
            cell.border, cell.alignment = BOX, Alignment(vertical="center", wrap_text=True)
            if number == 3:
                cell.font, cell.fill = Font(bold=True), HEAD
    for column, width in enumerate((7, 14, 16, 24, 28, 34, 16), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "A4"
    sheet.page_setup.orientation, sheet.page_setup.paperSize = "landscape", sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = "3:3"
    return _bytes(book)


def statistics_workbook(reports, school: str, source: str) -> bytes:
    """One sheet per report. Numbers stay numbers, so they can be sorted and summed."""
    book = Workbook()
    book.remove(book.active)
    bold, muted = Font(bold=True), Font(color="525E75", size=9)

    def put(sheet, row, column, value, kind):
        cell = sheet.cell(row, column)
        if kind == "percent":
            cell.value, cell.number_format = value / 100, "0.0%"
        else:
            _write(cell, str(value) if kind == "text" else value)
        return cell

    for report in reports:
        title = "".join(" " if x in "[]:*?/\\" else x for x in report.title).strip(" '")[:31] or str(_("Статистика"))
        sheet = book.create_sheet(title)
        _write(sheet.cell(1, 1), report.title)
        sheet.cell(1, 1).font = Font(bold=True, size=14)
        _write(sheet.cell(2, 1), f"{school} · {source}")
        sheet.cell(2, 1).font = muted
        row, widths = 4, {}
        for column, value in report.facts:
            put(sheet, row, 1, column.label, "text")
            put(sheet, row, 2, value, column.kind).alignment = Alignment(horizontal="right")
            row += 1
        row += bool(report.facts)
        for table in report.tables:
            if len(report.tables) > 1:
                put(sheet, row, 1, table.title, "text").font = bold
                row += 1
            if table.note:
                put(sheet, row, 1, table.note, "text").font = muted
                row += 1
            head = row
            for number, column in enumerate(table.columns, 1):
                cell = put(sheet, head, number, column.label, "text")
                cell.font, cell.fill, cell.border = bold, HEAD, BOX
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            for row, values in enumerate(table.rows, head + 1):
                for number, (column, value) in enumerate(zip(table.columns, values), 1):
                    put(sheet, row, number, value, column.kind).border = BOX
                    if column.kind == "text":
                        widths[number] = max(widths.get(number, 0), len(str(value)) + 2)
            if len(report.tables) == 1:
                sheet.auto_filter.ref = f"A{head}:{get_column_letter(len(table.columns))}{row}"
                sheet.freeze_panes = f"B{head + 1}"
            row += 2
        for number in range(1, 12):
            sheet.column_dimensions[get_column_letter(number)].width = max(
                32 if number == 1 else 15, min(40, widths.get(number, 0)))
        sheet.page_setup.orientation, sheet.page_setup.paperSize = "landscape", sheet.PAPERSIZE_A4
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    return _bytes(book)
