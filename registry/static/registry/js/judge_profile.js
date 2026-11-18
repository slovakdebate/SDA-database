(function () {
  const gettext = window.gettext || ((s) => s);
  const interpolate = window.interpolate || ((fmt, obj, named) => fmt.replace(/%\(\w+\)s/g, (m) => obj[m.slice(2, -2)]));
  const panel = document.querySelector("[data-dynamic-panel]");
  const sectionLinks = document.querySelectorAll("[data-section-url]");
  if (!panel || sectionLinks.length === 0) {
    return;
  }

  let activeSection = "";
  let activeUrl = "";
  const mobileQuery = window.matchMedia("(max-width: 820px)");

  function syncSectionMenu() {
    const menu = document.querySelector("[data-mobile-section-menu]");
    if (menu instanceof HTMLDetailsElement) {
      menu.open = !mobileQuery.matches;
    }
  }

  function setActive(section) {
    let activeLabel = gettext("Vyber kategóriu");
    sectionLinks.forEach((link) => {
      const isActive = link.dataset.section === section;
      link.classList.toggle("active", isActive);
      if (isActive) {
        activeLabel = link.querySelector("span")?.textContent?.trim() || link.textContent.trim();
      }
    });
    const summary = document.querySelector("[data-mobile-section-summary]");
    if (summary) {
      summary.textContent = interpolate(gettext("Zobrazené: %(label)s"), {label: activeLabel}, true);
    }
  }

  function closeSectionMenus() {
    const menu = document.querySelector("[data-mobile-section-menu]");
    if (menu instanceof HTMLDetailsElement && mobileQuery.matches) {
      menu.open = false;
    }
    document.querySelectorAll(".mobile-section-more").forEach((sectionMenu) => {
      if (sectionMenu instanceof HTMLDetailsElement && mobileQuery.matches) {
        sectionMenu.open = false;
      }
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

  async function loadSection(url, section, params, options = {}) {
    const { scroll = true } = options;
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
      window.registryMobile?.setupDisclosures(panel);
      if (scroll) {
        panel.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } catch (error) {
      panel.innerHTML =
        `<div class="panel empty-panel"><h2>${gettext("Sekcia sa nepodarila načítať")}</h2><p class="muted">${gettext("Skús kliknúť znova alebo obnov stránku.")}</p></div>`;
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
      closeSectionMenus();
      loadSection(link.dataset.sectionUrl, link.dataset.section);
    });
  });

  syncSectionMenu();
  function loadDefaultMobileSection() {
    if (!mobileQuery.matches || activeSection) {
      return;
    }
    const defaultLink = document.querySelector('[data-section="received-current"][data-section-url]');
    if (defaultLink) {
      loadSection(defaultLink.dataset.sectionUrl, defaultLink.dataset.section, undefined, { scroll: false });
    }
  }

  mobileQuery.addEventListener("change", () => {
    syncSectionMenu();
    loadDefaultMobileSection();
  });
  loadDefaultMobileSection();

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
