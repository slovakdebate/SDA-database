(function () {
  const storageKey = "dr-theme";
  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
  let preference = "system";
  const gettext = typeof window.gettext === "function" ? window.gettext : (text) => text;

  function validPreference(value) {
    return ["light", "dark"].includes(value) ? value : "system";
  }

  try {
    preference = validPreference(window.localStorage.getItem(storageKey));
  } catch (_error) {
    // The theme still works when browser storage is unavailable.
  }

  function applyTheme() {
    document.documentElement.dataset.theme = preference === "system"
      ? (systemTheme.matches ? "dark" : "light")
      : preference;
    const toggle = document.getElementById("theme-toggle");
    if (toggle) {
      const label = document.documentElement.dataset.theme === "dark"
        ? gettext("Zapnúť svetlý režim")
        : gettext("Zapnúť tmavý režim");
      toggle.setAttribute("aria-label", label);
      toggle.title = label;
    }
  }

  // Run before the stylesheet loads to avoid flashing the opposite theme.
  applyTheme();
  systemTheme.addEventListener("change", applyTheme);
  window.addEventListener("storage", (event) => {
    if (event.key === storageKey || event.key === null) {
      preference = validPreference(event.newValue);
      applyTheme();
    }
  });

  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("theme-toggle");
    if (!toggle) {
      return;
    }
    applyTheme();
    toggle.addEventListener("click", () => {
      preference = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      try {
        window.localStorage.setItem(storageKey, preference);
      } catch (_error) {
        // Keep the choice for this page even if it cannot be persisted.
      }
      applyTheme();
    });
    toggle.closest(".theme-switcher").hidden = false;
  });
})();
