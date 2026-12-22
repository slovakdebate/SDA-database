(function () {
  const gettext = window.gettext || ((s) => s);
  const interpolate = window.interpolate || ((fmt, obj, named) => fmt.replace(/%\(\w+\)s/g, (m) => obj[m.slice(2, -2)]));
  const mobileQuery = window.matchMedia("(max-width: 820px)");

  function setupMobileNav() {
    const toggle = document.querySelector(".mobile-nav-toggle");
    const panel = document.querySelector(".topbar-panel");
    const topbar = document.querySelector(".topbar");
    if (!toggle || !panel || !topbar) {
      return;
    }

    const setOpen = (open) => {
      if (open) topbar.querySelector(".account-menu")?.removeAttribute("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.setAttribute("aria-label", open ? toggle.dataset.closeLabel : toggle.dataset.openLabel);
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
      if (!topbar.contains(event.target) || event.target.closest(".account-menu")) {
        setOpen(false);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && panel.classList.contains("is-open")) {
        setOpen(false);
        toggle.focus();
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
      if (control.dataset.default !== undefined) {
        return control.value !== control.dataset.default;
      }
      return control.selectedIndex > 0;
    }
    if (control instanceof HTMLInputElement && (control.type === "checkbox" || control.type === "radio")) {
      return control.checked;
    }
    return Boolean(control.value && control.value.trim());
  }

  function updateFilterCount(disclosure) {
    if (!disclosure) {
      return;
    }
    const countTarget = disclosure.querySelector("[data-filter-count]");
    const form = disclosure.querySelector("form.filters");
    if (!countTarget || !form) {
      return;
    }
    const activeCount = [...form.elements].filter(filterControlIsActive).length;
    countTarget.textContent = activeCount === 1 ? gettext("1 aktívny") : interpolate(gettext("%(count)s aktívne"), {count: activeCount}, true);
  }

  function setupMobileDisclosures(root = document) {
    const disclosures = root.querySelectorAll("[data-mobile-disclosure]");
    disclosures.forEach((disclosure) => {
      updateFilterCount(disclosure);
      // data-keep-open-state: the server already chose open or closed.
      if (disclosure.dataset.keepOpenState === undefined) {
        disclosure.open = !mobileQuery.matches;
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

  // Turnaje: the season narrows the leagues, the league narrows the regions.
  function setupAssignmentSelects() {
    const optionData = document.querySelector("#assignment-options");
    if (!optionData) {
      return;
    }
    const {leagues, regions} = JSON.parse(optionData.textContent);

    const refill = (select, options) => {
      const previous = select.value;
      select.replaceChildren(select.options[0], ...options.map((option) => new Option(option.label, option.id)));
      select.value = options.some((option) => option.id === previous) ? previous : "";
    };
    const savedValue = (select) => {
      const saved = [...select.options].find((option) => option.defaultSelected);
      return saved ? saved.value : "";
    };

    document.querySelectorAll("[data-assignment-season]").forEach((seasonSelect) => {
      const row = seasonSelect.closest("tr");
      const leagueSelect = row.querySelector("[data-assignment-league]");
      const regionSelect = row.querySelector("[data-assignment-region]");
      const savedSeason = savedValue(seasonSelect);
      const savedLeague = savedValue(leagueSelect);

      const updateRegions = () => {
        refill(regionSelect, regions.filter((region) => region.parentId === leagueSelect.value));
      };
      const updateLeagues = () => {
        const season = seasonSelect.value;
        // Moving a tournament to Nezaradené always clears its league. Otherwise a
        // saved league without a season of its own stays on offer.
        const cleared = !season && savedSeason;
        refill(leagueSelect, cleared ? [] : leagues.filter((league) => (
          league.parentId === season || (league.id === savedLeague && season === savedSeason)
        )));
        updateRegions();
      };

      seasonSelect.addEventListener("change", updateLeagues);
      leagueSelect.addEventListener("change", updateRegions);
      // Back and Forward can restore a season without its leagues.
      window.addEventListener("pageshow", updateLeagues);
    });
  }

  function setupActivityFilterSelects() {
    const catalogScript = document.querySelector("#activity-filter-catalog");
    if (!catalogScript) {
      return;
    }

    let catalog;
    try {
      catalog = JSON.parse(catalogScript.textContent || "{}");
    } catch (_error) {
      return;
    }

    const seasons = Array.isArray(catalog.seasons) ? catalog.seasons : [];
    const globalSeasons = Array.isArray(catalog.globalSeasons) ? catalog.globalSeasons : [];
    const regions = Array.isArray(catalog.regions) ? catalog.regions : [];
    const tournaments = Array.isArray(catalog.tournaments) ? catalog.tournaments : [];

    const replaceOptions = (select, placeholder, options, previousValue) => {
      select.replaceChildren(new Option(placeholder, ""));
      options.forEach((option) => {
        select.add(new Option(option.label, option.id));
      });
      if (options.some((option) => option.id === previousValue)) {
        select.value = previousValue;
      } else {
        select.value = "";
      }
    };

    const updateDisabledState = (select, enabled) => {
      select.disabled = !enabled;
      if (!enabled) {
        select.value = "";
      }
    };

    document.querySelectorAll("[data-activity-filter-form]").forEach((form) => {
      const leagueSelect = form.querySelector("[data-activity-filter-league]");
      const seasonSelect = form.querySelector("[data-activity-filter-season]");
      const regionSelect = form.querySelector("[data-activity-filter-region]");
      const tournamentSelect = form.querySelector("[data-activity-filter-tournament]");
      if (
        !(leagueSelect instanceof HTMLSelectElement) ||
        !(seasonSelect instanceof HTMLSelectElement) ||
        !(regionSelect instanceof HTMLSelectElement) ||
        !(tournamentSelect instanceof HTMLSelectElement)
      ) {
        return;
      }

      const usesGlobalSeasons = form.hasAttribute("data-activity-filter-global-seasons");

      const updateFromLeague = () => {
        const leagueId = leagueSelect.value;
        const previousSeason = seasonSelect.value;
        const matchingSeasons = seasons.filter((season) => season.leagueId === leagueId);
        if (!leagueId && usesGlobalSeasons) {
          // Accreditations are counted per season across every league, so the
          // season stays selectable without picking a league first.
          replaceOptions(seasonSelect, gettext("Všetky sezóny"), globalSeasons, previousSeason);
          updateDisabledState(seasonSelect, globalSeasons.length > 0);
        } else if (!leagueId) {
          replaceOptions(seasonSelect, gettext("Najprv vyber ligu"), [], "");
          updateDisabledState(seasonSelect, true);
        } else {
          replaceOptions(
            seasonSelect,
            matchingSeasons.length ? gettext("Všetky sezóny ligy") : gettext("Žiadne sezóny"),
            matchingSeasons,
            previousSeason,
          );
          updateDisabledState(seasonSelect, matchingSeasons.length > 0);
        }
        updateFromSeason();
      };

      const updateFromSeason = () => {
        const leagueId = leagueSelect.value;
        const seasonId = seasonSelect.value;
        const previousRegion = regionSelect.value;
        const previousTournament = tournamentSelect.value;
        if (!leagueId && usesGlobalSeasons) {
          replaceOptions(regionSelect, gettext("Najprv vyber ligu"), [], "");
          replaceOptions(tournamentSelect, gettext("Najprv vyber ligu"), [], "");
          updateDisabledState(regionSelect, false);
          updateDisabledState(tournamentSelect, false);
          return;
        }
        const matchingRegions = regions.filter(
          (region) => region.leagueId === leagueId && region.seasonId === seasonId,
        );
        const matchingTournaments = tournaments.filter(
          (tournament) => tournament.leagueId === leagueId && tournament.seasonId === seasonId,
        );

        if (!seasonId) {
          replaceOptions(regionSelect, gettext("Najprv vyber sezónu"), [], "");
          replaceOptions(tournamentSelect, gettext("Najprv vyber sezónu"), [], "");
          updateDisabledState(regionSelect, false);
          updateDisabledState(tournamentSelect, false);
          return;
        }

        replaceOptions(
          regionSelect,
          matchingRegions.length ? gettext("Všetky regióny sezóny") : gettext("Žiadne regióny"),
          matchingRegions,
          previousRegion,
        );
        updateDisabledState(regionSelect, matchingRegions.length > 0);
        replaceOptions(
          tournamentSelect,
          matchingTournaments.length ? gettext("Všetky turnaje v sezóne") : gettext("Žiadne turnaje"),
          matchingTournaments,
          previousTournament,
        );
        updateDisabledState(tournamentSelect, matchingTournaments.length > 0);
        updateFromRegion();
      };

      const updateFromRegion = () => {
        const leagueId = leagueSelect.value;
        const seasonId = seasonSelect.value;
        const regionId = regionSelect.value;
        const previousTournament = tournamentSelect.value;
        if (!seasonId) {
          return;
        }
        const matchingTournaments = tournaments.filter((tournament) => {
          if (tournament.leagueId !== leagueId || tournament.seasonId !== seasonId) {
            return false;
          }
          return !regionId || tournament.regionId === regionId;
        });
        replaceOptions(
          tournamentSelect,
          matchingTournaments.length ? gettext("Všetky turnaje v sezóne") : gettext("Žiadne turnaje"),
          matchingTournaments,
          previousTournament,
        );
        updateDisabledState(tournamentSelect, matchingTournaments.length > 0);
      };

      leagueSelect.addEventListener("change", () => {
        updateFromLeague();
        updateFilterCount(form.closest("[data-mobile-disclosure]"));
      });
      seasonSelect.addEventListener("change", () => {
        updateFromSeason();
        updateFilterCount(form.closest("[data-mobile-disclosure]"));
      });
      regionSelect.addEventListener("change", () => {
        updateFromRegion();
        updateFilterCount(form.closest("[data-mobile-disclosure]"));
      });

      updateFromLeague();
    });
  }

  function focusPageMessages() {
    const region = document.getElementById("page-messages");
    if (region && region.querySelector(".message.error")) {
      region.focus();
    }
  }

  // Use the server-rendered URLs so changing view keeps filters and sorting.
  // Without JS the original navigation stays available.
  document.querySelectorAll(".view-links, .page-tabs").forEach((nav) => {
    const links = nav.querySelectorAll("a");
    if (links.length < 4 || nav.hasAttribute("data-keep-links")) return;
    const select = document.createElement("select");
    select.className = "view-picker";
    select.setAttribute("aria-label", nav.getAttribute("aria-label"));
    links.forEach((link) => {
      const current = link.hasAttribute("aria-current");
      select.add(new Option(link.textContent.trim().replace(/\s+/g, " "), link.href, current, current));
    });
    // Back and Forward can restore the option used to leave this page.
    const currentIndex = select.selectedIndex;
    window.addEventListener("pageshow", () => { select.selectedIndex = currentIndex; });
    select.addEventListener("change", () => window.location.assign(select.value));
    nav.before(select);
  });

  const scope = document.querySelector("[data-search-scope]");
  if (scope) {
    const field = scope.form.querySelector('input[type="search"]');
    const syncSearch = () => {
      const option = scope.selectedOptions[0];
      scope.form.action = option.value;
      field.placeholder = option.dataset.label;
      field.labels[0].textContent = option.dataset.label;
    };
    scope.hidden = false;
    scope.addEventListener("change", syncSearch);
    window.addEventListener("pageshow", syncSearch);
    syncSearch();
  }

  document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
    const field = document.getElementById(toggle.getAttribute("aria-controls"));
    if (!field) return;
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      const reveal = field.type === "password";
      field.type = reveal ? "text" : "password";
      toggle.setAttribute("aria-pressed", String(reveal));
    });
  });

  setupMobileNav();
  setupMobileDisclosures();
  setupAssignmentSelects();
  setupActivityFilterSelects();

  mobileQuery.addEventListener("change", () => {
    setupMobileDisclosures();
  });

  focusPageMessages();

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) {
      return;
    }
    const confirmMessage = form.dataset.confirm;
    if (confirmMessage && !window.confirm(confirmMessage)) {
      event.preventDefault();
      return;
    }
    // A cancelled confirm (here or in an inline onsubmit) must not leave the
    // button stuck in its submitting state.
    if (event.defaultPrevented || form.dataset.skipSubmitState === "true") {
      return;
    }
    // Mark the button that was actually clicked, not just the first one.
    const button = event.submitter || form.querySelector('button[type="submit"]');
    if (!(button instanceof HTMLButtonElement) || button.disabled) {
      return;
    }
    // A disabled button is left out of the submitted data, so keep a named
    // button's value (e.g. language=sk in the switcher) in a hidden field.
    if (button.name) {
      const carry = document.createElement("input");
      carry.type = "hidden";
      carry.name = button.name;
      carry.value = button.value;
      form.appendChild(carry);
    }
    button.dataset.originalText = button.textContent;
    button.classList.add("is-submitting");
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
  });

  // Toolbar filters apply on change; their button stays for browsers without JS.
  document.addEventListener("change", (event) => {
    const select = event.target;
    if (select instanceof HTMLSelectElement && select.form?.classList.contains("toolbar")) {
      select.form.requestSubmit();
    }
  });

  // The account dropdown closes on a click elsewhere or on Escape.
  const accountMenu = document.querySelector(".account-menu");
  if (accountMenu) {
    document.addEventListener("click", (event) => {
      if (accountMenu.open && !accountMenu.contains(event.target)) accountMenu.open = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && accountMenu.open) {
        accountMenu.open = false;
        accountMenu.querySelector("summary").focus();
      }
    });
  }

  // details.menu (Ďalšie) closes on a choice inside, a click elsewhere, or Escape.
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.menu[open]").forEach((menu) => {
      const inside = menu.contains(event.target);
      if (!inside || event.target.closest(".menu-items a, .menu-items button")) menu.open = false;
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("details.menu[open]").forEach((menu) => {
      menu.open = false;
      menu.querySelector("summary").focus();
    });
  });
})();
