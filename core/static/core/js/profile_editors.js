/* Structured visual editors synced seamlessly with hidden/advanced Profile JSON textareas. */
(() => {
  "use strict";

  function safeParse(raw, fallback) {
    try {
      const val = JSON.parse(raw || "");
      return val !== null && typeof val === "object" ? val : fallback;
    } catch {
      return fallback;
    }
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([k, v]) => {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "style") node.style.cssText = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    });
    children.forEach((child) => {
      if (child) node.appendChild(child);
    });
    return node;
  }

  function inputGroup(label, value, placeholder, onChange, multilineRows = 0) {
    const field = multilineRows
      ? el("textarea", { rows: String(multilineRows), placeholder, style: "font-size:12.5px;" })
      : el("input", { type: "text", value: value || "", placeholder, style: "font-size:12.5px;" });
    if (multilineRows) field.value = value || "";
    field.addEventListener("input", () => onChange(field.value));
    return el("div", { class: "field-group", style: "margin-bottom:0;" }, [
      el("label", { class: "field-label", text: label, style: "font-size:11.5px;" }),
      field,
    ]);
  }

  function initSkillsEditor(textarea, mount) {
    let entries = Object.entries(safeParse(textarea.value, {})).map(([k, v]) => ({
      category: k,
      items: Array.isArray(v) ? v.join(", ") : "",
    }));
    const sync = () => {
      const obj = {};
      entries.forEach((row) => {
        const key = (row.category || "").trim();
        const vals = (row.items || "").split(",").map((s) => s.trim()).filter(Boolean);
        if (key && vals.length) obj[key] = vals;
      });
      textarea.value = JSON.stringify(obj, null, 2);
    };
    const render = () => {
      mount.innerHTML = "";
      entries.forEach((row, idx) => {
        const card = el("div", { class: "qa-item", style: "padding:10px 12px; margin-bottom:8px;" }, [
          el("div", { style: "display:flex; gap:8px; align-items:flex-end; flex-wrap:wrap;" }, [
            el("div", { style: "flex:0 1 200px;" }, [
              inputGroup("Category", row.category, "Languages", (v) => { row.category = v; sync(); }),
            ]),
            el("div", { style: "flex:1 1 300px;" }, [
              inputGroup("Skills (comma-separated)", row.items, "Ruby, Python, TypeScript, SQL", (v) => { row.items = v; sync(); }),
            ]),
            el("button", {
              type: "button",
              class: "btn btn-ghost btn-sm btn-danger-ghost",
              text: "Remove",
              onclick: () => { entries.splice(idx, 1); sync(); render(); },
            }),
          ]),
        ]);
        mount.appendChild(card);
      });
      mount.appendChild(
        el("button", {
          type: "button",
          class: "btn btn-accent-outline btn-sm",
          text: "+ Add skill category",
          onclick: () => { entries.push({ category: "", items: "" }); render(); },
        })
      );
    };
    render();
    return sync;
  }

  function initListEditor(textarea, mount, addLabel, defaultsFactory, renderFields, toClean) {
    const parsed = safeParse(textarea.value, []);
    let items = Array.isArray(parsed) ? parsed.slice() : [];
    const sync = () => {
      textarea.value = JSON.stringify(items.map(toClean).filter(Boolean), null, 2);
    };
    const render = () => {
      mount.innerHTML = "";
      items.forEach((row, idx) => {
        const header = el("div", { class: "flex-between", style: "margin-bottom:8px;" }, [
          el("span", { class: "muted", text: `#${idx + 1}`, style: "font-size:11.5px; font-weight:600;" }),
          el("button", {
            type: "button",
            class: "btn btn-ghost btn-sm btn-danger-ghost",
            text: "Remove",
            onclick: () => { items.splice(idx, 1); sync(); render(); },
          }),
        ]);
        const card = el("div", { class: "qa-item", style: "padding:10px 12px; margin-bottom:8px;" }, [
          header,
          ...renderFields(row, sync),
        ]);
        mount.appendChild(card);
      });
      mount.appendChild(
        el("button", {
          type: "button",
          class: "btn btn-accent-outline btn-sm",
          text: addLabel,
          onclick: () => { items.push(defaultsFactory()); render(); },
        })
      );
    };
    render();
    return sync;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("profile-main-form");
    if (!form) return;

    const syncFns = [];
    const rawEdited = new Set();

    function bind(textareaId, mountId, initFn) {
      const ta = document.getElementById(textareaId);
      const mount = document.getElementById(mountId);
      if (!ta || !mount) return;
      ta.addEventListener("input", () => rawEdited.add(textareaId));
      const syncFn = initFn(ta, mount);
      syncFns.push(() => {
        if (!rawEdited.has(textareaId)) syncFn();
      });
    }

    bind("id_skills_raw_json", "skills-visual-editor", initSkillsEditor);

    bind("id_experience_raw_json", "experience-visual-editor", (ta, mount) =>
      initListEditor(
        ta,
        mount,
        "+ Add role",
        () => ({ title: "", company: "", subtitle: "", location: "", dates: "", bullets: [] }),
        (row, sync) => [
          el("div", { class: "form-grid-3", style: "margin-bottom:8px;" }, [
            inputGroup("Title", row.title, "Software Engineer", (v) => { row.title = v; sync(); }),
            inputGroup("Company", row.company, "Acme Corp", (v) => { row.company = v; sync(); }),
            inputGroup("Dates", row.dates, "Jan 2024 - Present", (v) => { row.dates = v; sync(); }),
          ]),
          el("div", { class: "form-grid-2", style: "margin-bottom:8px;" }, [
            inputGroup("Subtitle / short context (optional)", row.subtitle, "Core web platform team", (v) => { row.subtitle = v; sync(); }),
            inputGroup("Location (optional)", row.location, "Remote", (v) => { row.location = v; sync(); }),
          ]),
          inputGroup(
            "Bullets (one per line)",
            Array.isArray(row.bullets) ? row.bullets.join("\n") : "",
            "Built REST APIs in Rails and PostgreSQL...",
            (v) => { row.bullets = v.split("\n").map((s) => s.trim()).filter(Boolean); sync(); },
            4
          ),
        ],
        (row) => {
          const title = (row.title || "").trim();
          const company = (row.company || "").trim();
          if (!title && !company) return null;
          return {
            title,
            company,
            subtitle: (row.subtitle || "").trim(),
            location: (row.location || "").trim(),
            dates: (row.dates || "").trim(),
            bullets: Array.isArray(row.bullets) ? row.bullets : [],
          };
        }
      )
    );

    bind("id_projects_raw_json", "projects-visual-editor", (ta, mount) =>
      initListEditor(
        ta,
        mount,
        "+ Add project",
        () => ({ name: "", tech: "", description: "" }),
        (row, sync) => [
          el("div", { class: "form-grid-2", style: "margin-bottom:8px;" }, [
            inputGroup("Project name", row.name, "CLI Toolkit", (v) => { row.name = v; sync(); }),
            inputGroup("Tech stack", row.tech, "Python, Django, PostgreSQL", (v) => { row.tech = v; sync(); }),
          ]),
          inputGroup("Description", row.description, "What it does and why it matters...", (v) => { row.description = v; sync(); }, 2),
        ],
        (row) => {
          const name = (row.name || "").trim();
          if (!name) return null;
          return { name, tech: (row.tech || "").trim(), description: (row.description || "").trim() };
        }
      )
    );

    bind("id_education_raw_json", "education-visual-editor", (ta, mount) =>
      initListEditor(
        ta,
        mount,
        "+ Add education",
        () => ({ degree: "", school: "", dates: "" }),
        (row, sync) => [
          el("div", { class: "form-grid-3" }, [
            inputGroup("Program / Degree", row.degree, "B.S. Computer Science", (v) => { row.degree = v; sync(); }),
            inputGroup("School", row.school, "State University", (v) => { row.school = v; sync(); }),
            inputGroup("Dates", row.dates, "2018 - 2022", (v) => { row.dates = v; sync(); }),
          ]),
        ],
        (row) => {
          const degree = (row.degree || "").trim();
          const school = (row.school || "").trim();
          if (!degree && !school) return null;
          return { degree, school, dates: (row.dates || "").trim() };
        }
      )
    );

    bind("id_personal_hooks_raw_json", "hooks-visual-editor", (ta, mount) =>
      initListEditor(
        ta,
        mount,
        "+ Add personal hook",
        () => ({ domain: "", pattern: "", hook: "" }),
        (row, sync) => [
          el("div", { class: "form-grid-2", style: "margin-bottom:8px;" }, [
            inputGroup("Domain label", row.domain, "e.g. health or trades", (v) => { row.domain = v; sync(); }),
            inputGroup("Regex pattern (case-insensitive)", row.pattern, "\\b(healthcare|telehealth)\\b", (v) => { row.pattern = v; sync(); }),
          ]),
          inputGroup("Personal hook sentence", row.hook, "One natural sentence connecting your background to this domain...", (v) => { row.hook = v; sync(); }, 2),
        ],
        (row) => {
          const domain = (row.domain || "").trim();
          const hook = (row.hook || "").trim();
          if (!domain || !hook) return null;
          const out = { domain, pattern: (row.pattern || "").trim(), hook };
          if (row.location_bucket) out.location_bucket = row.location_bucket;
          return out;
        }
      )
    );

    form.addEventListener("submit", () => syncFns.forEach((fn) => fn()));
  });
})();
