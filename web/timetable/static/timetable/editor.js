import { Directory, WEEKS, audience, byId, displayName, element, fillLesson, t, weekTable } from "./common.js";

const root = byId("editor");
let state = null;
let directory = null;
// What is being placed: { lesson } or { item } from the unplaced list, plus the chosen week and room.
let active = null;
let options = null; // Allowed slots for `active`, as returned by the server.
let request = 0; // Ignores answers to outdated option requests.
let busy = false;

// --- Server -------------------------------------------------------------------

async function call(url, body) {
  let response;
  try {
    response = await fetch(url, body && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": root.dataset.csrf },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error(t("Немає зв’язку із сервером. Перевірте мережу й спробуйте ще раз.",
      "The server cannot be reached. Check the network and try again."));
  }
  const type = response.headers.get("Content-Type") ?? "";
  const answer = type.includes("json") ? await response.json() : {};
  if (!response.ok) throw new Error(answer.error ?? t("Сталася помилка на сервері. Оновіть сторінку.",
    "Something went wrong on the server. Reload the page."));
  return answer;
}

async function refresh() {
  apply(await call(root.dataset.state));
}

async function change(body) {
  if (busy) return;
  busy = true;
  notice();
  try {
    const next = await call(root.dataset.change, body);
    active = options = null;
    apply(next);
  } catch (error) {
    active = options = null;
    await refresh().catch(() => {});
    notice(error.message, true);
  } finally {
    busy = false;
  }
}

function notice(text, isError = false, items = []) {
  const box = byId("notice");
  box.hidden = !text;
  box.className = "notice" + (isError ? " error" : "");
  box.replaceChildren(text ?? "");
  if (items.length) {
    const list = element("ul");
    list.append(...items.map((item) => element("li", item)));
    box.append(list);
  }
}

function apply(next) {
  const before = state?.generation;
  state = next;
  const views = { class: state.classes, teacher: state.teachers, room: state.rooms };
  if (directory) {
    directory.update(views);
    directory.render();
  } else {
    directory = new Directory(views, () => { renderGrid(); renderUnplaced(); });
  }
  render();
  const now = state.generation;
  if (before?.active && now && !now.active) announce(now);
  if (now?.active) setTimeout(poll, 1500);
}

let polling = false;
async function poll() {
  if (polling || !state.generation?.active) return;
  polling = true;
  try {
    const next = await call(root.dataset.state);
    polling = false;
    apply(next);
  } catch (error) {
    polling = false;
    notice(error.message, true);
    setTimeout(poll, 5000);
  }
}

function announce(generation) {
  if (generation.status === "solved" && generation.keep) {
    notice(`${summary(state.changes)} ${generation.optimal ? t("Доведено, що меншими змінами не обійтися.",
      "It is proven that fewer changes are not possible.")
      : t("З більшим часом пошуку змін може бути менше.", "A longer search may need fewer changes.")}`);
  } else if (generation.status === "solved") {
    notice(generation.optimal ? t("Розклад складено. Доведено, що кращого варіанта немає.",
      "The timetable is ready. It is proven that no better one exists.")
      : t("Розклад складено. З більшим часом пошуку можливий кращий варіант.",
        "The timetable is ready. A longer search may find a better one."));
  } else if (generation.status === "cancelled") {
    notice(t("Складання зупинено. Чернетку не змінено.", "Scheduling was stopped. The draft has not changed."));
  } else {
    const title = generation.status === "infeasible" ? t("Скласти розклад неможливо. Чернетку не змінено.",
      "No timetable is possible. The draft has not changed.") : t("Розклад не складено.", "No timetable was made.");
    notice(title, true, generation.messages);
  }
}

function summary({ moved, rooms, added, removed }) {
  const parts = [
    t(`перенесено уроків — ${moved.length}`, `lessons moved — ${moved.length}`),
    t(`змінено лише кабінет — ${rooms.length}`, `only the room changed — ${rooms.length}`),
  ];
  if (added) parts.push(t(`додано — ${added}`, `added — ${added}`));
  if (removed) parts.push(t(`вилучено — ${removed}`, `removed — ${removed}`));
  return `${t("Чернетку оновлено", "The draft has been updated")}: ${parts.join(", ")}.`;
}

