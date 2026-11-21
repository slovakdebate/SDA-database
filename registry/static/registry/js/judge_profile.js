// The staff judge page: everything is rendered on the server. This only
// keeps the Akcie panel open on wide screens and the URL (?section=) in step
// with the section the user opened, so reloads and POST forms come back to it.
(function () {
  const wide = window.matchMedia("(min-width: 821px)");
  const actions = document.querySelector("[data-judge-actions]");
  if (actions instanceof HTMLDetailsElement) {
    const sync = () => {
      if (wide.matches) {
        actions.open = true;
      }
    };
    sync();
    wide.addEventListener("change", sync);
  }

  const sectionInputs = document.querySelectorAll("[data-section-input]");
  document.querySelectorAll("[data-judge-section]").forEach((section) => {
    section.addEventListener("toggle", () => {
      const url = new URL(window.location.href);
      const slug = section.dataset.judgeSection;
      if (section.open) {
        url.searchParams.set("section", slug);
        url.hash = section.id;
      } else if (url.searchParams.get("section") === slug) {
        url.searchParams.delete("section");
        url.hash = "";
      } else {
        return;
      }
      window.history.replaceState(null, "", url);
      const current = url.searchParams.get("section") || "";
      sectionInputs.forEach((input) => {
        input.value = current;
      });
      const filterSection = document.querySelector(".filters input[name='section']");
      if (filterSection) {
        filterSection.value = current;
      }
    });
  });
})();
