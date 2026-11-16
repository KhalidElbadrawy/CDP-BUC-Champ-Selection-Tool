/* Invite button: creates the nominee's personal link on the server, then opens a new Outlook message
   (mailto:) addressed to them, with their name and link. The Change Lead checks it and presses Send.
   A dialog offers the same message again, in the other language, in Outlook on the web, or to copy.
   Without JavaScript the button posts normally and the server shows the same choices on a page. */
(function () {
  "use strict";
  const dlg = document.getElementById("invite-dialog");
  if (!dlg || typeof dlg.showModal !== "function") return;  // the form then posts normally
  const $ = (k) => dlg.querySelector(`[data-f="${k}"]`);
  const text = dlg.querySelector("textarea");
  const dateNote = $("copy").closest(".actions").nextElementSibling;
  const dateTpl = dateNote.textContent;
  let data = null, lang = "en";

  function show(l) {
    lang = l;
    const d = data.drafts[l], other = l === "ar" ? "en" : "ar";
    $("lead").textContent = $("lead").dataset.tpl.replace("{name}", data.name);
    $("noemail").hidden = Boolean(data.to);
    $("mailto").href = d.mailto;
    $("web").href = d.web;
    $("other").href = data.drafts[other].mailto;
    $("other").textContent = $("other").dataset[other === "ar" ? "labelAr" : "labelEn"];
    text.value = d.subject + "\n\n" + d.body;
    text.dir = l === "ar" ? "rtl" : "ltr";
    dateNote.textContent = dateTpl.replace("__DATE__", data.expires);
  }

  // the link itself opens Outlook in the other language; the dialog follows it
  $("other").addEventListener("click", () => show(lang === "ar" ? "en" : "ar"));
  $("copy").addEventListener("click", (e) => {
    const b = e.currentTarget, label = b.textContent;
    const done = () => { b.textContent = b.dataset.copied; setTimeout(() => { b.textContent = label; }, 1800); };
    if (navigator.clipboard) navigator.clipboard.writeText(text.value).then(done, () => { text.select(); });
    else { text.select(); document.execCommand("copy"); done(); }
  });
  // the page shows the nominee's new status once the dialog is closed
  dlg.addEventListener("close", () => { if (data) location.reload(); });

  function fail(message) {
    const main = document.getElementById("main");
    main.querySelectorAll(".flash.invite-err").forEach((n) => n.remove());
    const box = document.createElement("div");
    box.className = "flash err invite-err";
    box.setAttribute("role", "alert");
    box.textContent = message;
    main.prepend(box);
    box.scrollIntoView({ block: "center" });
  }

  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!form.matches || !form.matches("form.invite-form")) return;
    e.preventDefault();
    const btn = form.querySelector("button");
    btn.disabled = true;
    try {
      const r = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin",
                                           headers: { Accept: "application/json" } });
      const d = await r.json().catch(() => ({ error: r.statusText }));
      if (!r.ok) { fail(d.error || r.statusText); return; }
      data = d;
      show(d.first);
      window.location.href = d.drafts[d.first].mailto;  // opens the new message in Outlook
      dlg.showModal();
    } catch (err) {
      fail(String(err));
    } finally {
      btn.disabled = false;
    }
  });
})();