// --- Choosing a place -----------------------------------------------------------

async function choose(next) {
  active = next;
  options = null;
  render();
  if (!active || state.generation?.active || active.lesson?.locked) return;
  const query = new URLSearchParams(active.lesson ? { lesson: active.lesson.id } : {
    workload: active.item.workload, alternate: active.item.alternate, length: active.item.length,
  });
  if (active.week !== undefined && active.week !== null) query.set("week", active.week);
  if (active.room) query.set("room", active.room);
  const number = ++request;
  try {
    const answer = await call(`${root.dataset.options}?${query}`);
    if (number !== request || active !== next) return;
    options = answer;
    render();
  } catch (error) {
    if (number !== request) return;
    active = null;
    await refresh().catch(() => {});
    notice(error.message, true);
  }
}

function putAt(day, period) {
  const { lesson, item, room } = active;
  const place = { day, period, week: options?.week ?? active.week ?? null, room: room ?? null };
  change(lesson ? { action: "move", lesson: lesson.id, ...place }
    : { action: "place", workload: item.workload, alternate: item.alternate, length: item.length, ...place });
}

function same(a, b) {
  return a && b && a.workload === b.workload && a.alternate === b.alternate && a.length === b.length;
}

// --- Drawing --------------------------------------------------------------------

function render() {
  renderToolbar();
  renderGrid();
  renderDetails();
  renderUnplaced();
  renderChanges();
  renderChecks();
}

function renderToolbar() {
  const { generation, lessons, total, undo } = state;
  const running = Boolean(generation?.active);
  let text = t(`Розставлено уроків: ${lessons.length} з ${total}`, `Lessons placed: ${lessons.length} of ${total}`);
  if (running) {
    const waited = (Date.now() - new Date(generation.created)) / 1000;
    if (generation.status === "running") {
      const spent = Math.round((Date.now() - new Date(generation.started)) / 1000);
      text = t(`Складаємо розклад: ${spent} с, ліміт пошуку ${generation.seconds} с`,
        `Scheduling: ${spent} s, search limit ${generation.seconds} s`);
    } else {
      text = waited > 15
        ? t("Очікуємо на обробник розрахунків. Якщо це триває довго, перевірте, чи його запущено.",
          "Waiting for the scheduling worker. If this takes long, check that it is running.")
        : t("Складання розкладу в черзі", "Scheduling is queued");
    }
  }
  byId("progress").textContent = text;
  byId("generate").hidden = running;
  byId("generate").disabled = !total;
  byId("repair").hidden = running;
  byId("repair").disabled = !total || !lessons.length;
  byId("cancel").hidden = !running;
  byId("undo").disabled = running || !undo;
  byId("undo").title = undo ?? "";
  byId("clear").disabled = running || !lessons.some((x) => !x.locked);
  byId("publish").disabled = running || !state.publishable;
  byId("publish").title = state.publishable ? "" : t("Спочатку розставте всі уроки й усуньте порушення",
    "First place all lessons and fix the violations");
}

function lessonNode(lesson) {
  const node = fillLesson(element("button"), lesson, directory.view);
  node.type = "button";
  node.setAttribute("aria-pressed", String(active?.lesson?.id === lesson.id));
  if (options?.moving.includes(lesson.id)) node.classList.add("moving");
  if (lesson.locked) node.append(element("span", t("🔒 закріплено", "🔒 locked"), "tag"));
  const isHere = ({ workload, after }) => workload === lesson.workload && after.day === lesson.day
    && after.period === lesson.period && after.week === lesson.week;
  if (state.changes?.moved.some(isHere)) node.append(element("span", t("перенесено", "moved"), "tag"));
  else if (state.changes?.rooms.some(isHere)) node.append(element("span", t("інший кабінет", "other room"), "tag"));
  node.draggable = !lesson.locked && !state.generation?.active;
  node.addEventListener("dragstart", (event) => {
    event.dataTransfer.setData("text/plain", lesson.subject);
    event.dataTransfer.effectAllowed = "move";
    // Redrawing the dragged element at once would cancel the drag.
    setTimeout(() => choose({ lesson, dragging: true }));
  });
  node.addEventListener("click", () => {
    choose(active?.lesson?.id === lesson.id ? null : { lesson }).then(() => {});
    byId("grid").querySelector('.lesson[aria-pressed="true"]')?.focus();
  });
  return node;
}

