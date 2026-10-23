(function () {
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
    const addresses = additional.checked ? "vrátane ďalších emailov" : "iba primárne emaily";
    const search = useQuery?.checked ? ` · vyhľadávanie „${useQuery.value}“` : "";
    find("summary").textContent = `${scope} · ${addresses}${search}`;
  }

  function showIssues(data) {
    const details = find("issues");
    const list = find("issues-list");
    list.replaceChildren();
    details.open = false;
    details.hidden = data.issues.length === 0;
    find("issues-summary").textContent = `Vynechané položky · bez použiteľnej adresy: ${data.missing_profile_count} · neplatné adresy: ${data.invalid_email_count} · duplicity: ${data.duplicate_email_count}`;
    for (const issue of data.issues) {
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = issue.profile_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = issue.name;
      link.setAttribute("aria-label", `${issue.name} – otvoriť profil v novej karte`);
      row.append(link);
      const reasons = [];
      if (issue.missing_email) reasons.push("bez použiteľnej adresy");
      if (issue.invalid_emails.length) reasons.push(`neplatné adresy: ${issue.invalid_emails.join(", ")}`);
      if (issue.duplicate_count) reasons.push(`odstránené duplicity: ${issue.duplicate_count}`);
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
    message.textContent = "Načítavam príjemcov zo všetkých stránok…";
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
        ? "Zahrnuté sú všetky zodpovedajúce profily naprieč stránkami."
        : data.profile_count
          ? `Vybrané profily nemajú použiteľnú adresu. Skontroluj vynechané položky${additional.checked ? "." : " alebo zahrň aj ďalšie emaily."}`
          : "Tomuto výberu nezodpovedá žiadny profil. Zmeň stav alebo vypni vyhľadávanie.";
      showIssues(data);
      updatePreview();
    } catch (error) {
      if (requestRevision !== revision || error.name === "AbortError" || !dialog.open) return;
      message.textContent = "Emaily sa nepodarilo načítať. Skús to znova; ak problém pretrváva, obnov stránku a over prihlásenie.";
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
          ? "Skopírovaná 1 adresa."
          : count <= 4 ? `Skopírované ${count} adresy.` : `Skopírovaných ${count} adries.`;
      }
    } catch (_) {
      if (snapshot === copiedSnapshot && dialog.open) {
        selectPreview();
        feedback.textContent = "Automatické kopírovanie nie je dostupné. Adresy sú označené; skopíruj ich pomocou Ctrl+C alebo ⌘C, na mobile podrž označený text.";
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
