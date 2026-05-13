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

  setupMobileNav();
  setupMobileDisclosures();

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
