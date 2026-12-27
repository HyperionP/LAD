"use strict";

const days = ["Понеділок", "Вівторок", "Середа", "Четвер", "П’ятниця"];
const times = ["08:30–09:15", "09:25–10:10", "10:25–11:10", "11:25–12:10", "12:25–13:10", "13:20–14:05"];
const classes = ["7-А", "7-Б", "8-А"];
const subjects = [
  { name: "Математика", teacher: "Олена Коваль", room: "204", tone: "violet" },
  { name: "Українська мова", teacher: "Ірина Мельник", room: "105", tone: "blue" },
  { name: "Англійська мова", teacher: "Марія Бондар", room: "207", tone: "teal" },
  { name: "Історія України", teacher: "Андрій Савчук", room: "112", tone: "amber" },
  { name: "Інформатика", teacher: "Наталія Лисенко", room: "301", tone: "violet" },
  { name: "Фізкультура", teacher: "Віктор Шевченко", room: "Спортзал", tone: "rose" },
  { name: "Біологія", teacher: "Тетяна Мороз", room: "209", tone: "teal" },
  { name: "Географія", teacher: "Сергій Романюк", room: "208", tone: "blue" },
];

// A fixed demo timetable. The rows correspond to lesson numbers and the columns to days.
const template = [
  [0, 1, 0, 2, 1],
  [1, 0, 2, 1, 0],
  [2, 4, 1, 0, 3],
  [3, 2, 6, 4, 5],
  [4, 7, 5, 3, 6],
  [5, null, 7, 6, null],
];

const lessons = template.flatMap((row, slot) =>
  row.flatMap((subjectIndex, day) => {
    if (subjectIndex === null) return [];
    return classes.map((className, classIndex) => ({
      ...subjects[(subjectIndex + 2 * classIndex) % subjects.length],
      id: [classIndex, day, slot].join("-"),
      class: className,
      day,
      slot,
    }));
  }),
);

const views = {
  class: { title: "Класи", search: "Знайти клас", entities: classes },
  teacher: { title: "Учителі", search: "Знайти вчителя", entities: subjects.map(({ teacher }) => teacher).sort((a, b) => a.localeCompare(b, "uk")) },
  room: { title: "Кабінети", search: "Знайти кабінет", entities: subjects.map(({ room }) => room).sort((a, b) => a.localeCompare(b, "uk")) },
};

const byId = (id) => document.getElementById(id);
const search = byId("entity-search");
const entityList = byId("entity-list");
const viewButtons = [...document.querySelectorAll("[data-view]")];
let view = "class";
const selected = Object.fromEntries(Object.entries(views).map(([key, value]) => [key, value.entities[0]]));
let activeLesson = null;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function displayName(mode, value) {
  if (mode === "class") return value + " клас";
  if (mode === "room" && value !== "Спортзал") return "Кабінет " + value;
  return value;
}

function renderDirectory(focusSelection = false) {
  const config = views[view];
  const query = search.value.trim().toLocaleLowerCase("uk");
  const items = config.entities.filter((value) => displayName(view, value).toLocaleLowerCase("uk").includes(query));
  byId("directory-title").textContent = config.title;
  search.placeholder = config.search;
  entityList.replaceChildren();
  for (const value of items) {
    const item = element("li");
    const button = element("button", displayName(view, value), "entity");
    button.type = "button";
    button.setAttribute("aria-pressed", String(selected[view] === value));
    button.addEventListener("click", () => {
      if (selected[view] !== value) activeLesson = null;
      selected[view] = value;
      renderDirectory(true);
      renderSchedule();
    });
    item.append(button);
    entityList.append(item);
  }
  if (!items.length) entityList.append(element("li", "За цим запитом нічого не знайдено.", "empty-search"));
  if (focusSelection) entityList.querySelector('[aria-pressed="true"]')?.focus();
}

function lessonButton(lesson) {
  const button = element("button", undefined, "lesson tone-" + lesson.tone);
  const context = {
    class: displayName("room", lesson.room),
    teacher: lesson.class + " · " + lesson.room,
    room: lesson.class + " · " + lesson.teacher,
  }[view];
  button.type = "button";
  button.dataset.lesson = lesson.id;
  button.setAttribute("aria-controls", "detail");
  button.setAttribute("aria-pressed", String(activeLesson?.id === lesson.id));
  button.append(element("span", lesson.name, "lesson-name"), element("span", context, "lesson-meta"));
  button.addEventListener("click", () => {
    activeLesson = activeLesson?.id === lesson.id ? null : lesson;
    for (const card of document.querySelectorAll("[data-lesson]")) {
      card.setAttribute("aria-pressed", String(activeLesson?.id === card.dataset.lesson));
    }
    renderDetails();
    if (activeLesson && matchMedia("(max-width: 780px)").matches) {
      byId("detail-title").scrollIntoView({ block: "nearest" });
    }
  });
  return button;
}