function renderGrid() {
  const { view, name } = directory;
  byId("schedule-title").textContent = name ? displayName(view, name) : t("Немає даних", "No data");
  const subject = active?.lesson ?? active?.item;
  byId("hint").textContent = !options ? "" : t(`${subject.subject}, ${audience(subject)}: зелені комірки доступні`,
    `${subject.subject}, ${audience(subject)}: green cells are available`);
  // While dragging, cells are only recoloured: replacing the dragged node would end the drag.
  if (active?.dragging && byId("grid").firstChild) {
    for (const cell of byId("grid").querySelectorAll("td")) paint(cell, cell.dataset.slot);
    return;
  }
  const lessons = state.lessons.filter((lesson) => lesson[view] === name);
  byId("grid").replaceChildren(weekTable(state, lessons, (cell, here, day, period) => {
    const slot = `${day}-${period}`;
    cell.dataset.slot = slot;
    cell.append(...here.map(lessonNode));
    paint(cell, slot);
    const option = options?.slots[slot];
    if (option && !here.some((x) => options.moving.includes(x.id))) {
      const button = element("button", option.room ? t(`Сюди · ${option.room}`,
        `Here · ${option.room}`) : option.reason, "target" + (option.room ? "" : " no"));
      button.type = "button";
      if (option.room) button.addEventListener("click", () => putAt(day, period));
      else button.addEventListener("click", () => notice(option.reason, true));
      cell.append(button);
    } else if (!here.length) {
      cell.classList.add("free-cell");
      cell.append("—");
    }
    cell.addEventListener("dragover", (event) => {
      if (!active) return;
      event.preventDefault();
      cell.classList.add("over");
    });
    cell.addEventListener("dragleave", () => cell.classList.remove("over"));
    cell.addEventListener("drop", (event) => {
      if (!active) return;
      event.preventDefault();
      const answer = options?.slots[slot];
      if (answer?.reason) {
        active = options = null;
        render();
        notice(answer.reason, true);
      } else {
        putAt(day, period);
      }
    });
  }));
}

function paint(cell, slot) {
  const option = options?.slots[slot];
  cell.classList.toggle("can", Boolean(option?.room));
  cell.classList.toggle("cannot", Boolean(option?.reason));
  cell.title = option?.reason ?? "";
}

function selectField(label, value, choices, onChange) {
  const field = element("div", undefined, "field");
  const caption = element("label", label);
  const select = element("select");
  caption.htmlFor = select.id = "choice-" + label;
  for (const [key, text] of choices) select.append(new Option(text, key, false, String(key) === String(value ?? "")));
  select.addEventListener("change", () => onChange(select.value));
  field.append(caption, select);
  return field;
}

