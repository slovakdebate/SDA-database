(function () {
  function closeMenu(menu) {
    const trigger = menu.querySelector(".menu-trigger");
    const list = menu.querySelector(".menu-list");
    if (trigger && list) {
      trigger.setAttribute("aria-expanded", "false");
      list.hidden = true;
    }
  }

  document.querySelectorAll("[data-menu]").forEach((menu) => {
    const trigger = menu.querySelector(".menu-trigger");
    const list = menu.querySelector(".menu-list");
    if (!trigger || !list) {
      return;
    }
    trigger.addEventListener("click", () => {
      const expanded = trigger.getAttribute("aria-expanded") === "true";
      trigger.setAttribute("aria-expanded", expanded ? "false" : "true");
      list.hidden = expanded;
    });
    document.addEventListener("click", (event) => {
      if (!menu.contains(event.target)) {
        closeMenu(menu);
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        closeMenu(menu);
      }
    });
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