function renderDetails() {
  const panel = byId("detail");
  panel.replaceChildren();
  if (!activeLesson) {
    panel.append(element("p", "Виберіть урок у розкладі, щоб переглянути час, клас, учителя й кабінет.", "detail-hint"));
    return;
  }
  const lesson = activeLesson;
  const fields = [
    ["Час", days[lesson.day] + ", " + times[lesson.slot]],
    ["Клас", lesson.class],
    ["Учитель", lesson.teacher],
    ["Кабінет", displayName("room", lesson.room)],
  ];
  const details = element("dl");
  for (const [label, value] of fields) {
    const field = element("div");
    field.append(element("dt", label), element("dd", value));
    details.append(field);
  }
  panel.append(element("strong", lesson.name, "detail-subject"), details);
}

function timeLabel(slot) {
  const label = element("div");
  label.append(element("span", (slot + 1) + " урок", "slot-title"), element("span", times[slot], "slot-time"));
  return label;
}

function renderWeek(getLesson) {
  const table = element("table");
  table.setAttribute("aria-labelledby", "schedule-title");
  const columns = element("colgroup");
  columns.append(element("col", undefined, "time"));
  const dayColumns = element("col");
  dayColumns.span = days.length;
  columns.append(dayColumns);
  const heading = table.createTHead().insertRow();
  for (const label of ["Урок / час", ...days]) {
    const header = element("th", label);
    header.scope = "col";
    heading.append(header);
  }
  table.prepend(columns);
  const body = table.createTBody();
  for (const [slot] of times.entries()) {
    const row = body.insertRow();
    const header = element("th");
    header.scope = "row";
    header.append(timeLabel(slot));
    row.append(header);
    for (const [day] of days.entries()) {
      const lesson = getLesson(day, slot);
      const cell = row.insertCell();
      if (lesson) {
        cell.append(lessonButton(lesson));
      } else {
        cell.className = "free-cell";
        cell.title = "Уроків немає";
        cell.textContent = "—";
      }
    }
  }
  byId("grid").replaceChildren(table);
}

function renderDay(getLesson) {
  const day = Number(byId("day-select").value);
  const list = element("ol");
  for (const [slot] of times.entries()) {
    const item = element("li");
    const lesson = getLesson(day, slot);
    item.append(timeLabel(slot), lesson ? lessonButton(lesson) : element("span", "Уроків немає", "free-day-slot"));
    list.append(item);
  }
  byId("day-list").replaceChildren(list);
}

function lessonCount(count) {
  const tens = count % 100;
  const units = count % 10;
  if (tens >= 11 && tens <= 14) return count + " уроків";
  if (units === 1) return count + " урок";
  if (units >= 2 && units <= 4) return count + " уроки";
  return count + " уроків";
}

function renderSchedule() {
  const entity = selected[view];
  const matching = lessons.filter((lesson) => lesson[view] === entity);
  const slots = new Map(matching.map((lesson) => [[lesson.day, lesson.slot].join("-"), lesson]));
  const getLesson = (day, slot) => slots.get([day, slot].join("-"));
  const daySelect = byId("day-select");
  byId("schedule-title").textContent = displayName(view, entity);
  byId("schedule-summary").textContent = lessonCount(matching.length) + " на тиждень";
  daySelect.onchange = () => renderDay(getLesson);
  renderWeek(getLesson);
  renderDay(getLesson);
  renderDetails();
}

for (const [index, day] of days.entries()) {
  byId("day-select").append(new Option(day, index));
}

for (const button of viewButtons) {
  button.addEventListener("click", () => {
    if (view === button.dataset.view) return;
    view = button.dataset.view;
    activeLesson = null;
    search.value = "";
    for (const option of viewButtons) {
      option.setAttribute("aria-pressed", String(option === button));
    }
    renderDirectory();
    renderSchedule();
  });
}

search.addEventListener("input", () => renderDirectory());
renderDirectory();
renderSchedule();
