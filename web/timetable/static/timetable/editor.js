import { Directory, WEEKS, audience, byId, displayName, element, fillLesson, weekTable } from "./common.js";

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
    throw new Error("Немає зв’язку із сервером. Перевірте мережу й спробуйте ще раз.");
  }
  const type = response.headers.get("Content-Type") ?? "";
  const answer = type.includes("json") ? await response.json() : {};
  if (!response.ok) throw new Error(answer.error ?? "Сталася помилка на сервері. Оновіть сторінку.");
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
    notice(`${summary(state.changes)} ${generation.optimal ? "Доведено, що меншими змінами не обійтися."
      : "З більшим часом пошуку змін може бути менше."}`);
  } else if (generation.status === "solved") {
    notice(generation.optimal ? "Розклад складено. Доведено, що кращого варіанта немає."
      : "Розклад складено. З більшим часом пошуку можливий кращий варіант.");
  } else if (generation.status === "cancelled") {
    notice("Складання зупинено. Чернетку не змінено.");
  } else {
    const title = generation.status === "infeasible" ? "Скласти розклад неможливо. Чернетку не змінено." : "Розклад не складено.";
    notice(title, true, generation.messages);
  }
}

function summary({ moved, rooms, added, removed }) {
  const parts = [`перенесено уроків — ${moved.length}`, `змінено лише кабінет — ${rooms.length}`];
  if (added) parts.push(`додано — ${added}`);
  if (removed) parts.push(`вилучено — ${removed}`);
  return `Чернетку оновлено: ${parts.join(", ")}.`;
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
  let text = `Розставлено уроків: ${lessons.length} з ${total}`;
  if (running) {
    const waited = (Date.now() - new Date(generation.created)) / 1000;
    if (generation.status === "running") {
      text = `Складаємо розклад: ${Math.round((Date.now() - new Date(generation.started)) / 1000)} с, ліміт пошуку ${generation.seconds} с`;
    } else {
      text = waited > 15 ? "Очікуємо на обробник розрахунків. Якщо це триває довго, перевірте, чи його запущено." : "Складання розкладу в черзі";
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
  byId("publish").title = state.publishable ? "" : "Спочатку розставте всі уроки й усуньте порушення";
}

function lessonNode(lesson) {
  const node = fillLesson(element("button"), lesson, directory.view);
  node.type = "button";
  node.setAttribute("aria-pressed", String(active?.lesson?.id === lesson.id));
  if (options?.moving.includes(lesson.id)) node.classList.add("moving");
  if (lesson.locked) node.append(element("span", "🔒 закріплено", "tag"));
  const isHere = ({ workload, after }) => workload === lesson.workload && after.day === lesson.day
    && after.period === lesson.period && after.week === lesson.week;
  if (state.changes?.moved.some(isHere)) node.append(element("span", "перенесено", "tag"));
  else if (state.changes?.rooms.some(isHere)) node.append(element("span", "інший кабінет", "tag"));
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
  byId("schedule-title").textContent = name ? displayName(view, name) : "Немає даних";
  const subject = active?.lesson ?? active?.item;
  byId("hint").textContent = !options ? "" : `${subject.subject}, ${audience(subject)}: зелені комірки доступні`;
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
      const button = element("button", option.room ? `Сюди · ${option.room}` : option.reason, "target" + (option.room ? "" : " no"));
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
    panel.append(element("p", "Виберіть урок у сітці або в списку нерозставлених. Урок можна перетягнути або натиснути доступну комірку.", "detail-hint"));
    return;
  }
  const { lesson, item } = active;
  const subject = lesson ?? item;
  const fields = [["Клас", audience(subject)], ["Учитель", subject.teacher]];
  if (lesson) {
    fields.unshift(["Час", `${state.days[lesson.day]}, ${lesson.period + 1} урок, ${state.bells[lesson.period]}`]);
    fields.push(["Кабінет", lesson.room ?? "не призначено"]);
  }
  const list = element("dl");
  for (const [label, value] of fields) {
    const row = element("div");
    row.append(element("dt", label), element("dd", value));
    list.append(row);
  }
  panel.append(element("strong", subject.subject + (item?.length === 2 ? " · пара" : ""), "detail-subject"), list);
  if (state.generation?.active) return;

  const buttons = element("div", undefined, "buttons");
  if (!lesson?.locked) {
    const again = (part) => choose({ lesson, item, week: active.week, room: active.room, ...part });
    if (lesson ? lesson.week !== null : item.alternate) {
      const week = active.week ?? lesson?.week ?? 0;
      panel.append(selectField("Тиждень", week, WEEKS.map((text, index) => [index, text]), (value) => again({ week: Number(value) })));
    }
    const rooms = state.suitable[subject.workload].map((room) => [room, room]);
    panel.append(selectField("Перенести в кабінет", active.room, [["", "вибрати автоматично"], ...rooms], (value) => again({ room: value })));
    const here = lesson && options?.slots[`${lesson.day}-${lesson.period}`];
    const changed = lesson && ((active.room && active.room !== lesson.room) || (options && options.week !== lesson.week));
    if (changed && here?.room && options.moving[0] === lesson.id) {
      buttons.append(action("Змінити без перенесення", () => putAt(lesson.day, lesson.period)));
    } else if (changed && here?.reason) {
      panel.append(element("p", here.reason, "muted"));
    }
  }
  if (lesson) {
    buttons.append(action(lesson.locked ? "Зняти закріплення" : "Закріпити", () =>
      change({ action: "lock", lesson: lesson.id, locked: !lesson.locked })));
    if (!lesson.locked) buttons.append(action("Прибрати із сітки", () => change({ action: "remove", lesson: lesson.id })));
  }
  panel.append(buttons);
}

function renderUnplaced() {
  const { view, name } = directory;
  const mine = (item) => view === "room" ? state.suitable[item.workload].includes(name) : item[view] === name;
  const items = state.unplaced.filter(mine);
  const count = (list) => list.reduce((sum, item) => sum + item.count * item.length, 0);
  byId("unplaced-count").textContent = `· ${count(items)} з ${count(state.unplaced)}`;
  const nodes = items.map((item) => {
    const node = fillLesson(element("button"), { ...item, room: "" }, view === "class" ? "teacher" : "room");
    node.type = "button";
    node.querySelector(".lesson-meta").textContent = `${audience(item)} · ${item.teacher}`;
    const notes = [item.length === 2 && "пара", item.alternate && "через тиждень", item.count > 1 && `× ${item.count}`].filter(Boolean);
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
    byId("unplaced").append(element("p", state.unplaced.length ? "У цьому перегляді все розставлено." : "Усі уроки розставлено.", "detail-hint"));
  }
}

function renderChanges() {
  const { changes } = state;
  byId("changes-panel").hidden = !changes;
  if (!changes) return;
  const time = (x) => `${state.days[x.day]}, ${x.period + 1} урок${x.week === null ? "" : ` (${WEEKS[x.week]})`}`;
  const items = [
    ...changes.moved.map((x) => [x, `${time(x.before)} → ${time(x.after)}`]),
    ...changes.rooms.map((x) => [x, `${time(x.after)}: кабінет ${x.before.room} → ${x.after.room}`]),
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
    panel.append(element("strong", `Порушення: ${problems.length}`), list);
  } else {
    panel.append(element("p", "Порушень немає.", "ok"));
  }
  const names = {
    class_gaps: "Вікна класів", late_starts: "Пізні початки в класів", teacher_gaps: "Вікна вчителів", crowded_days: "Нерівномірні дні",
    undesired_hours: "Небажані години", other_rooms: "Не в бажаному кабінеті",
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
  if (loose && !confirm("Усі незакріплені уроки буде розставлено заново. Попередній варіант можна буде повернути. Продовжити?")) return;
  change({ action: "generate", seconds: Number(byId("seconds").value) });
});
byId("repair").addEventListener("click", () =>
  change({ action: "generate", keep: true, seconds: Number(byId("seconds").value) }));
byId("cancel").addEventListener("click", () => change({ action: "cancel" }));
byId("undo").addEventListener("click", () => change({ action: "undo" }));
byId("clear").addEventListener("click", () => {
  if (confirm("Прибрати із сітки всі незакріплені уроки? Цю дію можна скасувати.")) change({ action: "clear" });
});
byId("publish").addEventListener("click", async () => {
  if (!confirm("Опублікувати чернетку? Її одразу побачать учителі, а за відкритого доступу — також учні й батьки.")) return;
  await change({ action: "publish" });
  if (byId("notice").hidden) notice("Розклад опубліковано.");
});

refresh().catch((error) => notice(error.message, true));
