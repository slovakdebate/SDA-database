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
  const sections = document.querySelectorAll("[data-judge-section]");
  const railLinks = document.querySelectorAll("[data-judge-rail]");
  const records = document.querySelector("[data-judge-records]");

  function markRail(slug) {
    railLinks.forEach((link) => {
      const active = link.dataset.judgeRail === slug;
      link.classList.toggle("active", active);
      if (active) {
        link.setAttribute("aria-current", "true");
      } else {
        link.removeAttribute("aria-current");
      }
    });
  }

  // PC rail: show one section at a time without reloading the page.
  railLinks.forEach((link) => {
    link.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) {
        return;
      }
      const target = document.getElementById(`sekcia-${link.dataset.judgeRail}`);
      if (!(target instanceof HTMLDetailsElement)) {
        return;
      }
      event.preventDefault();
      target.open = true;
      sections.forEach((section) => {
        if (section !== target) {
          section.open = false;
        }
      });
      markRail(link.dataset.judgeRail);
      if (records && records.getBoundingClientRect().top < 0) {
        records.scrollIntoView({block: "start"});
      }
    });
  });

  sections.forEach((section) => {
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
      markRail(current);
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
