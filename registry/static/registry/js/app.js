(function () {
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