function action(label, handler) {
  const button = element("button", label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function renderDetails() {
  const panel = byId("detail");
  panel.replaceChildren();
  if (!active) {
    panel.append(element("p", t("Виберіть урок у сітці або в списку нерозставлених. Урок можна перетягнути або натиснути доступну комірку.",
      "Choose a lesson in the grid or in the list of unplaced ones. Drag it, or click an available cell."), "detail-hint"));
    return;
  }
  const { lesson, item } = active;
  const subject = lesson ?? item;
  const fields = [[t("Клас", "Class"), audience(subject)], [t("Учитель", "Teacher"), subject.teacher]];
  if (lesson) {
    fields.unshift([t("Час",
      "Time"), `${state.days[lesson.day]}, ${t(`${lesson.period + 1} урок`,
      `lesson ${lesson.period + 1}`)}, ${state.bells[lesson.period]}`]);
    fields.push([t("Кабінет", "Room"), lesson.room ?? t("не призначено", "not assigned")]);
  }
  const list = element("dl");
  for (const [label, value] of fields) {
    const row = element("div");
    row.append(element("dt", label), element("dd", value));
    list.append(row);
  }
  panel.append(element("strong", subject.subject + (item?.length === 2 ? t(" · пара",
    " · double") : ""), "detail-subject"), list);
  if (state.generation?.active) return;

  const buttons = element("div", undefined, "buttons");
  if (!lesson?.locked) {
    const again = (part) => choose({ lesson, item, week: active.week, room: active.room, ...part });
    if (lesson ? lesson.week !== null : item.alternate) {
      const week = active.week ?? lesson?.week ?? 0;
      panel.append(selectField(t("Тиждень",
        "Week"), week, WEEKS.map((text, index) => [index, text]), (value) => again({ week: Number(value) })));
    }
    const rooms = state.suitable[subject.workload].map((room) => [room, room]);
    panel.append(selectField(t("Перенести в кабінет",
      "Move to room"), active.room, [["", t("вибрати автоматично",
      "choose automatically")], ...rooms], (value) => again({ room: value })));
    const here = lesson && options?.slots[`${lesson.day}-${lesson.period}`];
    const changed = lesson && ((active.room && active.room !== lesson.room) || (options && options.week !== lesson.week));
    if (changed && here?.room && options.moving[0] === lesson.id) {
      buttons.append(action(t("Змінити без перенесення", "Change without moving"), () => putAt(lesson.day, lesson.period)));
    } else if (changed && here?.reason) {
      panel.append(element("p", here.reason, "muted"));
    }
  }
  if (lesson) {
    buttons.append(action(lesson.locked ? t("Зняти закріплення", "Unlock") : t("Закріпити", "Lock"), () =>
      change({ action: "lock", lesson: lesson.id, locked: !lesson.locked })));
    if (!lesson.locked) buttons.append(action(t("Прибрати із сітки",
      "Take off the grid"), () => change({ action: "remove", lesson: lesson.id })));
  }
  panel.append(buttons);
}

function renderUnplaced() {
  const { view, name } = directory;
  const mine = (item) => view === "room" ? state.suitable[item.workload].includes(name) : item[view] === name;
  const items = state.unplaced.filter(mine);
  const count = (list) => list.reduce((sum, item) => sum + item.count * item.length, 0);
  byId("unplaced-count").textContent = `· ${count(items)} ${t("з", "of")} ${count(state.unplaced)}`;
  const nodes = items.map((item) => {
    const node = fillLesson(element("button"), { ...item, room: "" }, view === "class" ? "teacher" : "room");
    node.type = "button";
    node.querySelector(".lesson-meta").textContent = `${audience(item)} · ${item.teacher}`;
    const notes = [item.length === 2 && t("пара",
      "double"), item.alternate && t("через тиждень",
      "every other week"), item.count > 1 && `× ${item.count}`].filter(Boolean);
    if (notes.length) node.append(element("span", notes.join(" · "), "tag"));
    node.setAttribute("aria-pressed", String(same(active?.item, item)));
    node.draggable = !state.generation?.active;
    node.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/plain", item.subject);
      setTimeout(() => choose({ item, dragging: true }));
    });
    node.addEventListener("click", () => choose(same(active?.item, item) ? null : { item }));
    return node;
  });
  // Keep the dragged node in the document until the drag ends.
  if (active?.dragging && active.item) return;
  byId("unplaced").replaceChildren(...nodes);
  if (!nodes.length) {
    byId("unplaced").append(element("p", state.unplaced.length ? t("У цьому перегляді все розставлено.",
      "Everything in this view is placed.") : t("Усі уроки розставлено.", "All lessons are placed."), "detail-hint"));
  }
}

