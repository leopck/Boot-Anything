// The hardware report page from pc_report.py. It works without this file; this adds printing and shows a ticked choice at once.

const form = document.getElementById("choices");
const print = document.getElementById("print");

if (form && print) {
  print.hidden = false;
  print.addEventListener("click", () => window.print());
  for (const id of ["serials", "memory-test"]) document.getElementById(id).addEventListener("change", () => form.submit());
}
