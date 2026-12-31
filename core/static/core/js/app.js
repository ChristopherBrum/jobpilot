document.addEventListener("DOMContentLoaded", () => {
  // Light / Dark theme toggle
  const themeBtn = document.getElementById("btn-theme-toggle");
  const applyTheme = (theme) => {
    document.documentElement.setAttribute("data-theme", theme);
    if (themeBtn) {
      const isDark = theme === "dark";
      themeBtn.setAttribute("aria-pressed", String(isDark));
      themeBtn.setAttribute("title", isDark ? "Switch to light mode" : "Switch to dark mode");
      const icon = themeBtn.querySelector(".theme-icon");
      if (icon) icon.textContent = isDark ? "☀" : "☾";
    }
  };
  applyTheme(document.documentElement.getAttribute("data-theme") || "light");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try { localStorage.setItem("jobpilot-theme", next); } catch {}
      applyTheme(next);
    });
  }

  // Mobile navigation dropdown toggle
  const navToggle = document.getElementById("btn-nav-toggle");
  const mainNav = document.getElementById("main-nav");
  if (navToggle && mainNav) {
    const closeNav = () => {
      mainNav.classList.remove("is-open");
      navToggle.setAttribute("aria-expanded", "false");
    };
    navToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = !mainNav.classList.contains("is-open");
      mainNav.classList.toggle("is-open", willOpen);
      navToggle.setAttribute("aria-expanded", String(willOpen));
    });
    mainNav.querySelectorAll("a").forEach((link) => link.addEventListener("click", closeNav));
    document.addEventListener("click", (e) => {
      if (mainNav.classList.contains("is-open") && !mainNav.contains(e.target) && e.target !== navToggle) {
        closeNav();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeNav();
    });
  }

  // Tab switching inside Tailoring Studio
  document.querySelectorAll("[data-tab-group]").forEach((group) => {
    const buttons = group.querySelectorAll("[data-tab-target]");
    const panels = group.querySelectorAll("[data-tab-panel]");
    const activateTab = (target) => {
      if (!target) return;
      buttons.forEach((b) => b.classList.toggle("active", b.getAttribute("data-tab-target") === target));
      panels.forEach((p) => p.classList.toggle("active", p.getAttribute("data-tab-panel") === target));
    };
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => activateTab(btn.getAttribute("data-tab-target")));
    });
    const urlTab = new URLSearchParams(window.location.search).get("tab");
    if (urlTab && group.querySelector(`[data-tab-target="${urlTab}"]`)) {
      activateTab(urlTab);
    }
  });

  // Jump from an unanswered Playwright field straight into the organic Q&A drafter
  document.querySelectorAll("[data-draft-question]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.getAttribute("data-draft-question") || "";
      const qaTab = document.querySelector('[data-tab-target="qa"]');
      if (qaTab) qaTab.click();
      const input = document.getElementById("draft-question");
      if (input) {
        input.value = q;
        input.scrollIntoView({ behavior: "smooth", block: "center" });
        input.focus();
      }
    });
  });

  // Copy-to-clipboard buttons
  document.querySelectorAll("[data-copy-text]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const text = btn.getAttribute("data-copy-text") || "";
      const original = btn.textContent;
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = "Copied!";
      } catch {
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        btn.textContent = "Copied!";
      }
      setTimeout(() => {
        btn.textContent = original;
      }, 1500);
    });
  });

  // Dismiss alerts
  document.querySelectorAll(".alert-close").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.closest(".alert")?.remove();
    });
  });

  // Busy button feedback on long POST actions (pipeline sync, tailor, Playwright pre-fill)
  document.querySelectorAll("form[data-busy-label]").forEach((form) => {
    form.addEventListener("submit", () => {
      const submitBtn = form.querySelector("button[type='submit']");
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = form.getAttribute("data-busy-label");
      }
    });
  });

  // Multi-select job checkboxes & floating batch bar
  const batchForm = document.getElementById("batch-jobs-form");
  const batchBar = document.getElementById("batch-action-bar");
  const countEl = document.getElementById("batch-selected-count");
  const selectAll = document.getElementById("select-all-jobs");
  const actionInput = document.getElementById("batch-action-input");
  const clearBtn = document.getElementById("btn-batch-clear");
  if (batchForm && batchBar) {
    const checkboxes = Array.from(batchForm.querySelectorAll(".job-select-checkbox"));
    const refreshBatchBar = () => {
      const checked = checkboxes.filter((cb) => cb.checked);
      checkboxes.forEach((cb) => {
        cb.closest(".job-row-selectable")?.classList.toggle("is-selected", cb.checked);
      });
      if (checked.length > 0) {
        batchBar.hidden = false;
        if (countEl) countEl.textContent = `${checked.length} role${checked.length === 1 ? "" : "s"} selected`;
      } else {
        batchBar.hidden = true;
      }
      if (selectAll) {
        selectAll.checked = checkboxes.length > 0 && checked.length === checkboxes.length;
        selectAll.indeterminate = checked.length > 0 && checked.length < checkboxes.length;
      }
    };

    checkboxes.forEach((cb) => cb.addEventListener("change", refreshBatchBar));
    selectAll?.addEventListener("change", () => {
      checkboxes.forEach((cb) => { cb.checked = selectAll.checked; });
      refreshBatchBar();
    });
    clearBtn?.addEventListener("click", () => {
      checkboxes.forEach((cb) => { cb.checked = false; });
      refreshBatchBar();
    });
    batchForm.querySelectorAll("[data-batch-submit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const action = btn.getAttribute("data-batch-submit");
        if (actionInput && action) actionInput.value = action;
        if (action === "prepare_batch") {
          btn.disabled = true;
          btn.textContent = "Tailoring & Preparing...";
        }
        batchForm.submit();
      });
    });
    refreshBatchBar();
  }
});
