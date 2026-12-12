"use strict";
const plan = document.body.dataset.plan;
const manifest = JSON.parse(document.getElementById("manifest").textContent);
const controls = [
  ...document.querySelectorAll(
    "main input:not(:disabled),main select,main textarea",
  ),
];
const results = controls.filter((el) => el.tagName === "SELECT");
const notice = document.getElementById("notice");
const storageKey = "loome:worksheet:" + plan;
function update() {
  const count = results.filter((el) => el.value).length;
  const failed = results.filter((el) => el.value === "Fail").length;
  document.getElementById("progress").textContent =
    count + " / " + results.length + " recorded · " + failed + " failed";
  for (const el of results)
    el.closest("tr").classList.toggle("fail", el.value === "Fail");
}
function fields() {
  return controls.map((el) => ({
    name: el.getAttribute("aria-label"),
    value: el.type === "checkbox" ? el.checked : el.value,
  }));
}
function record() {
  const checks = manifest.checks.map((check, i) => {
    const row = results[i].closest("tr");
    return {
      ...check,
      result: results[i].value,
      measurement: row.querySelector("input").value,
      notes: row.querySelector("textarea").value,
    };
  });
  return { version: 1, plan, ...manifest, checks, fields: fields() };
}
function restore(data) {
  if (
    data?.version !== 1 ||
    data.plan !== plan ||
    !Array.isArray(data.fields) ||
    data.fields.length !== controls.length ||
    !controls.every((el, i) => {
      const field = data.fields[i];
      if (field?.name !== el.getAttribute("aria-label")) return false;
      if (el.type === "checkbox") return typeof field.value === "boolean";
      return (
        typeof field.value === "string" &&
        (el.tagName !== "SELECT" ||
          [...el.options].some((o) => o.value === field.value))
      );
    })
  )
    throw new Error("Record does not match this worksheet.");
  controls.forEach((el, i) => {
    el[el.type === "checkbox" ? "checked" : "value"] = data.fields[i].value;
  });
  update();
}
function save() {
  update();
  try {
    localStorage.setItem(
      storageKey,
      JSON.stringify({ version: 1, plan, fields: fields() }),
    );
  } catch {
    notice.textContent =
      "Browser storage unavailable. Export a record before closing.";
  }
}
try {
  const previous = localStorage.getItem(storageKey);
  if (previous) restore(JSON.parse(previous));
} catch {
  notice.textContent =
    "Could not read local progress. Import or export a record to keep your work.";
}
update();
document.querySelector("main").addEventListener("input", save);
document.getElementById("save").onclick = () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(record(), null, 2)], { type: "application/json" }),
  );
  link.download = "loome-" + plan + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};
const file = document.getElementById("file");
document.getElementById("load").onclick = () => file.click();
file.onchange = async () => {
  const selected = file.files[0];
  file.value = "";
  if (!selected) return;
  try {
    const data = JSON.parse(await selected.text());
    if (!confirm("Replace the current worksheet entries with this record?"))
      return;
    restore(data);
    notice.textContent = "Record imported.";
    save();
  } catch {
    notice.textContent =
      "Invalid file or different worksheet. Current entries kept.";
  }
};
document.getElementById("print").onclick = () => window.print();
window.addEventListener("beforeprint", () => {
  for (const el of controls) {
    if (el.type === "checkbox") continue;
    const span = document.createElement("span");
    span.className = "printval";
    span.textContent = el.value;
    el.hidden = true;
    el.after(span);
  }
});
window.addEventListener("afterprint", () => {
  document.querySelectorAll(".printval").forEach((el) => el.remove());
  controls.forEach((el) => (el.hidden = false));
});
