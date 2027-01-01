// Shared by the published timetable and the editor.

/** The text for the page's language; both versions stand side by side so neither is forgotten. */
export const t = (uk, en) => (document.documentElement.lang === "en" ? en : uk);

export const VIEWS = {
  class: { title: t("Класи", "Classes"), search: t("Знайти клас", "Find a class") },
  teacher: { title: t("Учителі", "Teachers"), search: t("Знайти вчителя", "Find a teacher") },
  room: { title: t("Кабінети", "Rooms"), search: t("Знайти кабінет", "Find a room") },
};
export const WEEKS = [t("непарний тиждень", "odd week"), t("парний тиждень", "even week")];
const collator = new Intl.Collator("uk", { numeric: true });

export const byId = (id) => document.getElementById(id);

export function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export const sorted = (names) => [...names].sort(collator.compare);
export const audience = (lesson) => lesson.class + (lesson.group ? ` (${lesson.group})` : "");

export function displayName(view, name) {
  if (view === "class") return t(`${name} клас`, `Class ${name}`);
  if (view === "room" && /^\d/.test(name)) return t(`Кабінет ${name}`, `Room ${name}`);
  return name;
}

export function describe(lesson, view) {
  const room = lesson.room ?? t("без кабінету", "no room");
  if (view === "class") return [lesson.group, lesson.teacher, room].filter(Boolean).join(" · ");
  if (view === "teacher") return `${audience(lesson)} · ${room}`;
  return `${audience(lesson)} · ${lesson.teacher}`;
}

export function fillLesson(node, lesson, view) {
  node.className = "lesson tone-" + lesson.color;
  node.append(element("span", lesson.subject, "lesson-name"), element("span", describe(lesson, view), "lesson-meta"));
  if (lesson.week !== null && lesson.week !== undefined) node.append(element("span", WEEKS[lesson.week], "tag"));
  return node;
}

export function timeLabel(bells, period) {
  const label = element("div");
  label.append(element("span", t(`${period + 1} урок`,
    `Lesson ${period + 1}`), "slot-title"), element("span", bells[period], "slot-time"));
  return label;
}

export function lessonsAt(lessons, day, period) {
  return lessons.filter((x) => x.day === day && x.period === period)
    .sort((a, b) => (a.week ?? 0) - (b.week ?? 0) || collator.compare(a.group ?? "", b.group ?? ""));
}

/** Weekly table; `fill(cell, lessons, day, period)` draws each cell. */
export function weekTable({ days, bells }, lessons, fill) {
  const table = element("table", undefined, "grid");
  const columns = element("colgroup");
  columns.append(element("col", undefined, "time"));
  const rest = element("col");
  rest.span = days.length;
  columns.append(rest);
  table.append(columns);
  const heading = table.createTHead().insertRow();
  for (const label of [t("Урок / час", "Lesson / time"), ...days]) {
    const header = element("th", label);
    header.scope = "col";
    heading.append(header);
  }
  const body = table.createTBody();
  bells.forEach((_, period) => {
    const row = body.insertRow();
    const header = element("th");
    header.scope = "row";
    header.append(timeLabel(bells, period));
    row.append(header);
    days.forEach((_, day) => fill(row.insertCell(), lessonsAt(lessons, day, period), day, period));
  });
  return table;
}

/** View switch, search and list of names. `views` maps a view to its names. */
export class Directory {
  constructor(views, onChange) {
    this.onChange = onChange;
    this.query = "";
    this.selected = {};
    this.update(views);
    this.view = Object.keys(this.views)[0];
    byId("entity-search").addEventListener("input", (event) => {
      this.query = event.target.value.trim().toLocaleLowerCase("uk");
      this.renderList();
    });
    this.render();
  }

  update(views) {
    this.views = Object.fromEntries(Object.entries(views).map(([view, names]) => [view, sorted(names)]));
    for (const [view, names] of Object.entries(this.views)) {
      if (!names.includes(this.selected[view])) this.selected[view] = names[0];
    }
  }

  get name() { return this.selected[this.view]; }

  show(view, name) {
    if (view !== this.view) {
      this.query = "";
      byId("entity-search").value = "";
    }
    this.view = view;
    if (name) this.selected[view] = name;
    this.render();
    this.onChange();
  }

  render() {
    byId("views").replaceChildren(...Object.keys(this.views).map((view) => {
      const button = element("button", VIEWS[view].title);
      button.type = "button";
      button.setAttribute("aria-pressed", String(view === this.view));
      button.addEventListener("click", () => {
        this.show(view);
        byId("views").querySelector('[aria-pressed="true"]').focus();
      });
      return button;
    }));
    byId("directory-title").textContent = VIEWS[this.view].title;
    byId("entity-search").placeholder = VIEWS[this.view].search;
    this.renderList();
  }

  renderList() {
    const names = this.views[this.view].filter((name) =>
      displayName(this.view, name).toLocaleLowerCase("uk").includes(this.query));
    byId("entity-list").replaceChildren(...names.map((name) => {
      const item = element("li");
      const button = element("button", displayName(this.view, name), "entity");
      button.type = "button";
      button.setAttribute("aria-pressed", String(name === this.name));
      button.addEventListener("click", () => {
        this.show(this.view, name);
        byId("entity-list").querySelector('[aria-pressed="true"]')?.focus();
      });
      item.append(button);
      return item;
    }));
    if (!names.length) byId("entity-list").append(element("li", t("Нічого не знайдено.", "Nothing found."), "empty-search"));
  }
}