function renderChanges() {
  const { changes } = state;
  byId("changes-panel").hidden = !changes;
  if (!changes) return;
  const time = (x) => `${state.days[x.day]}, ${t(`${x.period + 1} урок`,
    `lesson ${x.period + 1}`)}${x.week === null ? "" : ` (${WEEKS[x.week]})`}`;
  const items = [
    ...changes.moved.map((x) => [x, `${time(x.before)} → ${time(x.after)}`]),
    ...changes.rooms.map((x) => [x, `${time(x.after)}: ${t("кабінет", "room")} ${x.before.room} → ${x.after.room}`]),
  ];
  const list = element("ul");
  for (const [x, text] of items) {
    const item = element("li");
    const button = element("button", `${audience(x)}, ${x.subject}`, "link");
    button.type = "button";
    button.addEventListener("click", () => directory.show("class", x.class));
    item.append(button, element("span", `${x.teacher} · ${text}`));
    list.append(item);
  }
  byId("changes").replaceChildren(element("p", summary(changes), "detail-hint"), list);
}

function renderChecks() {
  const { problems, quality } = state;
  const panel = byId("checks");
  panel.replaceChildren();
  if (problems.length) {
    const list = element("ul");
    list.append(...problems.map((text) => element("li", text)));
    panel.append(element("strong", t(`Порушення: ${problems.length}`, `Violations: ${problems.length}`)), list);
  } else {
    panel.append(element("p", t("Порушень немає.", "No violations."), "ok"));
  }
  const names = {
    class_gaps: t("Вікна класів",
      "Gaps of classes"), late_starts: t("Пізні початки в класів",
      "Late starts of classes"), teacher_gaps: t("Вікна вчителів",
      "Gaps of teachers"), crowded_days: t("Нерівномірні дні", "Uneven days"),
    undesired_hours: t("Небажані години",
      "Undesired hours"), other_rooms: t("Не в бажаному кабінеті", "Not in the preferred room"),
  };
  const list = element("dl");
  for (const [key, label] of Object.entries(names)) {
    const row = element("div");
    row.append(element("dt", label), element("dd", quality[key]));
    list.append(row);
  }
  panel.append(list);
}

// --- Start ----------------------------------------------------------------------

document.addEventListener("dragend", () => {
  if (!active?.dragging) return;
  active = options = null;
  request++;
  render();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && active) choose(null);
});
byId("generate").addEventListener("click", () => {
  const loose = state.lessons.filter((x) => !x.locked).length;
  if (loose && !confirm(t("Усі незакріплені уроки буде розставлено заново. Попередній варіант можна буде повернути. Продовжити?",
    "All lessons that are not locked will be placed anew. You will be able to go back to the previous version. Continue?"))) return;
  change({ action: "generate", seconds: Number(byId("seconds").value) });
});
byId("repair").addEventListener("click", () =>
  change({ action: "generate", keep: true, seconds: Number(byId("seconds").value) }));
byId("cancel").addEventListener("click", () => change({ action: "cancel" }));
byId("undo").addEventListener("click", () => change({ action: "undo" }));
byId("clear").addEventListener("click", () => {
  if (confirm(t("Прибрати із сітки всі незакріплені уроки? Цю дію можна скасувати.",
    "Take all lessons that are not locked off the grid? This can be undone."))) change({ action: "clear" });
});
byId("publish").addEventListener("click", async () => {
  if (!confirm(t("Опублікувати чернетку? Її одразу побачать учителі, а за відкритого доступу — також учні й батьки.",
    "Publish the draft? Teachers will see it at once, and so will pupils and parents if public access is on."))) return;
  await change({ action: "publish" });
  if (byId("notice").hidden) notice(t("Розклад опубліковано.", "The timetable has been published."));
});

refresh().catch((error) => notice(error.message, true));
