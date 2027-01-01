import { Directory, byId, displayName, element, fillLesson, lessonsAt, t, timeLabel, weekTable } from "./common.js";

const data = JSON.parse(byId("timetable-data").textContent);
const daySelect = byId("day-select");

const own = (view, name) => data.lessons.filter((lesson) => lesson[view] === name);

function table(view, name) {
  return weekTable(data, own(view, name), (cell, lessons) => {
    cell.append(...lessons.map((lesson) => fillLesson(element("div"), lesson, view)));
    if (!lessons.length) {
      cell.className = "free-cell";
      cell.textContent = "—";
    }
  });
}

function renderDay() {
  const day = Number(daySelect.value);
  const lessons = own(directory.view, directory.name);
  const list = element("ol");
  data.bells.forEach((_, period) => {
    const item = element("li");
    const here = lessonsAt(lessons, day, period);
    const cell = element("div");
    cell.append(...here.map((lesson) => fillLesson(element("div"), lesson, directory.view)));
    if (!here.length) cell.append(element("span", t("Уроків немає", "No lessons"), "free-day-slot"));
    item.append(timeLabel(data.bells, period), cell);
    list.append(item);
  });
  byId("day-list").replaceChildren(list);
}

function render() {
  byId("schedule-title").textContent = displayName(directory.view, directory.name);
  byId("grid").replaceChildren(table(directory.view, directory.name));
  renderDay();
}

if (data.lessons.length) {
  data.days.forEach((day, index) => daySelect.append(new Option(day, index)));
  const today = (new Date().getDay() + 6) % 7;
  daySelect.value = today < data.days.length ? today : 0;
  daySelect.addEventListener("change", renderDay);

  const views = Object.values(data.views);
  if (views.length === 1) byId("views").hidden = true;
  if (views.length === 1 && views[0].length === 1) {
    document.querySelector(".directory").hidden = true;
    document.querySelector(".layout").classList.add("single");
  }
  var directory = new Directory(data.views, () => render());
  render();

  byId("print-all").hidden = directory.views[directory.view].length < 2;
  byId("print").addEventListener("click", () => window.print());
  byId("print-all").addEventListener("click", () => {
    byId("print-area").replaceChildren(...directory.views[directory.view].map((name) => {
      const page = element("section");
      page.append(element("h2", displayName(directory.view, name)), table(directory.view, name));
      return page;
    }));
    document.body.classList.add("printing-all");
    window.print();
  });
  window.addEventListener("afterprint", () => document.body.classList.remove("printing-all"));
} else {
  document.querySelector(".page-heading .buttons").hidden = true;
}
