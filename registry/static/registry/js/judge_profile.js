(function () {
  const panel = document.querySelector("[data-dynamic-panel]");
  const sectionLinks = document.querySelectorAll("[data-section-url]");
  if (!panel || sectionLinks.length === 0) {
    return;
  }

  let activeSection = "";
  let activeUrl = "";

  function setActive(section) {
    sectionLinks.forEach((link) => {
      link.classList.toggle("active", link.dataset.section === section);
    });
  }

  function closeMenu() {
    const menu = document.querySelector("[data-profile-menu]");
    if (!menu) {
      return;
    }
    const trigger = menu.querySelector(".menu-trigger");
    const list = menu.querySelector(".menu-list");
    if (trigger && list) {
      trigger.setAttribute("aria-expanded", "false");
      list.hidden = true;
    }
  }

  function buildUrl(url, params) {
    const requestUrl = new URL(url, window.location.origin);
    if (params) {
      params.delete("section");
      params.delete("page");
      requestUrl.search = params.toString();
    }
    return requestUrl.toString();
  }

  async function loadSection(url, section, params) {
    activeUrl = url;
    activeSection = section;
    setActive(section);
    closeMenu();
    panel.classList.add("is-loading");
    panel.innerHTML =
      '<div class="panel skeleton-panel" aria-busy="true"><div class="skeleton skeleton-title"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-row"></div><div class="skeleton skeleton-row"></div><div class="skeleton skeleton-row"></div></div>';

    try {
      const response = await fetch(buildUrl(url, params), {
        headers: {
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      if (!response.ok) {
        throw new Error("Section request failed");
      }
      panel.innerHTML = await response.text();
      bindPanelFilters();
      panel.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      panel.innerHTML =
        '<div class="panel empty-panel"><h2>Sekcia sa nepodarila načítať</h2><p class="muted">Skús kliknúť znova alebo obnov stránku.</p></div>';
    } finally {
      panel.classList.remove("is-loading");
    }
  }

  function bindPanelFilters() {
    const filterForm = panel.querySelector("form.filters");
    if (!filterForm || !activeUrl) {
      return;
    }
    filterForm.dataset.skipSubmitState = "true";
    filterForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const button = filterForm.querySelector('button[type="submit"]');
      if (button) {
        button.classList.add("is-submitting");
        button.setAttribute("aria-busy", "true");
        button.disabled = true;
      }
      loadSection(activeUrl, activeSection, new URLSearchParams(new FormData(filterForm)));
    });
  }

  sectionLinks.forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      loadSection(link.dataset.sectionUrl, link.dataset.section);
    });
  });

  const menu = document.querySelector("[data-profile-menu]");
  if (menu) {
    const trigger = menu.querySelector(".menu-trigger");
    const list = menu.querySelector(".menu-list");
    if (trigger && list) {
      trigger.addEventListener("click", () => {
        const expanded = trigger.getAttribute("aria-expanded") === "true";
        trigger.setAttribute("aria-expanded", expanded ? "false" : "true");
        list.hidden = expanded;
      });
      document.addEventListener("click", (event) => {
        if (!menu.contains(event.target)) {
          closeMenu();
        }
      });
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          closeMenu();
        }
      });
    }
  }
})();
