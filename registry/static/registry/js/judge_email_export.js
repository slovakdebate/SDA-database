(function () {
  const gettext = window.gettext || ((s) => s);
  const interpolate = window.interpolate || ((fmt, obj, named) => fmt.replace(/%\(\w+\)s/g, (m) => obj[m.slice(2, -2)]));
  const trigger = document.querySelector("[data-email-export-open]");
  const dialog = document.querySelector("#email-export-dialog");
  if (!trigger || !dialog || typeof dialog.showModal !== "function") return;

  const find = (name) => dialog.querySelector(`[data-email-export-${name}]`);
  const options = find("options");
  const status = options.elements.active;
  const separator = options.elements.separator;
  const additional = options.elements.include_additional;
  const useQuery = options.elements.use_query;
  const preview = dialog.querySelector("#email-export-preview");
  const feedback = find("feedback");
  const result = find("result");
  const message = find("status");
  const retry = find("retry");
  const actions = ["copy", "txt", "csv", "select"].map(find);
  const storageKey = "registry-email-export-separator";
  let snapshot = null;
  let controller = null;
  let revision = 0;
  let copying = false;

  try {
    const saved = window.localStorage.getItem(storageKey);
    if (saved === "," || saved === ";") separator.value = saved;
  } catch (_) {
    // The export also works when browser storage is unavailable.
  }

  function updateActions() {
    actions.forEach((button) => { button.disabled = !snapshot?.email_count; });
    find("copy").disabled = !snapshot?.email_count || copying;
  }

  function recipientText() {
    return snapshot ? snapshot.emails.join(`${separator.value} `) : "";
  }

  function updatePreview() {
    preview.value = recipientText();
    feedback.textContent = "";
    updateActions();
  }

  function updateSummary() {
    const scope = status.selectedOptions[0].textContent;
    const addresses = additional.checked ? gettext("vrátane ďalších emailov") : gettext("iba primárne emaily");
    const search = useQuery?.checked ? ` · ${interpolate(gettext("vyhľadávanie „%(query)s“"), {query: useQuery.value}, true)}` : "";
    find("summary").textContent = `${scope} · ${addresses}${search}`;
  }

  function showIssues(data) {
    const details = find("issues");
    const list = find("issues-list");
    list.replaceChildren();
    details.open = false;
    details.hidden = data.issues.length === 0;
    find("issues-summary").textContent = interpolate(gettext("Vynechané položky · bez použiteľnej adresy: %(missing)s · neplatné adresy: %(invalid)s · duplicity: %(duplicates)s"), {
      missing: data.missing_profile_count,
      invalid: data.invalid_email_count,
      duplicates: data.duplicate_email_count,
    }, true);
    for (const issue of data.issues) {
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = issue.profile_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = issue.name;
      link.setAttribute("aria-label", interpolate(gettext("%(name)s – otvoriť profil v novej karte"), {name: issue.name}, true));
      row.append(link);
      const reasons = [];
      if (issue.missing_email) reasons.push(gettext("bez použiteľnej adresy"));
      if (issue.invalid_emails.length) reasons.push(interpolate(gettext("neplatné adresy: %(emails)s"), {emails: issue.invalid_emails.join(", ")}, true));
      if (issue.duplicate_count) reasons.push(interpolate(gettext("odstránené duplicity: %(count)s"), {count: issue.duplicate_count}, true));
      row.append(document.createTextNode(` — ${reasons.join(" · ")}`));
      list.append(row);
    }
  }

  async function loadSnapshot() {
    const requestRevision = ++revision;
    controller?.abort();
    controller = new AbortController();
    snapshot = null;
    copying = false;
    updatePreview();
    updateSummary();
    find("profiles").textContent = "–";
    find("emails").textContent = "–";
    find("issues").hidden = true;
    find("issues-list").replaceChildren();
    retry.hidden = true;
    message.textContent = gettext("Načítavam príjemcov zo všetkých stránok…");
    result.setAttribute("aria-busy", "true");
    const url = new URL(dialog.dataset.endpoint, window.location.origin);
    url.searchParams.set("active", status.value);
    url.searchParams.set("include_additional", additional.checked ? "1" : "0");
    if (useQuery?.checked) url.searchParams.set("q", useQuery.value);

    try {
      const response = await fetch(url, {
        signal: controller.signal,
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok || response.redirected) throw new Error("Export request failed");
      const data = await response.json();
      if (requestRevision !== revision || !dialog.open) return;
      snapshot = data;
      find("profiles").textContent = data.profile_count.toLocaleString("sk-SK");
      find("emails").textContent = data.email_count.toLocaleString("sk-SK");
      message.textContent = data.email_count
        ? gettext("Zahrnuté sú všetky zodpovedajúce profily naprieč stránkami.")
        : data.profile_count
          ? (additional.checked
            ? gettext("Vybrané profily nemajú použiteľnú adresu. Skontroluj vynechané položky.")
            : gettext("Vybrané profily nemajú použiteľnú adresu. Skontroluj vynechané položky alebo zahrň aj ďalšie emaily."))
          : gettext("Tomuto výberu nezodpovedá žiadny profil. Zmeň stav alebo vypni vyhľadávanie.");
      showIssues(data);
      updatePreview();
    } catch (error) {
      if (requestRevision !== revision || error.name === "AbortError" || !dialog.open) return;
      message.textContent = gettext("Emaily sa nepodarilo načítať. Skús to znova; ak problém pretrváva, obnov stránku a over prihlásenie.");
      retry.hidden = false;
    } finally {
      if (requestRevision === revision) result.setAttribute("aria-busy", "false");
    }
  }

  function selectPreview() {
    preview.focus();
    preview.select();
  }

  async function copyRecipients() {
    if (!snapshot?.email_count || copying) return;
    const copiedSnapshot = snapshot;
    const copiedSeparator = separator.value;
    copying = true;
    updateActions();
    try {
      await navigator.clipboard.writeText(recipientText());
      if (snapshot === copiedSnapshot && separator.value === copiedSeparator && dialog.open) {
        const count = copiedSnapshot.email_count;
        feedback.textContent = count === 1
          ? gettext("Skopírovaná 1 adresa.")
          : count <= 4 ? interpolate(gettext("Skopírované %(count)s adresy."), {count}, true) : interpolate(gettext("Skopírovaných %(count)s adries."), {count}, true);
      }
    } catch (_) {
      if (snapshot === copiedSnapshot && dialog.open) {
        selectPreview();
        feedback.textContent = gettext("Automatické kopírovanie nie je dostupné. Adresy sú označené; skopíruj ich pomocou Ctrl+C alebo ⌘C, na mobile podrž označený text.");
      }
    } finally {
      copying = false;
      updateActions();
    }
  }

  function download(format) {
    if (!snapshot?.email_count) return;
    // CSV quoting also handles valid quoted email local parts containing commas.
    const csvCell = (email) => `"${email.replaceAll('"', '""')}"`;
    const contents = format === "csv"
      ? `\uFEFFemail\r\n${snapshot.emails.map(csvCell).join("\r\n")}\r\n`
      : recipientText();
    const blob = new Blob([contents], {
      type: format === "csv" ? "text/csv;charset=utf-8" : "text/plain;charset=utf-8",
    });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `${snapshot.filename}.${format}`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }

  trigger.hidden = false;
  trigger.addEventListener("click", () => {
    dialog.showModal();
    loadSnapshot();
  });
  find("close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    ++revision;
    controller?.abort();
    snapshot = null;
    updatePreview();
    find("issues-list").replaceChildren();
    result.setAttribute("aria-busy", "false");
    trigger.focus();
  });
  options.addEventListener("submit", (event) => event.preventDefault());
  options.addEventListener("change", (event) => {
    if (event.target === separator) {
      try { window.localStorage.setItem(storageKey, separator.value); } catch (_) { /* Optional preference. */ }
      updatePreview();
    } else {
      loadSnapshot();
    }
  });
  retry.addEventListener("click", loadSnapshot);
  find("select").addEventListener("click", selectPreview);
  find("copy").addEventListener("click", copyRecipients);
  find("txt").addEventListener("click", () => download("txt"));
  find("csv").addEventListener("click", () => download("csv"));
})();
