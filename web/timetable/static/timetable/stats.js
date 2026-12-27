document.getElementById("print")?.addEventListener("click", () => window.print());
document.getElementById("jump")?.addEventListener("change", (event) => location.assign(event.target.value));

const find = document.getElementById("find");
find?.addEventListener("input", () => {
  const wanted = find.value.trim().toLocaleLowerCase("uk");
  for (const row of document.querySelectorAll(".stats tbody tr")) {
    row.hidden = !row.cells[0].textContent.toLocaleLowerCase("uk").includes(wanted);
  }
});
