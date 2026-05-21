(function () {
  const mobileQuery = window.matchMedia("(max-width: 820px)");

  function setupMobileNav() {
    const toggle = document.querySelector(".mobile-nav-toggle");
    const panel = document.querySelector(".topbar-panel");
    const topbar = document.querySelector(".topbar");
    if (!toggle || !panel || !topbar) {
      return;
    }

    const setOpen = (open) => {
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      panel.classList.toggle("is-open", open);
    };

    toggle.addEventListener("click", () => {
      setOpen(toggle.getAttribute("aria-expanded") !== "true");
    });

    panel.addEventListener("click", (event) => {
      const target = event.target;
      if (!mobileQuery.matches || !(target instanceof Element)) {
        return;
      }
      if (target.closest("summary")) {
        return;
      }
      if (target.closest("a")) {
        setOpen(false);
      }
    });

    document.addEventListener("click", (event) => {
      if (!mobileQuery.matches || !panel.classList.contains("is-open")) {
        return;
      }
      if (!topbar.contains(event.target)) {
        setOpen(false);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    });

    mobileQuery.addEventListener("change", () => {
      setOpen(false);
    });
  }

  function filterControlIsActive(control) {
    if (!control.name || control.type === "hidden" || control.type === "submit" || control.name === "page" || control.name === "section") {
      return false;
    }
    if (control instanceof HTMLSelectElement) {
      return control.selectedIndex > 0;
    }
    if (control instanceof HTMLInputElement && (control.type === "checkbox" || control.type === "radio")) {
      return control.checked;
    }
    return Boolean(control.value && control.value.trim());
  }

  function updateFilterCount(disclosure) {
    const countTarget = disclosure.querySelector("[data-filter-count]");
    const form = disclosure.querySelector("form.filters");
    if (!countTarget || !form) {
      return;
    }
    const activeCount = [...form.elements].filter(filterControlIsActive).length;
    countTarget.textContent = activeCount === 1 ? "1 aktívny" : `${activeCount} aktívne`;
  }

  function setupMobileDisclosures(root = document) {
    const disclosures = root.querySelectorAll("[data-mobile-disclosure]");
    disclosures.forEach((disclosure) => {
      updateFilterCount(disclosure);
      if (mobileQuery.matches) {
        disclosure.open = false;
      } else {
        disclosure.open = true;
      }
      if (disclosure.dataset.mobileDisclosureReady === "true") {
        return;
      }
      disclosure.dataset.mobileDisclosureReady = "true";
      disclosure.querySelectorAll("input, select, textarea").forEach((control) => {
        control.addEventListener("change", () => updateFilterCount(disclosure));
        control.addEventListener("input", () => updateFilterCount(disclosure));
      });
    });
  }

  window.registryMobile = {
    setupDisclosures: setupMobileDisclosures,
  };

  function setupActivityRegionSelects() {
    const regionData = document.querySelector("#activity-region-options");
    if (!regionData) {
      return;
    }

    let regionOptions = [];
    try {
      regionOptions = JSON.parse(regionData.textContent || "[]");
    } catch (_error) {
      return;
    }

    const regionsBySeason = new Map();
    regionOptions.forEach((region) => {
      const regions = regionsBySeason.get(region.seasonId) || [];
      regions.push(region);
      regionsBySeason.set(region.seasonId, regions);
    });

    document.querySelectorAll("[data-activity-season-select]").forEach((seasonSelect) => {
      const row = seasonSelect.closest("tr");
      const regionSelect = row && row.querySelector("[data-activity-region-select]");
      if (!(seasonSelect instanceof HTMLSelectElement) || !(regionSelect instanceof HTMLSelectElement)) {
        return;
      }

      const updateRegions = () => {
        const selectedRegion = regionSelect.value || regionSelect.dataset.selectedRegion || "";
        const nextRegions = regionsBySeason.get(seasonSelect.value) || [];
        regionSelect.replaceChildren(new Option("Bez regiónu", ""));
        nextRegions.forEach((region) => {
          regionSelect.add(new Option(region.label, region.id));
        });
        if (nextRegions.some((region) => region.id === selectedRegion)) {
          regionSelect.value = selectedRegion;
        }
        regionSelect.dataset.selectedRegion = regionSelect.value;
      };

      updateRegions();
      seasonSelect.addEventListener("change", updateRegions);
    });
  }

  setupMobileNav();
  setupMobileDisclosures();
  setupActivityRegionSelects();

  mobileQuery.addEventListener("change", () => {
    setupMobileDisclosures();
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.dataset.skipSubmitState === "true") {
      return;
    }
    const button = form.querySelector('button[type="submit"]');
    if (!button || button.disabled) {
      return;
    }
    button.dataset.originalText = button.textContent;
    button.classList.add("is-submitting");
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
  });
})();
