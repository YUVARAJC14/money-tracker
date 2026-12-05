// Small, dependency-free enhancements. The app still works without this file.
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const fmt = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// 1) Count-up animation for money figures (the server already printed the final text)
function countUp(el) {
  const target = parseFloat(el.dataset.count);
  const finalText = el.textContent;
  if (Number.isNaN(target) || reduce) return;
  const start = performance.now();
  const duration = 900;
  const ease = (t) => (t === 1 ? 1 : 1 - Math.pow(2, -10 * t));
  function frame(now) {
    const t = Math.min((now - start) / duration, 1);
    el.textContent = fmt.format(target * ease(t));
    if (t < 1) requestAnimationFrame(frame);
    else el.textContent = finalText;
  }
  requestAnimationFrame(frame);
}
document.querySelectorAll("[data-count]").forEach(countUp);

// 2) Date button opens the native picker
document.querySelectorAll(".datebtn input").forEach((i) =>
  i.addEventListener("click", () => i.showPicker && i.showPicker())
);

// 3) Slide-out animation before a delete is submitted (soft delete, so Undo is available)
document.querySelectorAll("form[data-delete]").forEach((form) => {
  form.addEventListener("submit", (e) => {
    const row = form.closest(".entry");
    if (!row || reduce) return;
    e.preventDefault();
    row.classList.add("removing");
    setTimeout(() => form.submit(), 260);
  });
});

// 4) Add-entry bottom sheet
const sheet = document.getElementById("sheet");
const backdrop = document.getElementById("backdrop");
if (sheet) {
  const form = sheet.querySelector("form");
  const KEY = "mt:last";

  const remember = () => {
    try {
      const d = new FormData(form);
      localStorage.setItem(KEY, JSON.stringify({
        direction: d.get("direction"),
        account: d.get("account") === "__other__" ? null : d.get("account"),
      }));
    } catch (_) {}
  };
  const restore = () => {
    try {
      const last = JSON.parse(localStorage.getItem(KEY) || "null");
      if (!last) return;
      const radio = (name, value) => {
        const el = form.querySelector(`input[name="${name}"][value="${value}"]`);
        if (el) el.checked = true;
      };
      radio("direction", last.direction);
      const acc = form.querySelector('select[name="account"]');
      if (acc && [...acc.options].some((o) => o.value === last.account)) acc.value = last.account;
    } catch (_) {}
  };

  const open = () => {
    sheet.inert = false;
    sheet.classList.add("open");
    backdrop.classList.add("open");
    document.body.classList.add("noscroll");
    setTimeout(() => form.querySelector('[name="amount"]').focus(), 320);
  };
  const close = () => {
    sheet.classList.remove("open");
    backdrop.classList.remove("open");
    document.body.classList.remove("noscroll");
    sheet.inert = true;
  };

  restore();

  // "Other..." account: reveal a box to type the account or app name
  const accountSel = form.querySelector('select[name="account"]');
  const accountOther = form.querySelector('[name="account_other"]');
  const syncOther = () => {
    const on = accountSel.value === "__other__";
    accountOther.hidden = !on;
    accountOther.required = on;
    if (on) accountOther.focus();
  };
  accountSel.addEventListener("change", syncOther);

  // one-line explanation under the type switch
  const hints = {
    out: "Sent: money you sent to someone by UPI or bank.",
    spent: "Spent: real cash you spent for yourself.",
    in: "Received: money that came to you.",
    none: "Paid for me: someone else paid, so your balance does not change.",
  };
  const hint = document.getElementById("type-hint");
  form.querySelectorAll('input[name="direction"]').forEach((r) =>
    r.addEventListener("change", () => { if (hint) hint.textContent = hints[r.value]; })
  );
  const checked = form.querySelector('input[name="direction"]:checked');
  if (hint && checked) hint.textContent = hints[checked.value];

  document.querySelectorAll("[data-fab]").forEach((a) =>
    a.addEventListener("click", (e) => { e.preventDefault(); open(); })
  );
  backdrop.addEventListener("click", close);
  sheet.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", close));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  form.addEventListener("submit", remember);

  // quick person chips
  sheet.querySelectorAll("[data-person]").forEach((b) =>
    b.addEventListener("click", () => {
      form.querySelector('[name="person"]').value = b.dataset.person;
      form.querySelector('[name="note"]').focus();
    })
  );

  const params = new URLSearchParams(location.search);
  if (params.get("add") === "1" || location.hash === "#add") {
    history.replaceState(null, "", location.pathname);
    open();
  }
}

// 5) Confirm before anything permanent (empty trash, delete forever)
document.querySelectorAll("form[data-confirm]").forEach((form) =>
  form.addEventListener("submit", (e) => { if (!confirm(form.dataset.confirm)) e.preventDefault(); })
);

// 6) "Install app" button: Chrome tells us when installing is possible
let installEvent = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installEvent = e;
  document.querySelectorAll("[data-install]").forEach((b) => (b.hidden = false));
});
document.querySelectorAll("[data-install]").forEach((b) =>
  b.addEventListener("click", async () => {
    if (!installEvent) return;
    installEvent.prompt();
    await installEvent.userChoice;
    installEvent = null;
    b.hidden = true;
  })
);
window.addEventListener("appinstalled", () =>
  document.querySelectorAll("[data-install]").forEach((b) => (b.hidden = true))
);
document.querySelector(".day-chip.on")?.scrollIntoView({ inline: "center", block: "nearest" });
