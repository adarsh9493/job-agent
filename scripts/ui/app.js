/* Job Agent local onboarding UI — vanilla JS, no external dependencies or inline HTML injection. */
"use strict";

const state = {
  startup: null,
  screen: "loading",
  onboardingStep: "welcome",
  mainPage: "dashboard",
  reviewDraft: null,
  toastTimer: null,
  opportunityKey: null,
};

const view = document.getElementById("view");
const statusPill = document.getElementById("status-pill");
const toastEl = document.getElementById("toast");

const ONBOARDING_STEPS = [
  { key: "resume", label: "Resume" },
  { key: "review", label: "Review" },
  { key: "answers", label: "Answer Bank" },
  { key: "preferences", label: "Preferences" },
  { key: "readiness", label: "Readiness" },
];

const STEP_INDEX = {
  welcome: 0,
  resume: 0,
  review: 1,
  profile: 1,
  answers: 2,
  preferences: 3,
  readiness: 4,
};

const MAIN_NAV = [
  { key: "dashboard", label: "Dashboard" },
  { key: "find-jobs", label: "Find Jobs" },
  { key: "applications", label: "My Applications" },
  { key: "resume", label: "My Resume" },
  { key: "answers", label: "Answer Bank" },
  { key: "preferences", label: "Job Preferences" },
  { key: "profile", label: "Profile Settings" },
];

const OPERATION_LABELS = {
  profile: "Profile",
  resume_tailoring: "Resume tailoring",
  job_scanning: "Job scanning",
  answer_bank_reuse: "Answer Bank reuse",
  application_fill: "Application filling",
  preferences: "Preferences",
  tracker: "Excel tracker",
};

const STATUS_CLASSES = {
  Ready: "pill-ready",
  Missing: "pill-missing",
  Optional: "pill-optional",
  "Needs review": "pill-needs",
  Invalid: "pill-invalid",
  approved: "pill-approved",
  needs_review: "pill-review",
  restricted: "pill-restricted",
  Complete: "pill-ready",
  "Needs confirmation": "pill-review",
  "Incomplete analysis": "pill-optional",
  "Needs profile": "pill-missing",
};

const TIER_LABELS = {
  A: "Tier A — Strong match",
  B: "Tier B — Potential match",
  C: "Tier C — Weak match",
  Incomplete: "Incomplete — insufficient JD",
};

const TIER_CLASSES = {
  A: "tier-a",
  B: "tier-b",
  C: "tier-c",
  Incomplete: "tier-incomplete",
};

function el(tag, props, children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null) continue;
      if (key === "text") {
        node.textContent = String(value);
      } else if (key === "class") {
        node.className = value;
      } else if (key === "dataset") {
        Object.assign(node.dataset, value);
      } else if (key === "on") {
        for (const [eventName, handler] of Object.entries(value)) {
          node.addEventListener(eventName, handler);
        }
      } else if (key === "attrs") {
        for (const [attr, attrValue] of Object.entries(value)) {
          if (attrValue === true) node.setAttribute(attr, "");
          else if (attrValue !== false && attrValue !== null) node.setAttribute(attr, String(attrValue));
        }
      } else if (key === "value" || key === "checked" || key === "disabled" || key === "selected") {
        node[key] = value;
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  const append = (child) => {
    if (child === undefined || child === null || child === false) return;
    if (Array.isArray(child)) {
      child.forEach(append);
    } else if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  };
  append(children);
  return node;
}

function button(label, className, onClick, options = {}) {
  return el("button", {
    class: className || "button",
    text: label,
    attrs: { type: "button" },
    disabled: Boolean(options.disabled),
    on: onClick ? { click: onClick } : {},
  });
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

function showToast(message, kind = "") {
  if (!toastEl) return;
  clearTimeout(state.toastTimer);
  toastEl.textContent = message;
  toastEl.className = "toast" + (kind ? ` toast-${kind}` : "");
  toastEl.hidden = false;
  state.toastTimer = setTimeout(() => { toastEl.hidden = true; }, 4200);
}

function setPill(text, className) {
  if (!statusPill) return;
  statusPill.textContent = text;
  statusPill.className = `pill ${className || "pill-neutral"}`;
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new Error("Could not reach the local Job Agent server. Is it still running?");
  }
  let payload = {};
  try { payload = await response.json(); } catch (error) { payload = {}; }
  if (!response.ok || payload.ok === false) {
    const error = new Error(payload.error || `Request failed (${response.status})`);
    error.payload = payload;
    error.status = response.status;
    throw error;
  }
  return payload;
}

function errorMessage(error) {
  let message = error && error.message ? error.message : "Something went wrong.";
  const details = error && error.payload && error.payload.details;
  if (details && Array.isArray(details.errors) && details.errors.length) {
    const extra = details.errors.filter((item) => !message.includes(String(item)));
    if (extra.length) message += " " + extra.join("; ");
  }
  if (details && details.recovery && !message.includes(String(details.recovery))) {
    message += " " + details.recovery;
  }
  return message;
}

function formatDate(value) {
  if (!value) return "";
  return String(value);
}

function formatTimestamp(value) {
  if (!value) return "";
  const text = String(value);
  if (text.includes("T")) return text.replace("T", " ").replace(/\.\d+.*$/, "").replace(/[+-]\d{2}:\d{2}$/, "").slice(0, 19);
  return text;
}

function listBlock(items, emptyText = "None identified.") {
  if (!Array.isArray(items) || !items.length) {
    return el("p", { class: "small muted", text: emptyText });
  }
  return el("ul", { class: "evidence-list" }, items.map((item) => el("li", { text: String(item) })));
}

function tierBadge(tier, label) {
  const key = tier || "Incomplete";
  const text = tier ? `${TIER_LABELS[tier] || "Tier " + tier}${label ? " — " + label : ""}` : TIER_LABELS.Incomplete;
  return el("span", { class: `pill tier-pill ${TIER_CLASSES[key] || "tier-incomplete"}`, text });
}

function linkButton(label, href, options = {}) {
  const attrs = { href, class: options.className || "button button-secondary button-small" };
  if (options.newTab) {
    attrs.target = "_blank";
    attrs.rel = "noopener";
  }
  if (options.download) attrs.download = options.download === true ? "" : options.download;
  return el("a", { attrs, text: label });
}

function showLoadingMessage(mount, text) {
  clear(mount);
  mount.appendChild(el("div", { class: "loading-inline", role: "status" }, [
    el("span", { class: "spinner", attrs: { "aria-hidden": "true" } }),
    el("span", { text }),
  ]));
}

function statusBadge(status) {
  return el("span", { class: `pill ${STATUS_CLASSES[status] || "pill-neutral"}`, text: status || "Unknown" });
}

function inlineAlert(message, kind = "error") {
  return el("div", { class: `alert alert-${kind}`, text: message, attrs: { role: "alert" } });
}

function loadingBlock(text = "Loading…") {
  return el("div", { class: "card loading-card" }, [
    el("h2", { text: text }),
    el("p", { class: "muted", text: "Please wait." }),
  ]);
}

function fileToBase64(file, onProgress) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read the selected file."));
    reader.onprogress = (event) => {
      if (onProgress && event.lengthComputable) {
        onProgress(Math.min(90, Math.round((event.loaded / event.total) * 60)));
      }
    };
    reader.onload = () => {
      const result = String(reader.result || "");
      const encoded = result.includes(",") ? result.split(",", 2)[1] : "";
      resolve(encoded);
    };
    reader.readAsDataURL(file);
  });
}

function uploadResumeFile(file, onProgress) {
  return new Promise(async (resolve, reject) => {
    let content;
    try {
      content = await fileToBase64(file, onProgress);
    } catch (error) {
      reject(error);
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/resume/upload", true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(60 + Math.round((event.loaded / event.total) * 40));
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed. Is the local server still running?"));
    xhr.onload = () => {
      let payload = {};
      try { payload = JSON.parse(xhr.responseText || "{}"); } catch (error) { payload = {}; }
      if (xhr.status >= 200 && xhr.status < 300 && payload.ok !== false) {
        resolve(payload);
      } else {
        const error = new Error(payload.error || `Upload failed (${xhr.status})`);
        error.payload = payload;
        error.status = xhr.status;
        reject(error);
      }
    };
    xhr.send(JSON.stringify({ filename: file.name, content }));
  });
}

function validateResumeFile(file) {
  if (!file) return "Choose a resume file first.";
  const name = String(file.name || "");
  const ext = name.includes(".") ? name.slice(name.lastIndexOf(".")).toLowerCase() : "";
  if (![".pdf", ".docx", ".txt", ".md"].includes(ext)) {
    return "Unsupported file type. Upload a PDF, DOCX, TXT, or MD file.";
  }
  if (file.size === 0) return "The selected file is empty.";
  if (file.size > 10 * 1024 * 1024) return "File is too large. The maximum size is 10 MB.";
  if (name.includes("/") || name.includes("\\") || name.includes("..")) {
    return "The filename contains invalid path characters.";
  }
  return "";
}

/* ---------------------------------------------------------------- startup */

async function boot() {
  setPill("Loading", "pill-neutral");
  try {
    const startup = await api("GET", "/api/startup");
    state.startup = startup;
    if (startup.screen === "main") {
      renderMain("dashboard");
    } else if (startup.screen === "recovery") {
      renderRecovery(startup);
    } else {
      state.onboardingStep = startup.step || "welcome";
      renderOnboarding();
    }
  } catch (error) {
    clear(view);
    view.appendChild(el("section", { class: "card" }, [
      el("h1", { text: "Could not start Job Agent" }),
      inlineAlert(errorMessage(error), "error"),
      button("Retry", "button", () => boot()),
    ]));
  }
}

function renderRecovery(startup) {
  state.screen = "recovery";
  setPill("Profile invalid", "pill-invalid");
  clear(view);
  const card = el("section", { class: "card" }, [
    el("h1", { text: "Profile needs attention" }),
    inlineAlert(startup.message || "profile.json is invalid", "error"),
    el("h2", { text: "What you can do next" }),
    el("ol", { class: "hero-list" }, (startup.next_steps || []).map((step) => el("li", { text: step }))),
    el("p", { class: "muted small", text: "Job Agent never overwrites or silently repairs an existing profile." }),
    el("div", { class: "row" }, [
      button("Retry startup check", "button", () => boot()),
    ]),
  ]);
  if (Array.isArray(startup.errors) && startup.errors.length) {
    card.insertBefore(el("div", { class: "alert alert-warning" }, [
      el("strong", { text: "Validation errors" }),
      el("ul", { class: "hero-list" }, startup.errors.map((item) => el("li", { text: item }))),
    ]), card.children[2] || null);
  }
  view.appendChild(card);
}

/* ---------------------------------------------------------------- onboarding shell */

function renderOnboarding() {
  state.screen = "onboarding";
  const step = state.onboardingStep || "welcome";
  setPill("Onboarding", "pill-primary");
  clear(view);
  const shell = el("div", { class: "onboarding-shell" });
  if (step !== "welcome") {
    const current = STEP_INDEX[step] === undefined ? 0 : STEP_INDEX[step];
    const steps = el("ol", { class: "steps", attrs: { "aria-label": "Onboarding progress" } },
      ONBOARDING_STEPS.map((item, index) => {
        const cls = index < current ? "step step-done" : index === current ? "step step-current" : "step";
        return el("li", { class: cls, attrs: index === current ? { "aria-current": "step" } : {} }, [
          el("span", { class: "step-number", text: String(index + 1) }),
          el("span", { text: item.label }),
        ]);
      }));
    shell.appendChild(steps);
  }
  view.appendChild(shell);
  const stepRenderers = {
    welcome: renderWelcomeStep,
    resume: renderResumeStep,
    review: renderReviewStep,
    profile: renderProfileStep,
    answers: renderAnswersStep,
    preferences: renderPreferencesStep,
    readiness: renderReadinessStep,
  };
  const renderer = stepRenderers[step] || renderWelcomeStep;
  renderer(shell);
}

function renderWelcomeStep(container) {
  const errorMount = el("div");
  const continueButton = button("Create local profile & continue", "button", async () => {
    clear(errorMount);
    continueButton.disabled = true;
    continueButton.textContent = "Preparing…";
    try {
      const payload = await api("POST", "/api/onboarding/init");
      state.startup = payload.startup || await api("GET", "/api/startup");
      state.onboardingStep = state.startup.step && state.startup.step !== "welcome"
        ? state.startup.step : "resume";
      showToast("Local profile prepared. Nothing was overwritten.", "success");
      renderOnboarding();
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      continueButton.disabled = false;
      continueButton.textContent = "Create local profile & continue";
    }
  });
  container.appendChild(el("section", { class: "card hero" }, [
    el("h1", { text: "Welcome to Job Agent" }),
    el("p", { text: "Job Agent helps you organize your profile, reuse approved application answers, evaluate complete job descriptions, and prepare tailored applications from your real experience." }),
    el("ul", { class: "hero-list" }, [
      el("li", { text: "Everything stays local on this computer in your private profile folder." }),
      el("li", { text: "Your resume is never sent to an external service, and nothing is uploaded without your action." }),
      el("li", { text: "You review and confirm extracted profile information before it is saved as verified." }),
      el("li", { text: "Application submission always requires your explicit approval." }),
    ]),
    el("p", { class: "muted small", text: "This first step creates the local profile folders, an empty profile skeleton, and an empty Answer Bank only if they do not already exist." }),
    errorMount,
    el("div", { class: "row" }, [continueButton]),
  ]));
  container.appendChild(el("p", {
    class: "footer-note",
    text: "Privacy: personal data is stored under the Git-ignored profile root. No credentials or secrets are displayed in this UI.",
  }));
}

/* ---------------------------------------------------------------- resume upload */

function renderResumeStep(container) {
  const card = el("section", { class: "card" });
  card.appendChild(el("h1", { text: "Add your master resume" }));
  card.appendChild(el("p", { text: "Upload your current master resume. Job Agent extracts the available information into a review draft—nothing is saved to your confirmed profile until you review and confirm it." }));
  card.appendChild(el("div", { class: "alert alert-info" }, [
    el("strong", { text: "Local processing only. " }),
    document.createTextNode("Accepted formats: PDF, DOCX, TXT, MD. Maximum size 10 MB. Your original resume is preserved as the master resume and is never overwritten."),
  ]));
  const resumeInfo = state.startup && state.startup.resume_status ? state.startup.resume_status : {};
  if (Array.isArray(resumeInfo.master_resume_names) && resumeInfo.master_resume_names.length) {
    card.appendChild(el("div", { class: "alert alert-warning" }, [
      el("strong", { text: "Existing master resume: " }),
      document.createTextNode(resumeInfo.master_resume_names.join(", ") + ". Uploading another file will not overwrite it."),
    ]));
  }
  if (resumeInfo.unconfirmed_review) {
    card.appendChild(el("div", { class: "alert alert-warning" }, [
      document.createTextNode("A resume review from an earlier upload is waiting for confirmation. "),
      button("Continue to review", "button button-secondary button-small", () => {
        state.onboardingStep = "review";
        renderOnboarding();
      }),
    ]));
  }
  const errorMount = el("div");
  const fileInput = el("input", {
    type: "file",
    attrs: { accept: ".pdf,.docx,.txt,.md", "aria-label": "Resume file" },
  });
  const fileInfo = el("p", { class: "small muted", text: "No file selected." });
  const progress = el("progress", { class: "progress", attrs: { max: 100, value: 0 }, hidden: true });
  const progressText = el("p", { class: "small muted", hidden: true });
  const uploadButton = button("Upload resume", "button", () => {}, { disabled: true });
  let selectedFile = null;
  fileInput.addEventListener("change", () => {
    clear(errorMount);
    selectedFile = fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
    if (!selectedFile) {
      fileInfo.textContent = "No file selected.";
      uploadButton.disabled = true;
      return;
    }
    const validation = validateResumeFile(selectedFile);
    fileInfo.textContent = `${selectedFile.name} — ${(selectedFile.size / 1024).toFixed(1)} KB`;
    if (validation) {
      errorMount.appendChild(inlineAlert(validation, "error"));
      uploadButton.disabled = true;
    } else {
      uploadButton.disabled = false;
    }
  });
  uploadButton.addEventListener("click", async () => {
    clear(errorMount);
    const validation = validateResumeFile(selectedFile);
    if (validation) {
      errorMount.appendChild(inlineAlert(validation, "error"));
      return;
    }
    uploadButton.disabled = true;
    uploadButton.textContent = "Uploading…";
    progress.hidden = false;
    progressText.hidden = false;
    progress.value = 0;
    progressText.textContent = "Reading and securely processing your resume…";
    try {
      await uploadResumeFile(selectedFile, (percent) => {
        progress.value = percent;
        progressText.textContent = `Uploading… ${percent}%`;
      });
      progress.value = 100;
      progressText.textContent = "Resume processed. Opening review…";
      try {
        state.startup = await api("GET", "/api/startup");
      } catch (error) { /* startup refresh is optional */ }
      showToast("Resume extracted. Review the extracted information before confirming.", "success");
      state.onboardingStep = "review";
      renderOnboarding();
    } catch (error) {
      progress.hidden = true;
      progressText.hidden = true;
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      uploadButton.disabled = false;
      uploadButton.textContent = "Upload resume";
    }
  });
  card.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Resume file" }),
    fileInput,
    fileInfo,
  ]));
  card.appendChild(progress);
  card.appendChild(progressText);
  card.appendChild(errorMount);
  card.appendChild(el("div", { class: "row" }, [uploadButton]));
  container.appendChild(card);
  container.appendChild(el("p", {
    class: "footer-note",
    text: "Supported formats mirror the existing parser (PDF via pypdf, DOCX via standard XML extraction). Missing information is left blank—never invented.",
  }));
}

/* ---------------------------------------------------------------- resume review */

function normalizeExtracted(input) {
  const src = input && typeof input === "object" ? input : {};
  const identity = src.identity && typeof src.identity === "object" ? src.identity : {};
  const out = {
    identity: {},
    education: [],
    experience: [],
    skills: [],
    projects: [],
    certifications: [],
    employers: [],
    job_titles: [],
    employment_dates: [],
    professional_experience: [],
    missing_sections: [],
  };
  for (const key of ["legal_name", "email", "phone", "location", "linkedin", "portfolio"]) {
    out.identity[key] = typeof identity[key] === "string" ? identity[key] : "";
  }
  for (const key of ["education", "skills", "projects", "certifications", "employers", "job_titles", "employment_dates", "professional_experience", "missing_sections"]) {
    if (Array.isArray(src[key])) out[key] = src[key].map((item) => String(item));
  }
  if (Array.isArray(src.experience)) {
    out.experience = src.experience.map((entry) => {
      if (typeof entry === "string") {
        return { title: entry, employer: "", dates: "", details: [] };
      }
      const item = entry && typeof entry === "object" ? entry : {};
      return {
        title: typeof item.title === "string" ? item.title : "",
        employer: typeof item.employer === "string" ? item.employer : "",
        dates: typeof item.dates === "string" ? item.dates : "",
        details: Array.isArray(item.details) ? item.details.map(String) : [],
      };
    });
  }
  return out;
}

function listEditor(parent, label, items, onChange, optional = false) {
  const wrap = el("div", { class: "field" }, [
    el("span", { class: "field-label", text: label + (optional ? " (optional)" : "") }),
  ]);
  const list = el("div", { class: "stack" });
  const render = () => {
    clear(list);
    if (!items.length) {
      list.appendChild(el("p", { class: "small muted", text: "None extracted. Add only information that is genuinely yours." }));
    }
    items.forEach((value, index) => {
      const input = el("input", { type: "text", value: value, attrs: { "aria-label": `${label} item ${index + 1}` } });
      input.addEventListener("input", () => { items[index] = input.value; onChange(); });
      const remove = button("Remove", "button button-danger button-small", () => {
        items.splice(index, 1);
        onChange();
        render();
      });
      list.appendChild(el("div", { class: "row" }, [el("div", { class: "spacer" }, [input]), remove]));
    });
    list.appendChild(el("div", { class: "row" }, [
      button("Add item", "button button-secondary button-small", () => {
        items.push("");
        onChange();
        render();
      }),
    ]));
  };
  render();
  wrap.appendChild(list);
  parent.appendChild(wrap);
}

function buildReviewForm(container, artifact, extracted) {
  clear(container);
  container.appendChild(el("div", { class: "alert alert-warning" }, [
    el("strong", { text: "Unconfirmed extraction. " }),
    document.createTextNode("These details were extracted from your resume and are not verified yet. Edit or remove anything incorrect, then confirm explicitly."),
  ]));
  container.appendChild(el("h1", { text: "Review extracted information" }));
  container.appendChild(el("p", { class: "muted", text: "Fields are editable. Blank fields stay blank; nothing is invented or inferred. Work authorization, sponsorship, salary, and legal eligibility are never inferred from your resume." }));
  if (Array.isArray(extracted.missing_sections) && extracted.missing_sections.length) {
    container.appendChild(el("p", { class: "small muted", text: "Sections not found in the resume: " + extracted.missing_sections.join(", ") }));
  }

  const contactSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Contact information" })]);
  const grid = el("div", { class: "grid grid-2" });
  const contactFields = [
    ["legal_name", "Full legal name", false],
    ["email", "Email", false],
    ["phone", "Phone", false],
    ["location", "Location (optional)", true],
    ["linkedin", "LinkedIn URL (optional)", true],
    ["portfolio", "Portfolio/website (optional)", true],
  ];
  for (const [key, label, optional] of contactFields) {
    const input = el("input", { type: key === "email" ? "email" : "text", value: extracted.identity[key] || "" });
    input.addEventListener("input", () => { extracted.identity[key] = input.value; });
    const optionalLabel = optional && !label.toLowerCase().includes("optional") ? " (optional)" : "";
    grid.appendChild(el("div", { class: "field" }, [
      el("label", { text: label + optionalLabel }),
      input,
    ]));
  }
  contactSection.appendChild(grid);
  container.appendChild(contactSection);

  const expSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Experience: employers, titles, and dates" })]);
  const expMount = el("div");
  const renderExperience = () => {
    clear(expMount);
    if (!extracted.experience.length) {
      expMount.appendChild(el("p", { class: "small muted", text: "No experience entries extracted. Add only real roles you want on your profile." }));
    }
    extracted.experience.forEach((entry, index) => {
      const title = el("input", { type: "text", value: entry.title || "" });
      title.addEventListener("input", () => { entry.title = title.value; });
      const employer = el("input", { type: "text", value: entry.employer || "" });
      employer.addEventListener("input", () => { entry.employer = employer.value; });
      const dates = el("input", { type: "text", value: entry.dates || "" });
      dates.addEventListener("input", () => { entry.dates = dates.value; });
      const details = el("textarea", { value: (entry.details || []).join("\n") });
      details.addEventListener("input", () => {
        entry.details = details.value.split("\n").map((line) => line.trim()).filter(Boolean);
      });
      const remove = button("Remove role", "button button-danger button-small", () => {
        extracted.experience.splice(index, 1);
        renderExperience();
      });
      expMount.appendChild(el("div", { class: "entry-card" }, [
        el("div", { class: "row-between" }, [el("h3", { text: `Role ${index + 1}` }), remove]),
        el("div", { class: "grid grid-2" }, [
          el("div", { class: "field" }, [el("label", { text: "Job title" }), title]),
          el("div", { class: "field" }, [el("label", { text: "Employer" }), employer]),
          el("div", { class: "field" }, [el("label", { text: "Employment dates" }), dates]),
        ]),
        el("div", { class: "field" }, [
          el("label", { text: "Responsibilities / highlights (one per line)" }),
          details,
        ]),
      ]));
    });
    expMount.appendChild(el("div", { class: "row" }, [
      button("Add role", "button button-secondary button-small", () => {
        extracted.experience.push({ title: "", employer: "", dates: "", details: [] });
        renderExperience();
      }),
    ]));
  };
  renderExperience();
  expSection.appendChild(expMount);
  container.appendChild(expSection);

  const skillsSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Technical skills" })]);
  listEditor(skillsSection, "Skills", extracted.skills, () => {});
  container.appendChild(skillsSection);

  const eduSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Education" })]);
  listEditor(eduSection, "Education", extracted.education, () => {});
  container.appendChild(eduSection);

  const projSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Projects" })]);
  listEditor(projSection, "Projects", extracted.projects, () => {}, true);
  container.appendChild(projSection);

  const certSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Certifications" })]);
  listEditor(certSection, "Certifications", extracted.certifications, () => {}, true);
  container.appendChild(certSection);

  const errorMount = el("div");
  const saveDraftButton = button("Save draft", "button button-secondary", async () => {
    clear(errorMount);
    saveDraftButton.disabled = true;
    try {
      const result = await api("PUT", "/api/resume/review", { extracted });
      extracted = normalizeExtracted(result.artifact.extracted);
      state.reviewDraft = extracted;
      buildReviewForm(container, result.artifact, extracted);
      showToast("Review draft saved. It is still unconfirmed.", "success");
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      saveDraftButton.disabled = false;
    }
  });
  const confirmButton = button("Confirm profile details", "button", async () => {
    clear(errorMount);
    confirmButton.disabled = true;
    confirmButton.textContent = "Saving confirmed profile…";
    try {
      await api("PUT", "/api/resume/review", { extracted });
      const result = await api("POST", "/api/resume/confirm", { approve: true });
      state.startup = result.startup || await api("GET", "/api/startup");
      state.reviewDraft = null;
      showToast("Profile confirmed. You can continue to the Answer Bank.", "success");
      state.onboardingStep = state.startup.profile_ready ? "answers" : "profile";
      renderOnboarding();
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      confirmButton.disabled = false;
      confirmButton.textContent = "Confirm profile details";
    }
  });
  container.appendChild(el("div", { class: "card" }, [
    errorMount,
    el("div", { class: "row" }, [saveDraftButton, confirmButton]),
    el("p", { class: "footer-note", text: "Saving a draft keeps the extraction unconfirmed. Confirming explicitly saves these reviewed fields to your profile and marks the review confirmed." }),
  ]));
}

async function renderReviewStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  const card = el("section", { class: "card" }, [el("h1", { text: "Resume review" }), loadingBlock("Loading extraction…")]);
  mount.appendChild(card);
  try {
    const data = await api("GET", "/api/resume/review");
    clear(card);
    if (!data.present || !data.artifact) {
      card.appendChild(el("p", { text: "No resume review is available yet." }));
      card.appendChild(el("div", { class: "row" }, [
        button("Upload a resume", "button", () => { state.onboardingStep = "resume"; renderOnboarding(); }),
      ]));
      return;
    }
    if (data.artifact.confirmed) {
      const extracted = normalizeExtracted(data.artifact.extracted);
      card.appendChild(el("h1", { text: "Resume review confirmed" }));
      card.appendChild(el("div", { class: "alert alert-success", text: "These reviewed fields have been saved to your confirmed profile. You can edit profile details later in Profile Settings." }));
      card.appendChild(el("p", { class: "small muted", text: `Confirmed name: ${extracted.identity.legal_name || "(not set)"} · Skills: ${extracted.skills.length} · Roles: ${extracted.experience.length}` }));
      card.appendChild(el("div", { class: "row" }, [
        button("Continue to Answer Bank", "button", () => {
          state.onboardingStep = state.startup && state.startup.profile_ready ? "answers" : "profile";
          renderOnboarding();
        }),
        button("Edit profile settings", "button button-secondary", () => {
          state.onboardingStep = "profile";
          renderOnboarding();
        }),
      ]));
      return;
    }
    const extracted = normalizeExtracted(data.artifact.extracted);
    state.reviewDraft = extracted;
    clear(mount);
    buildReviewForm(mount, data.artifact, extracted);
  } catch (error) {
    clear(card);
    card.appendChild(el("h1", { text: "Resume review" }));
    card.appendChild(inlineAlert(errorMessage(error), "error"));
    card.appendChild(el("div", { class: "row" }, [
      button("Retry", "button", () => { state.onboardingStep = "review"; renderOnboarding(); }),
      button("Back to upload", "button button-secondary", () => { state.onboardingStep = "resume"; renderOnboarding(); }),
    ]));
  }
}

/* ---------------------------------------------------------------- profile form (onboarding step + settings) */

async function renderProfileForm(container, options) {
  const { onboarding = false } = options || {};
  clear(container);
  container.appendChild(loadingBlock("Loading profile…"));
  let data;
  try {
    data = await api("GET", "/api/profile");
  } catch (error) {
    clear(container);
    container.appendChild(inlineAlert(errorMessage(error), "error"));
    return;
  }
  clear(container);
  if (!data.exists || !data.valid || !data.profile) {
    container.appendChild(el("h1", { text: onboarding ? "Complete your profile" : "Profile Settings" }));
    container.appendChild(inlineAlert("Profile could not be loaded. " + (data.errors || []).join("; "), "error"));
    return;
  }
  const draft = JSON.parse(JSON.stringify(data.profile));
  draft.identity = draft.identity && typeof draft.identity === "object" ? draft.identity : {};
  draft.work_authorization = draft.work_authorization && typeof draft.work_authorization === "object" ? draft.work_authorization : {};

  container.appendChild(el("h1", { text: onboarding ? "Complete your profile" : "Profile Settings" }));
  container.appendChild(el("p", { class: "muted", text: onboarding ? "Some required details are missing. Fill them in below; work authorization is never inferred from your resume." : "Update your confirmed profile information. Changes are validated before saving." }));

  const errorMount = el("div");
  const formCard = el("section", { class: "card" });

  formCard.appendChild(el("h2", { text: "Contact information" }));
  const idGrid = el("div", { class: "grid grid-2" });
  const idFields = [
    ["legal_name", "Full legal name", "text", false],
    ["email", "Email", "email", false],
    ["phone", "Phone", "text", false],
    ["location", "Location (optional)", "text", true],
    ["linkedin", "LinkedIn URL (optional)", "text", true],
    ["portfolio", "Portfolio/website (optional)", "text", true],
  ];
  for (const [key, label, type, optional] of idFields) {
    const input = el("input", { type, value: draft.identity[key] || "" });
    input.addEventListener("input", () => { draft.identity[key] = input.value; });
    const optionalLabel = optional && !label.toLowerCase().includes("optional") ? " (optional)" : "";
    idGrid.appendChild(el("div", { class: "field" }, [
      el("label", { text: label + optionalLabel }),
      input,
    ]));
  }
  formCard.appendChild(idGrid);

  formCard.appendChild(el("h2", { text: "Work authorization" }));
  formCard.appendChild(el("p", { class: "small muted", text: "Enter this explicitly yourself. It is never inferred, and you can leave sensitive details blank until you need them." }));
  const authGrid = el("div", { class: "grid grid-2" });
  const statusField = el("input", { type: "text", value: draft.work_authorization.status || "", attrs: { placeholder: "e.g., US citizen / green card / visa type" } });
  statusField.addEventListener("input", () => { draft.work_authorization.status = statusField.value; });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Work authorization status" }), statusField]));
  const visaField = el("input", { type: "text", value: draft.work_authorization.visa_type || "", attrs: { placeholder: "Optional" } });
  visaField.addEventListener("input", () => { draft.work_authorization.visa_type = visaField.value; });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Visa type (optional)" }), visaField]));
  const expiryField = el("input", { type: "text", value: draft.work_authorization.expiry || "", attrs: { placeholder: "Optional" } });
  expiryField.addEventListener("input", () => { draft.work_authorization.expiry = expiryField.value; });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Expiry (optional)" }), expiryField]));
  const boolSelect = (key, label) => {
    const current = draft.work_authorization[key];
    const select = el("select", {}, [
      el("option", { value: "", text: "Not specified", selected: current === undefined || current === null || current === "" }),
      el("option", { value: "true", text: "Yes", selected: current === true || current === "true" }),
      el("option", { value: "false", text: "No", selected: current === false || current === "false" }),
    ]);
    select.addEventListener("change", () => {
      if (select.value === "true") draft.work_authorization[key] = true;
      else if (select.value === "false") draft.work_authorization[key] = false;
      else draft.work_authorization[key] = null;
    });
    return el("div", { class: "field" }, [el("label", { text: label }), select]);
  };
  authGrid.appendChild(boolSelect("sponsorship_now", "Sponsorship needed now (optional)"));
  authGrid.appendChild(boolSelect("sponsorship_future", "Sponsorship needed in future (optional)"));
  formCard.appendChild(authGrid);

  formCard.appendChild(el("h2", { text: "Skills and background" }));
  const skillsArea = el("textarea", { value: (Array.isArray(draft.skills) ? draft.skills : []).join("\n"), attrs: { placeholder: "One skill per line" } });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Technical skills (one per line, optional)" }),
    skillsArea,
  ]));
  const educationArea = el("textarea", { value: (Array.isArray(draft.education) ? draft.education : []).join("\n"), attrs: { placeholder: "One education entry per line" } });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Education (one per line, optional)" }),
    educationArea,
  ]));
  const projectsArea = el("textarea", { value: (Array.isArray(draft.projects) ? draft.projects : []).join("\n"), attrs: { placeholder: "One project per line" } });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Projects (one per line, optional)" }),
    projectsArea,
  ]));
  const certArea = el("textarea", { value: (Array.isArray(draft.certifications) ? draft.certifications : []).join("\n"), attrs: { placeholder: "One certification per line" } });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Certifications (one per line, optional)" }),
    certArea,
  ]));
  const experienceArea = el("textarea", { value: JSON.stringify(Array.isArray(draft.experience) ? draft.experience : [], null, 2), attrs: { rows: 8, spellcheck: "false" } });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Experience entries (JSON array, optional)" }),
    el("span", { class: "hint", text: "Each entry supports title, employer, dates, and details (list of strings). Edit from your confirmed master resume only." }),
    experienceArea,
  ]));

  const saveButton = button("Save profile", "button", async () => {
    clear(errorMount);
    let experience;
    try {
      experience = JSON.parse(experienceArea.value || "[]");
      if (!Array.isArray(experience)) throw new Error("Experience must be a JSON array.");
    } catch (error) {
      errorMount.appendChild(inlineAlert("Experience JSON is invalid: " + error.message, "error"));
      return;
    }
    const payload = JSON.parse(JSON.stringify(draft));
    payload.identity = Object.fromEntries(Object.entries(payload.identity).map(([k, v]) => [k, String(v || "").trim()]));
    payload.work_authorization = Object.fromEntries(Object.entries(payload.work_authorization).map(([k, v]) => [k, typeof v === "string" ? v.trim() : v]));
    payload.skills = skillsArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.education = educationArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.projects = projectsArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.certifications = certArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.experience = experience;
    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    try {
      const saved = await api("PUT", "/api/profile", payload);
      state.startup = saved.startup || state.startup;
      showToast("Profile saved.", "success");
      if (onboarding) {
        const startup = await api("GET", "/api/startup");
        state.startup = startup;
        if (startup.profile_ready) {
          state.onboardingStep = "answers";
          renderOnboarding();
          return;
        }
      }
      renderProfileForm(container, options);
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      saveButton.disabled = false;
      saveButton.textContent = "Save profile";
    }
  });
  formCard.appendChild(errorMount);
  formCard.appendChild(el("div", { class: "row" }, [saveButton]));
  container.appendChild(formCard);
}

async function renderProfileStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  await renderProfileForm(mount, { onboarding: true });
}

/* ---------------------------------------------------------------- Answer Bank manager */

function renderAnswerBankManager(container, options = {}) {
  clear(container);
  const local = {
    answers: [],
    summary: null,
    filter: "all",
    search: "",
    editingQuestion: null,
    editingValue: "",
    loading: true,
    error: "",
  };
  const summaryMount = el("div", { class: "row" });
  const messageMount = el("div");
  const searchInput = el("input", { type: "search", attrs: { placeholder: "Search questions or answers…", "aria-label": "Search answer bank" } });
  const filterButtons = [
    ["all", "All"],
    ["needs_review", "Needs review"],
    ["approved", "Approved"],
    ["restricted", "Restricted"],
  ].map(([key, label]) => {
    const btn = button(label, "button button-secondary button-small", () => {
      local.filter = key;
      updateFilterButtons();
      renderList();
    });
    btn.dataset.filter = key;
    return btn;
  });
  function updateFilterButtons() {
    filterButtons.forEach((btn) => {
      btn.className = btn.dataset.filter === local.filter
        ? "button button-small" : "button button-secondary button-small";
    });
  }
  const questionInput = el("input", { type: "text", attrs: { placeholder: "e.g., Will you require sponsorship?" } });
  const answerInput = el("textarea", { attrs: { placeholder: "Your answer" } });
  const addButton = button("Add answer", "button", async () => {
    clear(messageMount);
    const question = questionInput.value.trim();
    const answer = answerInput.value.trim();
    if (!question || !answer) {
      messageMount.appendChild(inlineAlert("Enter both a question and an answer.", "error"));
      return;
    }
    addButton.disabled = true;
    try {
      const result = await api("POST", "/api/answers", { question, answer });
      questionInput.value = "";
      answerInput.value = "";
      showToast(result.answer && result.answer.status === "restricted"
        ? "Saved as restricted. This legal/sensitive question requires per-use confirmation."
        : "Answer saved as needs review. Approve it explicitly before automatic reuse.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    } finally {
      addButton.disabled = false;
    }
  });
  const listMount = el("div");
  const filterMount = el("div", { class: "row" }, [searchInput, ...filterButtons]);
  searchInput.addEventListener("input", () => {
    local.search = searchInput.value.trim().toLowerCase();
    renderList();
  });

  function visibleAnswers() {
    return local.answers.filter((item) => {
      if (local.filter !== "all" && item.status !== local.filter) return false;
      if (!local.search) return true;
      return `${item.question} ${item.answer}`.toLowerCase().includes(local.search);
    });
  }

  function renderSummary() {
    clear(summaryMount);
    if (!local.summary) return;
    const info = local.summary;
    summaryMount.appendChild(el("span", { class: "pill pill-neutral", text: `${info.answer_count || 0} total` }));
    summaryMount.appendChild(el("span", { class: "pill pill-approved", text: `${info.approved_count || 0} approved` }));
    summaryMount.appendChild(el("span", { class: "pill pill-review", text: `${info.needs_review_count || 0} need review` }));
    summaryMount.appendChild(el("span", { class: "pill pill-restricted", text: `${info.restricted_count || 0} restricted` }));
  }

  async function approveAnswer(question) {
    clear(messageMount);
    try {
      await api("POST", "/api/answers/approve", { question });
      showToast("Answer approved for reuse.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }

  async function revokeAnswer(question) {
    clear(messageMount);
    try {
      await api("POST", "/api/answers/revoke", { question });
      showToast("Approval revoked. The answer needs review again.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }

  async function deleteAnswer(question) {
    if (!window.confirm("Delete this saved answer? This cannot be undone.")) return;
    clear(messageMount);
    try {
      await api("DELETE", "/api/answers", { question });
      showToast("Answer deleted.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }

  function renderList() {
    clear(listMount);
    if (local.loading) {
      listMount.appendChild(el("p", { class: "muted", text: "Loading Answer Bank…" }));
      return;
    }
    if (local.error) {
      listMount.appendChild(inlineAlert(local.error, "error"));
      return;
    }
    const visible = visibleAnswers();
    if (!visible.length) {
      listMount.appendChild(el("div", { class: "placeholder-box" }, [
        el("p", { text: local.answers.length ? "No answers match this search or filter." : "Your Answer Bank is empty. Add a common application question and answer above. You can skip this step and add answers later." }),
      ]));
      return;
    }
    for (const item of visible) {
      const status = item.status || "needs_review";
      const badge = el("span", { class: `pill ${STATUS_CLASSES[status] || "pill-neutral"}`, text: status.replace("_", " ") });
      const meta = el("div", { class: "meta-row" }, [badge]);
      if (item.created_at) meta.appendChild(el("span", { text: `Created ${formatDate(item.created_at)}` }));
      if (item.updated_at) meta.appendChild(el("span", { text: `Updated ${formatDate(item.updated_at)}` }));
      const actions = el("div", { class: "row" });
      if (status === "needs_review") {
        actions.appendChild(button("Approve", "button button-small", () => approveAnswer(item.question)));
      }
      if (status === "approved") {
        actions.appendChild(button("Revoke approval", "button button-secondary button-small", () => revokeAnswer(item.question)));
      }
      if (status === "restricted") {
        const disabled = button("Approve", "button button-secondary button-small", () => {}, { disabled: true });
        disabled.title = "Restricted questions require explicit per-use confirmation and cannot be approved for automatic reuse.";
        actions.appendChild(disabled);
        actions.appendChild(el("span", { class: "small", text: "Restricted — requires explicit per-use confirmation" }));
      }
      actions.appendChild(button("Edit", "button button-secondary button-small", () => {
        local.editingQuestion = item.question;
        local.editingValue = item.answer;
        renderList();
      }));
      actions.appendChild(button("Delete", "button button-danger button-small", () => deleteAnswer(item.question)));
      const card = el("article", { class: "answer-card" });
      card.appendChild(el("div", { class: "answer-question", text: item.question }));
      if (local.editingQuestion === item.question) {
        const editor = el("textarea", { value: local.editingValue, attrs: { "aria-label": "Edit answer" } });
        editor.addEventListener("input", () => { local.editingValue = editor.value; });
        card.appendChild(editor);
        const saveEdit = button("Save changes", "button button-small", async () => {
          clear(messageMount);
          if (!local.editingValue.trim()) {
            messageMount.appendChild(inlineAlert("Answer must not be empty.", "error"));
            return;
          }
          try {
            await api("PUT", "/api/answers", { question: item.question, answer: local.editingValue });
            local.editingQuestion = null;
            local.editingValue = "";
            showToast("Answer updated. It needs review again before reuse.", "success");
            await refresh();
          } catch (error) {
            messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
          }
        });
        const cancelEdit = button("Cancel", "button button-secondary button-small", () => {
          local.editingQuestion = null;
          local.editingValue = "";
          renderList();
        });
        card.appendChild(el("div", { class: "row" }, [saveEdit, cancelEdit]));
      } else {
        card.appendChild(el("div", { class: "answer-value", text: item.answer }));
      }
      if (status === "restricted") {
        card.appendChild(el("p", { class: "small", text: item.reason || "Legal/sensitive question requires explicit per-use confirmation." }));
      }
      card.appendChild(meta);
      card.appendChild(actions);
      listMount.appendChild(card);
    }
  }

  async function refresh() {
    try {
      const data = await api("GET", "/api/answers");
      local.answers = data.answers || [];
      local.summary = data.summary || null;
      local.loading = false;
      local.error = "";
      renderSummary();
      renderList();
    } catch (error) {
      local.loading = false;
      local.error = errorMessage(error);
      renderList();
    }
  }

  if (options.title) container.appendChild(el("h1", { text: options.title }));
  if (options.intro) container.appendChild(el("p", { class: "muted", text: options.intro }));
  container.appendChild(el("section", { class: "card card-tight" }, [
    el("div", { class: "row-between" }, [el("h2", { text: "Answer Bank" }), summaryMount]),
    el("p", { class: "small muted", text: "Approved answers may be reused when sufficiently relevant. New or edited answers start as needs review. Restricted legal/immigration/sensitive questions require explicit per-use confirmation and cannot be approved for automatic reuse." }),
    messageMount,
    el("div", { class: "grid grid-2" }, [
      el("div", { class: "field" }, [el("label", { text: "Question" }), questionInput]),
      el("div", { class: "field" }, [el("label", { text: "Answer" }), answerInput]),
    ]),
    el("div", { class: "row" }, [addButton]),
  ]));
  container.appendChild(el("div", { class: "row" }, [filterMount]));
  container.appendChild(listMount);
  if (options.onContinue) {
    container.appendChild(el("div", { class: "row" }, [
      button(options.continueLabel || "Continue", "button", options.onContinue),
    ]));
  }
  updateFilterButtons();
  refresh();
}

function renderAnswersStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  renderAnswerBankManager(mount, {
    title: "Step 3 — Answer Bank",
    intro: "Reusable answers for common application questions. You can skip this step and manage answers later from the main navigation.",
    continueLabel: "Continue to preferences",
    onContinue: () => { state.onboardingStep = "preferences"; renderOnboarding(); },
  });
}

/* ---------------------------------------------------------------- preferences form */

async function renderPreferencesForm(container, options = {}) {
  const { onboarding = false, onContinue = null } = options;
  clear(container);
  container.appendChild(loadingBlock("Loading preferences…"));
  let data;
  try {
    data = await api("GET", "/api/preferences");
  } catch (error) {
    clear(container);
    container.appendChild(inlineAlert(errorMessage(error), "error"));
    return;
  }
  clear(container);
  const draft = JSON.parse(JSON.stringify(data.preferences || {}));
  if (onboarding) container.appendChild(el("h1", { text: "Step 4 — Job preferences" }));
  else container.appendChild(el("h1", { text: "Job Preferences" }));
  container.appendChild(el("p", { class: "muted", text: "All fields are optional. No defaults are invented; leave anything blank that you have not configured. Invalid values are rejected before saving." }));
  const errorMount = el("div");
  const messageMount = el("div");
  const formCard = el("section", { class: "card" });

  const listField = (key, label, placeholder, lines = false) => {
    const value = Array.isArray(draft[key]) ? draft[key].join(lines ? "\n" : ", ") : "";
    const input = lines
      ? el("textarea", { value, attrs: { placeholder } })
      : el("input", { type: "text", value, attrs: { placeholder } });
    input.dataset.prefKey = key;
    input.dataset.prefKind = "list";
    input.dataset.prefLines = lines ? "1" : "0";
    return el("div", { class: "field" }, [
      el("label", { text: `${label} (optional)` }),
      input,
    ]);
  };
  formCard.appendChild(listField("target_titles", "Target job titles", "e.g., ADAS Validation Engineer", true));
  formCard.appendChild(listField("locations", "Preferred locations", "e.g., Detroit, MI", true));
  formCard.appendChild(listField("work_modes", "Work modes", "e.g., remote, hybrid, onsite"));
  formCard.appendChild(listField("employment_types", "Employment types", "e.g., full-time, contract"));
  formCard.appendChild(listField("exclusions", "Exclusions", "e.g., manager roles, security clearance", true));

  const relocationSelect = el("select", {}, [
    el("option", { value: "", text: "Not specified" }),
    el("option", { value: "true", text: "Open to relocation" }),
    el("option", { value: "false", text: "Not open to relocation" }),
  ]);
  if (draft.relocation === true) relocationSelect.value = "true";
  else if (draft.relocation === false) relocationSelect.value = "false";
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Relocation preference (optional)" }),
    relocationSelect,
  ]));

  const salaryInput = el("input", {
    type: "text",
    value: draft.salary_floor === undefined || draft.salary_floor === null ? "" : String(draft.salary_floor),
    attrs: { placeholder: "Optional number or note" },
  });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Salary floor (optional)" }),
    salaryInput,
  ]));
  const simpleFields = [
    ["notice_period", "Notice period", "Optional, e.g., 2 weeks"],
    ["start_date", "Start date", "Optional, e.g., 2026-01-15"],
    ["cover_letter_tone", "Cover letter tone", "Optional, e.g., direct and specific"],
  ];
  const simpleInputs = {};
  for (const [key, label, placeholder] of simpleFields) {
    const input = el("input", {
      type: "text",
      value: typeof draft[key] === "string" ? draft[key] : "",
      attrs: { placeholder },
    });
    simpleInputs[key] = input;
    formCard.appendChild(el("div", { class: "field" }, [
      el("label", { text: `${label} (optional)` }),
      input,
    ]));
  }

  function splitList(value, lines) {
    return String(value || "").split(lines ? /\r?\n/ : /,/).map((item) => item.trim()).filter(Boolean);
  }

  const saveButton = button("Save preferences", "button", async () => {
    clear(errorMount);
    clear(messageMount);
    const payload = JSON.parse(JSON.stringify(draft));
    formCard.querySelectorAll("[data-pref-kind='list']").forEach((input) => {
      payload[input.dataset.prefKey] = splitList(input.value, input.dataset.prefLines === "1");
    });
    if (relocationSelect.value === "true") payload.relocation = true;
    else if (relocationSelect.value === "false") payload.relocation = false;
    else payload.relocation = null;
    const salary = salaryInput.value.trim();
    if (!salary) payload.salary_floor = null;
    else if (!Number.isNaN(Number(salary))) payload.salary_floor = Number(salary);
    else payload.salary_floor = salary;
    payload.notice_period = simpleInputs.notice_period.value.trim();
    payload.start_date = simpleInputs.start_date.value.trim();
    payload.cover_letter_tone = simpleInputs.cover_letter_tone.value.trim();
    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    try {
      const saved = await api("PUT", "/api/preferences", payload);
      Object.keys(draft).forEach((key) => delete draft[key]);
      Object.assign(draft, saved.preferences || {});
      showToast("Preferences saved.", "success");
      messageMount.appendChild(inlineAlert("Preferences saved and validated.", "success"));
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
    } finally {
      saveButton.disabled = false;
      saveButton.textContent = "Save preferences";
    }
  });
  formCard.appendChild(errorMount);
  formCard.appendChild(messageMount);
  formCard.appendChild(el("div", { class: "row" }, [saveButton]));
  container.appendChild(formCard);
  if (onboarding) {
    container.appendChild(el("div", { class: "row" }, [
      button("Continue to readiness", "button", onContinue || (() => {
        state.onboardingStep = "readiness";
        renderOnboarding();
      })),
    ]));
  }
}

function renderPreferencesStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  renderPreferencesForm(mount, {
    onboarding: true,
    onContinue: () => { state.onboardingStep = "readiness"; renderOnboarding(); },
  });
}

/* ---------------------------------------------------------------- readiness */

function renderReadinessPanel(container, report, options = {}) {
  clear(container);
  if (!report || !report.operations) {
    container.appendChild(el("p", { class: "muted", text: "Readiness information is unavailable." }));
    return;
  }
  const grid = el("div", { class: "readiness-grid" });
  for (const [key, label] of Object.entries(OPERATION_LABELS)) {
    const op = report.operations[key];
    if (!op) continue;
    const card = el("article", { class: "readiness-card" }, [
      el("div", { class: "card-head" }, [
        el("h3", { text: label }),
        statusBadge(op.status),
      ]),
      el("p", { text: op.message || "" }),
    ]);
    if (op.next_step) card.appendChild(el("p", { class: "small muted", text: "Next: " + op.next_step }));
    if (key === "tracker" && op.status === "Missing" && options.onTrackerInit) {
      card.appendChild(el("div", { class: "row" }, [
        button("Create empty tracker", "button button-secondary button-small", options.onTrackerInit),
      ]));
    }
    grid.appendChild(card);
  }
  container.appendChild(grid);
  if (Array.isArray(report.next_steps) && report.next_steps.length) {
    container.appendChild(el("div", { class: "card card-tight" }, [
      el("h2", { text: "Suggested next steps" }),
      el("ol", { class: "hero-list" }, report.next_steps.map((step) => el("li", { text: step }))),
    ]));
  }
}

async function renderReadinessStep(container) {
  container.appendChild(el("h1", { text: "Step 5 — Profile readiness" }));
  container.appendChild(el("p", { class: "muted", text: "Readiness is checked independently for each operation. Optional items do not block unrelated operations; unapproved answers are not ready for automatic reuse." }));
  const reportMount = el("div");
  container.appendChild(reportMount);
  const noticeMount = el("div");
  container.appendChild(noticeMount);
  const actionMount = el("div", { class: "row" });
  container.appendChild(actionMount);
  const errorMount = el("div");
  container.appendChild(errorMount);
  let startup = state.startup;
  async function load() {
    clear(reportMount);
    clear(noticeMount);
    clear(errorMount);
    reportMount.appendChild(loadingBlock("Checking readiness…"));
    try {
      const [reportData, startupData] = await Promise.all([
        api("GET", "/api/readiness"),
        api("GET", "/api/startup"),
      ]);
      state.startup = startupData;
      startup = startupData;
      clear(reportMount);
      renderReadinessPanel(reportMount, reportData.readiness, {
        onTrackerInit: async () => {
          try {
            await api("POST", "/api/tracker/init", {});
            showToast("Empty tracker created.", "success");
            await load();
          } catch (error) {
            showToast(errorMessage(error), "error");
          }
        },
      });
      clear(actionMount);
      actionMount.appendChild(button("Back to preferences", "button button-secondary", () => {
        state.onboardingStep = "preferences";
        renderOnboarding();
      }));
      actionMount.appendChild(button("Edit profile details", "button button-secondary", () => {
        state.onboardingStep = "profile";
        renderOnboarding();
      }));
      actionMount.appendChild(button("Refresh readiness", "button button-secondary", load));
      const minimumReady = Boolean(startup.profile_ready && startup.resume_ready);
      if (minimumReady) {
        actionMount.appendChild(button("Enter Job Agent", "button", () => {
          renderMain("dashboard");
        }));
      } else {
        noticeMount.appendChild(el("div", { class: "alert alert-warning" }, [
          document.createTextNode("Complete the profile and resume requirements above before entering the main application. Job scanning needs an approved company list, but optional Answer Bank/tracker items do not block unrelated operations."),
        ]));
      }
    } catch (error) {
      clear(reportMount);
      reportMount.appendChild(inlineAlert(errorMessage(error), "error"));
      clear(actionMount);
      actionMount.appendChild(button("Retry", "button", load));
    }
  }
  await load();
}

/* ---------------------------------------------------------------- main shell */

function renderMain(page = "dashboard") {
  state.screen = "main";
  state.mainPage = page;
  setPill("Profile ready", "pill-ready");
  clear(view);
  const layout = el("div", { class: "shell-layout" });
  const sidebar = el("aside", { class: "sidebar", attrs: { "aria-label": "Main navigation" } });
  const nav = el("nav", { class: "sidebar-nav" });
  for (const item of MAIN_NAV) {
    const btn = button(item.label, "nav-button" + (item.key === page ? " active" : ""), () => {
      if (item.key === "find-jobs") state.opportunityKey = null;
      renderMain(item.key);
    });
    if (item.key === page) btn.setAttribute("aria-current", "page");
    nav.appendChild(btn);
  }
  sidebar.appendChild(nav);
  const content = el("section", { class: "content-area" });
  layout.appendChild(sidebar);
  layout.appendChild(content);
  view.appendChild(layout);

  if (page === "dashboard") renderDashboardPage(content);
  else if (page === "find-jobs") {
    if (state.opportunityKey) renderOpportunityWorkspacePage(content, state.opportunityKey);
    else renderFindJobsPage(content);
  }
  else if (page === "applications") renderApplicationsPage(content);
  else if (page === "resume") renderMyResumePage(content);
  else if (page === "answers") {
    content.appendChild(el("h1", { text: "Answer Bank" }));
    const mount = el("div");
    content.appendChild(mount);
    renderAnswerBankManager(mount, {});
  } else if (page === "preferences") {
    renderPreferencesForm(content, {});
  } else if (page === "profile") {
    renderProfileForm(content, {});
  } else renderDashboardPage(content);
}

async function renderDashboardPage(content) {
  clear(content);
  content.appendChild(el("div", { class: "row-between" }, [
    el("h1", { text: "Dashboard" }),
    button("Refresh", "button button-secondary", () => renderDashboardPage(content)),
  ]));
  const mount = el("div");
  content.appendChild(mount);
  showLoadingMessage(mount, "Loading dashboard…");
  let data;
  try {
    data = await api("GET", "/api/dashboard");
  } catch (error) {
    clear(mount);
    mount.appendChild(inlineAlert(errorMessage(error), "error"));
    mount.appendChild(button("Retry", "button", () => renderDashboardPage(content)));
    return;
  }
  clear(mount);
  const opp = data.opportunities || {};
  const byTier = opp.by_tier || {};
  mount.appendChild(el("div", { class: "stat-grid" }, [
    statCard("Discovered opportunities", String(opp.total || 0)),
    statCard("Tier A", String(byTier.A || 0), "tier-a"),
    statCard("Tier B", String(byTier.B || 0), "tier-b"),
    statCard("Tier C", String(byTier.C || 0), "tier-c"),
    statCard("Incomplete JD", String(byTier.Incomplete || 0), "tier-incomplete"),
  ]));
  const workflowStates = (data.applications && data.applications.workflow) || {};
  const workflowCount = Object.values(workflowStates).reduce((total, count) => total + Number(count || 0), 0);
  const tracker = data.applications && data.applications.tracker;
  const appsCard = el("section", { class: "card" }, [
    el("h2", { text: "Applications" }),
    el("p", { class: "small muted", text: "Counts come only from saved workflow state and the Excel tracker. No metrics are fabricated." }),
  ]);
  if (!workflowCount && (!tracker || !tracker.total)) {
    appsCard.appendChild(el("div", { class: "placeholder-box" }, [
      el("p", { text: "No applications yet. Discover opportunities in Find Jobs, then prepare and track applications here." }),
      el("div", { class: "row" }, [button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); })]),
    ]));
  } else {
    const rows = [];
    for (const [stateName, count] of Object.entries(workflowStates)) {
      rows.push(el("li", { text: `${stateName || "Unknown"}: ${count}` }));
    }
    if (tracker && tracker.by_status) {
      for (const [status, count] of Object.entries(tracker.by_status)) {
        rows.push(el("li", { text: `Tracker ${status || "blank"}: ${count}` }));
      }
    }
    appsCard.appendChild(el("ul", { class: "evidence-list" }, rows));
  }
  appsCard.appendChild(el("p", {
    class: "small muted",
    text: tracker
      ? `Excel tracker: ${tracker.total || 0} row(s) recorded.`
      : `Excel tracker: ${(data.applications && data.applications.tracker_status) || "Missing"}. Create an empty tracker from readiness or My Applications when ready.`,
  }));
  mount.appendChild(appsCard);
  const discoveryCard = el("section", { class: "card" });
  renderLastDiscoverySummary(discoveryCard, data.last_discovery || {}, { onGoToFindJobs: () => renderMain("find-jobs") });
  mount.appendChild(discoveryCard);
  const reviewCard = el("section", { class: "card" }, [el("h2", { text: "Items requiring your review" })]);
  const items = data.review_items || [];
  if (!items.length) {
    reviewCard.appendChild(el("p", { class: "small muted", text: "Nothing requires review right now." }));
  } else {
    for (const item of items) {
      const row = el("div", { class: "review-item" }, [el("span", { text: item.label || item.kind || "Review item" })]);
      if (item.page) {
        row.appendChild(button(item.workflow_key ? "Open opportunity" : "Open", "button button-secondary button-small", () => {
          if (item.workflow_key) {
            state.opportunityKey = item.workflow_key;
            renderMain("find-jobs");
          } else {
            renderMain(item.page);
          }
        }));
      }
      reviewCard.appendChild(row);
    }
  }
  mount.appendChild(reviewCard);
  const followUpCard = el("section", { class: "card" }, [el("h2", { text: "Follow-ups due" })]);
  if (!data.follow_ups || !data.follow_ups.length) {
    followUpCard.appendChild(el("p", { class: "small muted", text: "No follow-ups are due based on tracker dates (Applied rows older than 7 days)." }));
  } else {
    followUpCard.appendChild(el("ul", { class: "evidence-list" }, data.follow_ups.map((item) => el("li", { text: `${item.company || "Unknown"} — applied ${item.applied || "date unknown"}` }))));
  }
  mount.appendChild(followUpCard);
  const activityCard = el("section", { class: "card" }, [el("h2", { text: "Recent workflow activity" })]);
  if (!data.recent_activity || !data.recent_activity.length) {
    activityCard.appendChild(el("p", { class: "small muted", text: "No workflow activity yet." }));
  } else {
    activityCard.appendChild(renderActivityList(data.recent_activity));
  }
  mount.appendChild(activityCard);
  const readinessMount = el("div");
  const readinessOptions = {
    onTrackerInit: async () => {
      try {
        await api("POST", "/api/tracker/init", {});
        showToast("Empty tracker created.", "success");
        renderDashboardPage(content);
      } catch (error) {
        showToast(errorMessage(error), "error");
      }
    },
  };
  const readinessCard = el("section", { class: "card" }, [
    el("div", { class: "row-between" }, [
      el("h2", { text: "Profile readiness" }),
      button("Refresh readiness", "button button-secondary button-small", async () => {
        try {
          const report = await api("GET", "/api/readiness");
          renderReadinessPanel(readinessMount, report.readiness, readinessOptions);
        } catch (error) {
          clear(readinessMount);
          readinessMount.appendChild(inlineAlert(errorMessage(error), "error"));
        }
      }),
    ]),
  ]);
  readinessCard.appendChild(readinessMount);
  renderReadinessPanel(readinessMount, data.readiness, readinessOptions);
  mount.appendChild(readinessCard);
}

async function renderFindJobsPage(content) {
  clear(content);
  content.appendChild(el("h1", { text: "Find Jobs" }));
  const messageMount = el("div");
  const configMount = el("div");
  const listMount = el("div");
  content.appendChild(messageMount);
  content.appendChild(configMount);
  content.appendChild(listMount);
  const local = {
    config: null,
    report: null,
    filters: { tier: "all", includeIncomplete: true, company: "all", search: "", sort: "rank" },
    discoveryOptions: { include_adjacent: false, max_days: 7 },
    running: false,
    error: "",
  };

  function renderConfigCard() {
    clear(configMount);
    if (!local.config) return;
    const config = local.config;
    const card = el("section", { class: "card" });
    card.appendChild(el("h2", { text: "Discovery" }));
    const companiesMount = el("div", { class: "sub-section" });
    renderApprovedCompanies(companiesMount, config, async () => { await refreshAll(); });
    card.appendChild(companiesMount);
    const prefs = config.preferences || {};
    const prefCard = el("div", { class: "sub-section" }, [
      el("h3", { text: "Preferences and exclusions applied" }),
      renderPreferenceSummary(prefs),
    ]);
    card.appendChild(prefCard);
    const resultMount = el("div", { class: "discovery-result" });
    const adjacent = el("input", { type: "checkbox", checked: local.discoveryOptions.include_adjacent, attrs: { id: "discover-adjacent" } });
    adjacent.addEventListener("change", () => { local.discoveryOptions.include_adjacent = adjacent.checked; });
    const maxDays = el("input", { type: "number", value: String(local.discoveryOptions.max_days), attrs: { min: "1", max: "30", "aria-label": "Maximum posting age in days" } });
    maxDays.addEventListener("input", () => { const n = Number(maxDays.value); if (Number.isInteger(n) && n >= 1 && n <= 30) local.discoveryOptions.max_days = n; });
    const runButton = button("Run job discovery", "button", async () => {
      clear(resultMount);
      const days = Number(maxDays.value);
      if (!Number.isInteger(days) || days < 1 || days > 30) {
        resultMount.appendChild(inlineAlert("Maximum posting age must be a whole number between 1 and 30 days.", "error"));
        return;
      }
      local.discoveryOptions.max_days = days;
      local.discoveryOptions.include_adjacent = adjacent.checked;
      runButton.disabled = true;
      runButton.textContent = "Scanning company boards…";
      showLoadingMessage(resultMount, "Contacting approved company career boards through the existing scanner adapters…");
      try {
        const result = await api("POST", "/api/discovery/run", {
          include_adjacent: local.discoveryOptions.include_adjacent,
          max_days: local.discoveryOptions.max_days,
        });
        clear(resultMount);
        resultMount.appendChild(renderDiscoveryResult(result));
        showToast(result.status === "success" ? "Discovery finished." : "Discovery finished with warnings.", result.status === "error" ? "error" : "success");
        await refreshAll({ keepResult: result });
      } catch (error) {
        clear(resultMount);
        resultMount.appendChild(inlineAlert(errorMessage(error), "error"));
      } finally {
        runButton.disabled = false;
        runButton.textContent = "Run job discovery";
      }
    });
    card.appendChild(el("div", { class: "field" }, [
      el("label", { class: "checkbox-item", attrs: { for: "discover-adjacent" } }, [adjacent, " Include adjacent-title roles for full-JD review (strict tester titles remain the default)"]),
    ]));
    card.appendChild(el("div", { class: "field field-inline" }, [
      el("label", { text: "Maximum posting age (days)" }),
      maxDays,
    ]));
    card.appendChild(el("p", { class: "small muted", text: "Discovery scans only approved companies using the existing board adapters, applies configured exclusions, freshness and duplicate checks, requires a complete job description before a tier is assigned, and never invents postings." }));
    card.appendChild(el("div", { class: "row" }, [runButton]));
    card.appendChild(resultMount);
    const lastCard = el("div", { class: "sub-section" });
    renderLastDiscoverySummary(lastCard, config.last_discovery || {});
    card.appendChild(lastCard);
    configMount.appendChild(card);
  }

  function renderResultBanner(target, result) {
    clear(target);
    if (!result) return;
    target.appendChild(renderDiscoveryResult(result));
  }

  function renderOpportunities() {
    clear(listMount);
    if (!local.report) {
      if (local.error) {
        listMount.appendChild(inlineAlert(local.error, "error"));
        listMount.appendChild(button("Retry", "button", () => renderFindJobsPage(content)));
      }
      return;
    }
    const report = local.report;
    const ranked = Array.isArray(report.ranked) ? report.ranked : [];
    const card = el("section", { class: "card" });
    card.appendChild(el("div", { class: "row-between" }, [
      el("h2", { text: "Opportunities" }),
      el("span", { class: "small muted", text: `${ranked.length} evaluated · ${(report.filtered || []).length} filtered during discovery` }),
    ]));
    const last = report.last_discovery || {};
    card.appendChild(el("p", { class: "small muted", text: last.generated_at ? `Last scan ${formatTimestamp(last.generated_at)} · ${last.reviewed ?? ranked.length} reviewed` : "No discovery scan yet. Run discovery above once approved companies are configured." }));
    const companies = Array.from(new Set(ranked.map((item) => (item.company || "").trim()).filter(Boolean))).sort();
    const tierSelect = el("select", { attrs: { "aria-label": "Filter by tier" } }, [
      el("option", { value: "all", text: "All tiers" }),
      el("option", { value: "A", text: "Tier A — Strong match" }),
      el("option", { value: "B", text: "Tier B — Potential match" }),
      el("option", { value: "C", text: "Tier C — Weak match" }),
      el("option", { value: "Incomplete", text: "Incomplete JD" }),
    ]);
    tierSelect.value = local.filters.tier;
    tierSelect.addEventListener("change", () => { local.filters.tier = tierSelect.value; renderOpportunityCards(listMountCards); });
    const companySelect = el("select", { attrs: { "aria-label": "Filter by company" } }, [
      el("option", { value: "all", text: "All companies" }),
      ...companies.map((name) => el("option", { value: name, text: name })),
    ]);
    companySelect.value = local.filters.company;
    companySelect.addEventListener("change", () => { local.filters.company = companySelect.value; renderOpportunityCards(listMountCards); });
    const searchInput = el("input", { type: "search", value: local.filters.search, attrs: { placeholder: "Search job title or company…", "aria-label": "Search opportunities" } });
    searchInput.addEventListener("input", () => { local.filters.search = searchInput.value; renderOpportunityCards(listMountCards); });
    const incompleteCheck = el("input", { type: "checkbox", checked: local.filters.includeIncomplete, attrs: { id: "show-incomplete" } });
    incompleteCheck.addEventListener("change", () => { local.filters.includeIncomplete = incompleteCheck.checked; renderOpportunityCards(listMountCards); });
    const sortSelect = el("select", { attrs: { "aria-label": "Sort opportunities" } }, [
      el("option", { value: "rank", text: "Backend rank" }),
      el("option", { value: "score", text: "Match score (high to low)" }),
      el("option", { value: "date", text: "Posting date (newest)" }),
      el("option", { value: "title", text: "Job title (A–Z)" }),
    ]);
    sortSelect.value = local.filters.sort;
    sortSelect.addEventListener("change", () => { local.filters.sort = sortSelect.value; renderOpportunityCards(listMountCards); });
    card.appendChild(el("div", { class: "filters" }, [
      searchInput, tierSelect, companySelect, sortSelect,
      el("label", { class: "checkbox-item", attrs: { for: "show-incomplete" } }, [incompleteCheck, " Show incomplete"]),
    ]));
    const listMountCards = el("div");
    card.appendChild(listMountCards);
    listMount.appendChild(card);
    renderOpportunityCards(listMountCards);
    function renderOpportunityCards(target) {
      clear(target);
      let visible = ranked.slice();
      if (local.filters.tier !== "all") {
        visible = visible.filter((item) => (item.tier || "Incomplete") === local.filters.tier);
      }
      if (!local.filters.includeIncomplete) visible = visible.filter((item) => item.tier);
      if (local.filters.company !== "all") visible = visible.filter((item) => (item.company || "") === local.filters.company);
      const query = local.filters.search.trim().toLowerCase();
      if (query) {
        visible = visible.filter((item) => `${item.title || ""} ${item.company || ""}`.toLowerCase().includes(query));
      }
      if (local.filters.sort === "score") {
        visible.sort((a, b) => (b.match_score === null || b.match_score === undefined ? -1 : b.match_score) - (a.match_score === null || a.match_score === undefined ? -1 : a.match_score));
      } else if (local.filters.sort === "date") {
        visible.sort((a, b) => String(b.posted || "").localeCompare(String(a.posted || "")));
      } else if (local.filters.sort === "title") {
        visible.sort((a, b) => String(a.title || "").localeCompare(String(b.title || "")));
      }
      if (!visible.length) {
        target.appendChild(el("div", { class: "placeholder-box" }, [
          el("p", { text: ranked.length ? "No opportunities match these filters." : "No discovered opportunities yet. Add approved companies and run discovery above. Opportunities with no job description are kept as Incomplete rather than guessed." }),
        ]));
      } else {
        visible.forEach((item) => target.appendChild(renderOpportunityCard(item)));
      }
      renderOmittedAndFiltered(target, report);
    }
  }

  async function refreshAll(options = {}) {
    try {
      const [config, report] = await Promise.all([
        api("GET", "/api/discovery"),
        api("GET", "/api/opportunities"),
      ]);
      local.config = config;
      local.report = report;
      local.error = "";
      renderConfigCard();
      if (options.keepResult) {
        const resultMount = configMount.querySelector(".discovery-result");
        if (resultMount) renderResultBanner(resultMount, options.keepResult);
      }
      renderOpportunities();
    } catch (error) {
      local.error = errorMessage(error);
      if (!local.config) {
        clear(configMount);
        clear(listMount);
        listMount.appendChild(inlineAlert(local.error, "error"));
      } else {
        messageMount.appendChild(inlineAlert(local.error, "error"));
      }
    }
  }

  clear(messageMount);
  showLoadingMessage(configMount, "Loading discovery settings…");
  await refreshAll();
}

async function renderApplicationsPage(content) {
  clear(content);
  content.appendChild(el("div", { class: "row-between" }, [
    el("h1", { text: "My Applications" }),
    button("Refresh", "button button-secondary", () => renderApplicationsPage(content)),
  ]));
  const mount = el("div");
  content.appendChild(mount);
  showLoadingMessage(mount, "Loading applications…");
  let data;
  try {
    data = await api("GET", "/api/applications");
  } catch (error) {
    clear(mount);
    mount.appendChild(inlineAlert(errorMessage(error), "error"));
    mount.appendChild(button("Retry", "button", () => renderApplicationsPage(content)));
    return;
  }
  clear(mount);
  const records = Array.isArray(data.applications) ? data.applications : [];
  const statuses = Array.isArray(data.tracker_statuses) && data.tracker_statuses.length
    ? data.tracker_statuses
    : ["Applied", "Interview", "Offer", "Rejected", "Failed", "Skipped", "Manual Application Submission Needed"];
  const trackerStatus = (data.tracker && data.tracker.status) || "Missing";
  const trackerExists = Boolean(data.tracker && data.tracker.exists);
  const trackerCard = el("section", { class: "card card-tight" });
  trackerCard.appendChild(el("div", { class: "row-between" }, [
    el("h2", { text: "Excel tracker" }),
    statusBadge(trackerStatus === "Ready" ? "Ready" : trackerStatus),
  ]));
  if (trackerExists && data.tracker.summary) {
    const summary = data.tracker.summary;
    const counts = Object.entries(summary.by_status || {}).map(([key, value]) => `${key || "blank"}: ${value}`).join(" · ");
    trackerCard.appendChild(el("p", { class: "small", text: `${summary.total || 0} tracker row(s) recorded${counts ? " — " + counts : ""}.` }));
  } else {
    trackerCard.appendChild(el("p", { class: "small muted", text: (data.tracker && data.tracker.message) || "The tracker workbook is missing or unavailable. No tracker data is shown." }));
    trackerCard.appendChild(el("div", { class: "row" }, [
      button("Create empty tracker", "button button-secondary button-small", async () => {
        try {
          await api("POST", "/api/tracker/init", {});
          showToast("Empty tracker created.", "success");
          renderApplicationsPage(content);
        } catch (error) {
          showToast(errorMessage(error), "error");
        }
      }),
    ]));
  }
  mount.appendChild(trackerCard);
  if (!records.length) {
    mount.appendChild(el("div", { class: "placeholder-box" }, [
      el("h2", { text: "No applications recorded yet" }),
      el("p", { text: "Applications appear here from saved workflow state and the Excel tracker after you prepare an application and record your manual submission. Nothing is fabricated." }),
      el("div", { class: "row" }, [button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); })]),
    ]));
    return;
  }
  const local = { search: "", company: "all", tier: "all", status: "all", sort: "updated" };
  const companies = Array.from(new Set(records.map((item) => (item.company || "").trim()).filter(Boolean))).sort();
  const statusValues = new Map();
  for (const item of records) {
    if (item.workflow_state) statusValues.set(`workflow:${item.workflow_state}`, item.workflow_state);
    if (item.tracker && item.tracker.status) statusValues.set(`tracker:${item.tracker.status}`, `Tracker: ${item.tracker.status}`);
  }
  const searchInput = el("input", { type: "search", value: local.search, attrs: { placeholder: "Search title or company…", "aria-label": "Search applications" } });
  const companySelect = el("select", { attrs: { "aria-label": "Filter applications by company" } }, [
    el("option", { value: "all", text: "All companies" }),
    ...companies.map((name) => el("option", { value: name, text: name })),
  ]);
  const tierSelect = el("select", { attrs: { "aria-label": "Filter applications by tier" } }, [
    el("option", { value: "all", text: "All tiers" }),
    el("option", { value: "A", text: "Tier A" }),
    el("option", { value: "B", text: "Tier B" }),
    el("option", { value: "C", text: "Tier C" }),
    el("option", { value: "none", text: "No tier" }),
  ]);
  const statusSelect = el("select", { attrs: { "aria-label": "Filter applications by status" } }, [
    el("option", { value: "all", text: "All statuses" }),
    ...Array.from(statusValues.entries()).map(([value, label]) => el("option", { value, text: label })),
  ]);
  const sortSelect = el("select", { attrs: { "aria-label": "Sort applications" } }, [
    el("option", { value: "updated", text: "Last updated" }),
    el("option", { value: "title", text: "Job title (A–Z)" }),
    el("option", { value: "company", text: "Company (A–Z)" }),
    el("option", { value: "score", text: "Match score (high to low)" }),
  ]);
  const listMount = el("div");
  function visibleRecords() {
    let visible = records.slice();
    const query = local.search.trim().toLowerCase();
    if (query) visible = visible.filter((item) => `${item.title || ""} ${item.company || ""}`.toLowerCase().includes(query));
    if (local.company !== "all") visible = visible.filter((item) => (item.company || "") === local.company);
    if (local.tier !== "all") visible = visible.filter((item) => (local.tier === "none" ? !item.tier : item.tier === local.tier));
    if (local.status !== "all") {
      const [kind, value] = local.status.split(":");
      visible = visible.filter((item) => kind === "workflow" ? item.workflow_state === value : (item.tracker && `tracker:${item.tracker.status}`) === local.status);
    }
    const updated = (item) => item.updated_at || item.submitted_at || item.follow_up_at || "";
    if (local.sort === "title") visible.sort((a, b) => String(a.title || "").localeCompare(String(b.title || "")));
    else if (local.sort === "company") visible.sort((a, b) => String(a.company || "").localeCompare(String(b.company || "")));
    else if (local.sort === "score") visible.sort((a, b) => (b.match_score === null || b.match_score === undefined ? -1 : Number(b.match_score) || 0) - (a.match_score === null || a.match_score === undefined ? -1 : Number(a.match_score) || 0));
    else visible.sort((a, b) => String(updated(b)).localeCompare(String(updated(a))));
    return visible;
  }
  function renderList() {
    clear(listMount);
    const visible = visibleRecords();
    listMount.appendChild(el("p", { class: "small muted", text: `${visible.length} of ${records.length} application record(s) shown.` }));
    if (!visible.length) {
      listMount.appendChild(el("div", { class: "placeholder-box" }, [el("p", { text: "No applications match these filters." })]));
      return;
    }
    for (const record of visible) listMount.appendChild(renderApplicationRecord(record, statuses, () => renderApplicationsPage(content)));
  }
  searchInput.addEventListener("input", () => { local.search = searchInput.value; renderList(); });
  companySelect.addEventListener("change", () => { local.company = companySelect.value; renderList(); });
  tierSelect.addEventListener("change", () => { local.tier = tierSelect.value; renderList(); });
  statusSelect.addEventListener("change", () => { local.status = statusSelect.value; renderList(); });
  sortSelect.addEventListener("change", () => { local.sort = sortSelect.value; renderList(); });
  mount.appendChild(el("div", { class: "filters" }, [searchInput, companySelect, tierSelect, statusSelect, sortSelect]));
  mount.appendChild(listMount);
  renderList();
}

async function renderMyResumePage(content) {
  clear(content);
  content.appendChild(el("div", { class: "row-between" }, [
    el("h1", { text: "My Resume" }),
    button("Refresh", "button button-secondary", () => renderMyResumePage(content)),
  ]));
  const mount = el("div");
  content.appendChild(mount);
  showLoadingMessage(mount, "Loading resume information…");
  let data;
  try {
    data = await api("GET", "/api/resumes");
  } catch (error) {
    clear(mount);
    mount.appendChild(inlineAlert(errorMessage(error), "error"));
    mount.appendChild(button("Retry", "button", () => renderMyResumePage(content)));
    return;
  }
  clear(mount);
  const master = data.master || {};
  const review = data.review || {};
  const masterCard = el("section", { class: "card" }, [
    el("div", { class: "row-between" }, [
      el("h2", { text: "Master resume" }),
      el("span", { class: "pill pill-primary", text: "Master — never overwritten" }),
    ]),
    el("p", { class: "small muted", text: "Your original master resume is preserved byte-for-byte. Tailored resumes are generated separately and never replace it." }),
  ]);
  masterCard.appendChild(el("div", { class: "row-between" }, [
    el("p", { text: (master.files || []).length ? "Preserved file(s): " + master.files.join(", ") : "No master resume file is present." }),
    statusBadge(master.status || "Unknown"),
  ]));
  masterCard.appendChild(el("h3", { text: "Profile extraction review" }));
  if (!review.present) {
    masterCard.appendChild(el("p", { class: "small muted", text: "No resume review artifact is present." }));
  } else {
    masterCard.appendChild(el("p", { text: review.confirmed ? `Confirmed${review.confirmed_at ? " on " + formatTimestamp(review.confirmed_at) : ""}. Extracted details were reviewed before saving to your profile.` : "A resume extraction is waiting for your explicit confirmation; it is not used for matching until confirmed." }));
    masterCard.appendChild(el("div", { class: "row" }, [
      statusBadge(review.confirmed ? "Ready" : "Needs review"),
      review.source_filename ? el("span", { class: "small muted", text: `Source: ${review.source_filename}` }) : null,
    ]));
    if (!review.confirmed) {
      masterCard.appendChild(button("Continue review in onboarding", "button button-secondary", () => {
        state.onboardingStep = "review";
        renderOnboarding();
      }));
    }
  }
  masterCard.appendChild(el("div", { class: "row" }, [
    button("Profile Settings", "button button-secondary", () => renderMain("profile")),
    button("Profile readiness", "button button-secondary", () => renderMain("dashboard")),
  ]));
  mount.appendChild(masterCard);

  const generatedCard = el("section", { class: "card" }, [el("h2", { text: "Tailored resumes" })]);
  generatedCard.appendChild(el("p", { class: "small muted", text: "Generated documents are stored in your profile's generated-resume folders. Approval is an explicit per-application action and never happens automatically." }));
  const generated = data.generated || [];
  if (!generated.length) {
    generatedCard.appendChild(el("div", { class: "placeholder-box" }, [
      el("p", { text: "No tailored resumes have been generated yet. Open an opportunity in Find Jobs to create a tailoring brief and generate documents." }),
      el("div", { class: "row" }, [button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); })]),
    ]));
  }
  for (const job of generated) {
    const card = el("article", { class: "answer-card" });
    const resumeInfo = job.resume || {};
    card.appendChild(el("div", { class: "row-between" }, [
      el("div", {}, [
        el("h3", { text: `${job.title || "Role"} — ${job.company || "Company"}` }),
        el("p", { class: "small muted", text: `Application stage: ${job.workflow_state || "Unknown"}` }),
      ]),
      statusBadge(resumeInfo.reviewed ? "approved" : "needs_review"),
    ]));
    card.appendChild(el("p", { class: "small", text: resumeInfo.reviewed ? `Approved for this application${resumeInfo.reviewed_at ? " on " + formatTimestamp(resumeInfo.reviewed_at) : ""}.` : resumeInfo.prepared ? "Generated — waiting for your explicit review and approval." : resumeInfo.rejected_at ? "Generated version was rejected; edit the tailoring configuration and regenerate." : "No generated resume is recorded for this opportunity." }));
    if (resumeInfo.prepared_at) card.appendChild(el("p", { class: "small", text: `Generated ${formatTimestamp(resumeInfo.prepared_at)}.` }));
    if (resumeInfo.rejected_at) card.appendChild(el("p", { class: "small", text: `Last rejected/returned to editing: ${formatTimestamp(resumeInfo.rejected_at)}` }));
    if (resumeInfo.last_error) card.appendChild(inlineAlert(resumeInfo.last_error, "error"));
    const docs = job.documents || [];
    if (!docs.length) {
      card.appendChild(el("p", { class: "small muted", text: "No generated PDF files are available on disk." }));
    } else {
      card.appendChild(el("ul", { class: "doc-list" }, docs.map((doc) => el("li", { class: "doc-row" }, [
        el("span", {}, [
          el("strong", { text: doc.name }),
          ` (${doc.kind}${doc.size_bytes ? ", " + Math.max(1, Math.round(doc.size_bytes / 1024)) + " KB" : ""}${doc.updated_at ? ", " + formatTimestamp(doc.updated_at) : ""})`,
        ]),
        el("span", { class: "row" }, [
          linkButton("Preview", doc.preview_url, { newTab: true }),
          linkButton("Download", doc.download_url, { download: doc.name }),
        ]),
      ]))));
    }
    card.appendChild(el("div", { class: "row" }, [
      button("Open opportunity workspace", "button button-secondary button-small", () => {
        state.opportunityKey = job.workflow_key;
        renderMain("find-jobs");
      }),
      job.documents && job.documents[0] ? linkButton("Preview resume", job.documents[0].preview_url, { newTab: true }) : null,
    ]));
    generatedCard.appendChild(card);
  }
  mount.appendChild(generatedCard);
}

/* ---------------------------------------------------------------- dashboard/find-jobs helpers */

function statCard(label, value, className) {
  return el("article", { class: `stat-card ${className || ""}` }, [
    el("div", { class: "stat-value", text: value }),
    el("div", { class: "stat-label", text: label }),
  ]);
}

function renderLastDiscoverySummary(container, last, options = {}) {
  clear(container);
  const header = el("div", { class: "row-between" }, [el("h2", { text: "Last discovery scan" })]);
  if (options.onGoToFindJobs) header.appendChild(button("Go to Find Jobs", "button button-secondary button-small", () => { state.opportunityKey = null; options.onGoToFindJobs(); }));
  container.appendChild(header);
  if (!last || !last.generated_at) {
    container.appendChild(el("p", { class: "small muted", text: "No discovery scan has been recorded yet." }));
    return;
  }
  const filters = last.filters || {};
  container.appendChild(el("p", { text: `Last scan: ${formatTimestamp(last.generated_at)} — reviewed ${last.reviewed ?? 0}, filtered ${last.filtered ?? 0}, omitted ${last.omitted ?? 0}.` }));
  container.appendChild(el("p", { class: "small muted", text: `Options: ${filters.include_adjacent ? "adjacent titles included" : "strict tester titles only"}, max age ${filters.max_days ?? "?"} days.` }));
  const scan = last.scan_report;
  if (scan) {
    container.appendChild(el("p", { class: "small", text: `Company scan: ${scan.scanned_count ?? 0} scanned, ${scan.unscanned_count ?? 0} unscanned, ${scan.failed_count ?? 0} failed, ${scan.posting_count ?? 0} posting(s) fetched.` }));
    if (Array.isArray(scan.companies) && scan.companies.length) {
      container.appendChild(el("details", { class: "details-block" }, [
        el("summary", { text: "Company scan details" }),
        el("ul", { class: "evidence-list" }, scan.companies.map((item) => el("li", {
          text: `${item.company}: ${item.status}${item.adapter ? " (" + item.adapter + ")" : ""}${item.posting_count ? " — " + item.posting_count + " posting(s)" : ""}${item.message ? " — " + item.message : ""}`,
        }))),
      ]));
    }
  }
  if (Array.isArray(last.warnings) && last.warnings.length) {
    container.appendChild(el("div", { class: "alert alert-warning" }, [
      el("strong", { text: "Scan warnings" }),
      el("ul", { class: "evidence-list" }, last.warnings.map((warning) => el("li", { text: String(warning) }))),
    ]));
  }
}

function renderActivityList(items) {
  return el("ul", { class: "history-list" }, items.map((item) => el("li", {
    text: `${formatTimestamp(item.at)} — ${item.title || "Role"} @ ${item.company || "Company"}: ${item.stage || ""}${item.note ? " (" + item.note + ")" : ""}`,
  })));
}

function renderDiscoveryResult(result) {
  const scan = result.scan || {};
  const status = result.status || "partial";
  const kind = status === "success" ? "success" : status === "error" ? "error" : "warning";
  const label = status === "success" ? "Discovery complete"
    : status === "partial" ? "Discovery completed with partial results"
    : status === "error" ? "Discovery could not scan the configured companies"
    : "Discovery finished with no postings";
  const box = el("div", { class: `alert alert-${kind}` });
  box.appendChild(el("strong", { text: label }));
  box.appendChild(el("p", {
    text: `Scanned ${scan.scanned_count ?? 0} of ${scan.approved_company_count ?? 0} approved companies; fetched ${scan.posting_count ?? 0} posting(s); evaluated ${(result.counts && result.counts.reviewed) || 0}; filtered ${(result.counts && result.counts.filtered) || 0}; omitted ${(result.counts && result.counts.omitted) || 0}.`,
  }));
  const warnings = result.warnings || [];
  if (warnings.length) {
    box.appendChild(el("ul", { class: "evidence-list" }, warnings.map((warning) => el("li", { text: String(warning) }))));
  }
  return box;
}

function renderApprovedCompanies(container, config, onChange) {
  clear(container);
  const companies = config.approved_companies || [];
  container.appendChild(el("h3", { text: "Approved companies" }));
  container.appendChild(el("p", {
    class: "small muted",
    text: companies.length
      ? "Only these approved companies are scanned. Companies without an automated scanner adapter are reported as unsearched rather than silently skipped."
      : "No approved companies yet. Add companies you are authorized to target; only approved companies are scanned.",
  }));
  const list = el("div", { class: "company-list" });
  for (const item of companies) {
    const row = el("div", { class: "company-item" }, [
      el("div", {}, [
        el("strong", { text: item.company }),
        el("div", { class: "small muted", text: item.supported ? `Scanner adapter: ${item.adapter}` : "No automated scanner adapter — search the official careers portal manually" }),
      ]),
    ]);
    row.appendChild(button("Remove", "button button-secondary button-small", async () => {
      if (!window.confirm(`Remove ${item.company} from the approved company list?`)) return;
      try {
        await api("DELETE", "/api/companies", { name: item.company });
        showToast("Company removed from approved list.", "success");
        await onChange();
      } catch (error) {
        showToast(errorMessage(error), "error");
      }
    }));
    list.appendChild(row);
  }
  if (!companies.length) list.appendChild(el("p", { class: "small muted", text: "No approved companies configured." }));
  container.appendChild(list);
  const input = el("input", { type: "text", attrs: { placeholder: "Company name", "aria-label": "New approved company name" } });
  const addButton = button("Add approved company", "button button-secondary button-small", async () => {
    const name = input.value.trim();
    if (!name) { showToast("Enter a company name first.", "error"); return; }
    addButton.disabled = true;
    try {
      const result = await api("POST", "/api/companies", { name });
      showToast(result.duplicate ? "Company is already in the approved list." : "Company added to approved list.", "success");
      input.value = "";
      await onChange();
    } catch (error) {
      showToast(errorMessage(error), "error");
    } finally {
      addButton.disabled = false;
    }
  });
  container.appendChild(el("div", { class: "row" }, [input, addButton]));
}

function renderPreferenceSummary(prefs) {
  const rows = [];
  const add = (label, value) => {
    if (!value) return;
    if (Array.isArray(value)) {
      if (value.length) rows.push(el("li", { text: `${label}: ${value.join(", ")}` }));
    } else {
      rows.push(el("li", { text: `${label}: ${value}` }));
    }
  };
  add("Target titles", prefs.target_titles);
  add("Locations", prefs.locations);
  add("Work modes", prefs.work_modes);
  add("Employment types", prefs.employment_types);
  add("Exclusions", prefs.exclusions);
  add("Hard exclusions", prefs.hard_exclusions);
  if (!rows.length) {
    return el("p", { class: "small muted", text: "No job preferences configured yet. Preferences are optional; edit them in Job Preferences. Discovery still applies approved companies, freshness rules, duplicates, and the strict title policy." });
  }
  return el("ul", { class: "evidence-list" }, rows);
}

function renderOmittedAndFiltered(target, report) {
  const omitted = report.omitted || [];
  const filtered = report.filtered || [];
  if (omitted.length) {
    const details = el("details", { class: "details-block" }, [
      el("summary", { text: `Omitted by active backend filters (${omitted.length})` }),
    ]);
    details.appendChild(el("ul", { class: "evidence-list" }, omitted.map((item) => el("li", {
      text: `${item.title || "?"} @ ${item.company || "?"} (${item.tier || "Incomplete"}): ${item.reason || "filtered"}`,
    }))));
    target.appendChild(details);
  }
  if (filtered.length) {
    const details = el("details", { class: "details-block" }, [
      el("summary", { text: `Filtered during discovery (${filtered.length})` }),
    ]);
    details.appendChild(el("ul", { class: "evidence-list" }, filtered.map((item) => {
      const job = item.job || {};
      return el("li", { text: `${job.title || "?"} @ ${job.company || "?"}: ${item.reason || "filtered"}` });
    })));
    target.appendChild(details);
  }
}

function renderOpportunityCard(item) {
  const key = item.workflow_key;
  const card = el("article", { class: "opportunity-card" });
  card.appendChild(el("div", { class: "row-between" }, [
    el("div", {}, [
      el("h3", { text: item.title || "Untitled role" }),
      el("p", { class: "opp-company", text: `${item.company || "Unknown company"}${item.location ? " · " + item.location : ""}${item.work_mode && item.work_mode !== "unknown" ? " · " + item.work_mode : ""}` }),
    ]),
    el("div", { class: "row" }, [
      tierBadge(item.tier, null),
      item.match_score !== null && item.match_score !== undefined ? el("span", { class: "pill pill-primary", text: `Score ${item.match_score}` }) : null,
    ]),
  ]));
  card.appendChild(el("div", { class: "meta-row" }, [
    item.posted ? el("span", { text: `Posted ${item.posted}` }) : el("span", { text: "Posting date unknown" }),
    el("span", { text: `JD: ${item.analysis_completeness || "missing"}` }),
    statusBadge(item.status || "Unknown"),
    el("span", { class: "pill pill-neutral", text: item.workflow_state || "Discovered" }),
  ]));
  if (item.ranking_reason) card.appendChild(el("p", { class: "small muted", text: item.ranking_reason }));
  if (item.hard_constraint) card.appendChild(inlineAlert("A hard constraint or explicit exclusion applies to this role.", "warning"));
  card.appendChild(el("div", { class: "evidence-grid" }, [
    el("div", { class: "evidence-block" }, [el("h4", { text: "Strong matching evidence" }), listBlock((item.strong_matching_qualifications || []).slice(0, 4))]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Transferable evidence" }), listBlock((item.transferable_experience || []).slice(0, 3))]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Mandatory gaps" }), listBlock((item.mandatory_requirement_gaps || []).slice(0, 4))]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Needs confirmation" }), listBlock((item.items_requiring_confirmation || []).slice(0, 3))]),
  ]));
  if (item.analysis_completeness === "missing") {
    card.appendChild(el("p", { class: "small", text: "No job description was retrieved for this posting. Attach or paste the complete JD to evaluate it; it stays Incomplete rather than being treated as Tier C." }));
  }
  const actions = el("div", { class: "row" }, [
    button("Open opportunity", "button", () => {
      state.opportunityKey = key;
      renderMain("find-jobs");
    }),
  ]);
  if (item.url) actions.appendChild(linkButton("Original posting", item.url, { newTab: true }));
  card.appendChild(actions);
  return card;
}

function renderTrackerUpdateForm(record, statuses, onDone) {
  const row = record.tracker;
  const wrapper = el("div", { class: "sub-section tracker-edit" });
  wrapper.appendChild(el("h4", { text: "Update Excel tracker" }));
  const statusSelect = el("select", { attrs: { "aria-label": "Tracker status" } }, statuses.map((status) => el("option", { value: status, text: status })));
  if (row.status && statuses.includes(row.status)) statusSelect.value = row.status;
  const noteInput = el("input", { type: "text", attrs: { placeholder: "Add a tracker note (optional)", "aria-label": "Tracker note" } });
  const save = button("Update tracker", "button button-secondary button-small", async () => {
    save.disabled = true;
    try {
      await api("POST", "/api/tracker/update", {
        company: row.company,
        job_id: row.job_id || undefined,
        url: row.job_url || undefined,
        title: row.job_title || undefined,
        status: statusSelect.value || undefined,
        note: noteInput.value.trim() || undefined,
      });
      showToast("Tracker updated.", "success");
      await onDone();
    } catch (error) {
      showToast(errorMessage(error), "error");
      save.disabled = false;
    }
  });
  wrapper.appendChild(el("div", { class: "row" }, [
    el("label", { class: "small", text: "Status" }),
    statusSelect,
    noteInput,
    save,
  ]));
  return wrapper;
}

function renderApplicationRecord(record, statuses, onRefresh) {
  const card = el("article", { class: "answer-card application-card" });
  card.appendChild(el("div", { class: "row-between" }, [
    el("div", {}, [
      el("h3", { text: record.title || "Untitled role" }),
      el("p", { class: "opp-company", text: `${record.company || "Unknown company"}${record.location ? " · " + record.location : ""}` }),
    ]),
    el("div", { class: "row" }, [
      record.tier ? tierBadge(record.tier, null) : null,
      record.match_score !== null && record.match_score !== undefined ? el("span", { class: "pill pill-primary", text: `Score ${record.match_score}` }) : null,
    ]),
  ]));
  const meta = [];
  if (record.workflow_state) meta.push(el("span", { class: "pill pill-primary", text: `Stage: ${record.workflow_state}` }));
  if (record.tracker && record.tracker.status) meta.push(el("span", { class: "pill pill-neutral", text: `Tracker: ${record.tracker.status}` }));
  if (record.submission && record.submission.submitted) meta.push(el("span", { class: "pill pill-approved", text: `Submitted ${formatTimestamp(record.submitted_at)}` }));
  if (record.follow_up_at) meta.push(el("span", { text: `Follow-up ${formatTimestamp(record.follow_up_at)}` }));
  if (record.updated_at) meta.push(el("span", { text: `Updated ${formatTimestamp(record.updated_at)}` }));
  if (record.source === "tracker") meta.push(el("span", { class: "small", text: "Tracker record only" }));
  card.appendChild(el("div", { class: "meta-row" }, meta));
  if (record.resume) {
    card.appendChild(el("p", { class: "small", text: `Resume: ${record.resume.reviewed ? "approved" : record.resume.prepared ? "generated, awaiting approval" : "not prepared"}` }));
  }
  if (record.questions) {
    card.appendChild(el("p", { class: "small", text: `Questions: ${record.questions.count} tracked${record.questions.unresolved ? `, ${record.questions.unresolved} need explicit confirmation` : ""}${record.questions.reviewed ? " · marked reviewed" : ""}` }));
  }
  if (record.follow_up_note) card.appendChild(el("p", { class: "small", text: `Follow-up note: ${record.follow_up_note}` }));
  if (record.tracker) card.appendChild(renderTrackerUpdateForm(record, statuses, onRefresh));
  if (record.history && record.history.length) {
    const details = el("details", { class: "details-block" }, [el("summary", { text: `Workflow history (${record.history.length})` })]);
    details.appendChild(el("ul", { class: "history-list" }, record.history.map((event) => el("li", {
      text: `${formatTimestamp(event.at)} — ${event.stage}${event.note ? " (" + event.note + ")" : ""}`,
    }))));
    card.appendChild(details);
  }
  if (record.workflow_key) {
    card.appendChild(el("div", { class: "row" }, [
      button("Open application workspace", "button button-secondary button-small", () => {
        state.opportunityKey = record.workflow_key;
        renderMain("find-jobs");
      }),
    ]));
  }
  return card;
}

/* ---------------------------------------------------------------- opportunity workspace */

async function renderOpportunityWorkspacePage(content, key) {
  clear(content);
  content.appendChild(el("div", { class: "row-between" }, [
    el("h1", { text: "Opportunity workspace" }),
    button("Back to opportunities", "button button-secondary", () => {
      state.opportunityKey = null;
      renderMain("find-jobs");
    }),
  ]));
  const mount = el("div");
  content.appendChild(mount);
  showLoadingMessage(mount, "Loading opportunity…");
  let detail;
  try {
    detail = await api("GET", `/api/opportunities/${encodeURIComponent(key)}`);
  } catch (error) {
    clear(mount);
    mount.appendChild(inlineAlert(errorMessage(error), "error"));
    mount.appendChild(button("Retry", "button", () => renderOpportunityWorkspacePage(content, key)));
    return;
  }
  clear(mount);
  const reload = () => renderOpportunityWorkspacePage(content, detail.workflow_key);
  renderWorkspaceDetail(mount, detail, reload);
}

function workspaceNextHints(detail) {
  const hints = [];
  const match = detail.match || {};
  const resume = detail.resume || {};
  const submission = detail.submission || {};
  if (detail.jd_completeness === "missing") {
    hints.push("Attach or paste the complete job description so the role can be evaluated.");
  } else if (match.analysis_completeness !== "complete") {
    hints.push("The job description analysis is partial; review extracted requirements or attach a more complete JD.");
  }
  if (!resume.prepared) hints.push("Create the tailoring brief and configuration, then generate tailored documents.");
  else if (!resume.reviewed) hints.push("Review the generated documents below and explicitly approve or reject the tailored resume.");
  if (!detail.questions_reviewed) hints.push("Review application questions and mark them reviewed once resolved.");
  const confirmations = detail.legal_confirmations || {};
  const pendingLegal = (match.constraint_evaluations || []).filter((item) => item.status === "needs_confirmation" && !confirmations[item.category]);
  if (pendingLegal.length) hints.push("Confirm any legal/eligibility constraints for this application; eligibility is never inferred.");
  if (resume.reviewed && detail.questions_reviewed && !submission.approved) {
    hints.push("Check submission readiness, then explicitly approve submission for manual submission.");
  }
  if (submission.approved && !submission.submitted) hints.push("Submit manually in your visible browser, then record the submission here.");
  if (submission.submitted) hints.push("Application submitted by you. Record follow-up notes as things progress.");
  return hints;
}

function renderWorkspaceDetail(mount, detail, reload) {
  const base = `/api/opportunities/${encodeURIComponent(detail.workflow_key)}`;
  const job = detail.job || {};
  const match = detail.match || {};
  const resume = detail.resume || {};
  const submission = detail.submission || {};

  const headerCard = el("section", { class: "card" });
  headerCard.appendChild(el("div", { class: "row-between" }, [
    el("div", {}, [
      el("h2", { text: job.title || "Untitled role" }),
      el("p", { class: "opp-company", text: `${job.company || "Unknown company"}${job.location ? " · " + job.location : ""}${job.work_mode && job.work_mode !== "unknown" ? " · " + job.work_mode : ""}` }),
    ]),
    el("div", { class: "row" }, [
      tierBadge(match.tier, match.tier_label),
      match.match_score !== null && match.match_score !== undefined ? el("span", { class: "pill pill-primary", text: `Score ${match.match_score}` }) : null,
      statusBadge(match.status || "Unknown"),
    ]),
  ]));
  headerCard.appendChild(el("div", { class: "meta-row" }, [
    el("span", { class: "pill pill-neutral", text: `Workflow: ${detail.workflow_state || "Discovered"}` }),
    el("span", { text: `JD: ${detail.jd_completeness || "missing"}` }),
    job.posted ? el("span", { text: `Posted ${job.posted}` }) : null,
    job.source ? el("span", { text: `Source: ${job.source}` }) : null,
    job.job_id ? el("span", { text: `Job ID: ${job.job_id}` }) : null,
  ]));
  const headerActions = el("div", { class: "row" });
  if (detail.selected) headerActions.appendChild(el("span", { class: "small muted", text: "Saved to this job workspace." }));
  else {
    headerActions.appendChild(button("Save to job workspace", "button button-secondary button-small", async () => {
      try {
        await api("POST", `${base}/select`, {});
        showToast("Opportunity saved to its job folder.", "success");
        reload();
      } catch (error) {
        showToast(errorMessage(error), "error");
      }
    }));
  }
  if (job.url) headerActions.appendChild(linkButton("Open original posting", job.url, { newTab: true }));
  headerCard.appendChild(headerActions);
  if (match.hard_constraint) headerCard.appendChild(inlineAlert("A hard constraint or explicit exclusion applies. It is recorded honestly as Tier C and blocks submission.", "warning"));
  mount.appendChild(headerCard);

  const workflowCard = el("section", { class: "card" });
  workflowCard.appendChild(el("div", { class: "row-between" }, [
    el("h2", { text: "Application workflow" }),
    el("span", { class: "pill pill-primary", text: detail.workflow_state || "Discovered" }),
  ]));
  const hints = workspaceNextHints(detail);
  if (hints.length) {
    workflowCard.appendChild(el("div", { class: "sub-section" }, [
      el("h3", { text: "Suggested next actions" }),
      el("ol", { class: "hero-list" }, hints.map((hint) => el("li", { text: hint }))),
    ]));
  }
  if (Array.isArray(detail.history) && detail.history.length) {
    workflowCard.appendChild(el("details", { class: "details-block" }, [
      el("summary", { text: `Workflow history (${detail.history.length})` }),
      el("ul", { class: "history-list" }, detail.history.map((event) => el("li", {
        text: `${formatTimestamp(event.at)} — ${event.stage}${event.note ? " (" + event.note + ")" : ""}`,
      }))),
    ]));
  }
  workflowCard.appendChild(el("p", { class: "small muted", text: "Human approval is required before any submission recording; Job Agent never submits an application automatically." }));
  mount.appendChild(workflowCard);

  // Job description section
  const jdCard = el("section", { class: "card" });
  const jdLabel = detail.jd_completeness === "complete" ? "Complete JD" : detail.jd_completeness === "partial" ? "Partial JD — analysis incomplete" : "JD missing — not evaluated";
  const jdPill = detail.jd_completeness === "complete" ? "pill-ready" : detail.jd_completeness === "partial" ? "pill-review" : "pill-missing";
  jdCard.appendChild(el("div", { class: "row-between" }, [
    el("h2", { text: "Job description" }),
    el("span", { class: `pill ${jdPill}`, text: jdLabel }),
  ]));
  if (detail.jd_completeness === "missing") {
    jdCard.appendChild(inlineAlert("No complete job description was retrieved. This opportunity stays Incomplete (not Tier C) until you attach or paste the JD.", "warning"));
  } else if (detail.jd_completeness === "partial") {
    jdCard.appendChild(inlineAlert("Only a partial or incomplete job description was analyzed. Review the extracted requirements; attaching a complete JD re-evaluates the role.", "warning"));
  }
  if (detail.jd_available) {
    jdCard.appendChild(el("details", { class: "details-block jd-text" }, [
      el("summary", { text: `Original job description (${(detail.jd_text || "").length.toLocaleString()} characters)` }),
      el("pre", { text: detail.jd_text || "" }),
    ]));
  }
  const jdErrorMount = el("div");
  const jdTextarea = el("textarea", { attrs: { placeholder: "Paste the complete job description here…", "aria-label": "Paste job description", rows: "8" } });
  const jdFile = el("input", { type: "file", attrs: { accept: ".pdf,.docx,.txt,.md", "aria-label": "Attach job description file" } });
  const attachButton = button(detail.jd_available ? "Replace job description & re-evaluate" : "Attach job description & re-evaluate", "button", async () => {
    clear(jdErrorMount);
    const file = jdFile.files && jdFile.files[0];
    const text = jdTextarea.value.trim();
    if (!file && !text) {
      jdErrorMount.appendChild(inlineAlert("Paste a job description or choose a .pdf, .docx, .txt, or .md file first.", "error"));
      return;
    }
    attachButton.disabled = true;
    attachButton.textContent = "Attaching and re-evaluating…";
    try {
      let result;
      if (file) {
        const content = await fileToBase64(file);
        result = await api("POST", `${base}/jd`, { filename: file.name, content });
      } else {
        result = await api("POST", `${base}/jd`, { jd_text: text });
      }
      showToast(`Job description attached; re-evaluated as ${result.match && result.match.tier ? "Tier " + result.match.tier : "Incomplete"}.`, "success");
      reload();
    } catch (error) {
      jdErrorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      attachButton.disabled = false;
      attachButton.textContent = detail.jd_available ? "Replace job description & re-evaluate" : "Attach job description & re-evaluate";
    }
  });
  const jdForm = el("details", { class: "details-block", attrs: detail.jd_available ? {} : { open: true } });
  jdForm.appendChild(el("summary", { text: detail.jd_available ? "Replace or attach a complete job description" : "Attach or paste a complete job description" }));
  jdForm.appendChild(el("div", { class: "field" }, [el("label", { text: "Paste job description" }), jdTextarea]));
  jdForm.appendChild(el("div", { class: "field" }, [el("label", { text: "Or attach a file (PDF, DOCX, TXT, MD)" }), jdFile]));
  jdForm.appendChild(el("div", { class: "row" }, [attachButton]));
  jdForm.appendChild(el("p", { class: "small muted", text: "The original source URL and metadata are preserved. A failed attach leaves the existing opportunity and job description unchanged." }));
  jdForm.appendChild(jdErrorMount);
  jdCard.appendChild(jdForm);
  mount.appendChild(jdCard);

  // Match evidence section
  const matchCard = el("section", { class: "card" });
  matchCard.appendChild(el("h2", { text: "Match analysis" }));
  matchCard.appendChild(el("p", { class: "small muted", text: "Scores, tiers, and evidence classifications come only from the existing matching service using your confirmed profile and approved Answer Bank answers. Unconfirmed resume review data is never used. Missing evidence is not proof of lack." }));
  if (detail.profile && detail.profile.unconfirmed_resume_review) {
    matchCard.appendChild(inlineAlert("A resume extraction is waiting for confirmation; it is not included in matching evidence until you confirm it.", "warning"));
  }
  if (match.explanation) matchCard.appendChild(el("p", { class: "explanation", text: match.explanation }));
  const breakdown = match.score_breakdown || {};
  const scoreParts = [];
  if (breakdown.required_coverage !== null && breakdown.required_coverage !== undefined) scoreParts.push(`Required coverage ${Math.round(breakdown.required_coverage * 100)}%`);
  if (breakdown.preferred_coverage !== null && breakdown.preferred_coverage !== undefined) scoreParts.push(`Preferred coverage ${Math.round(breakdown.preferred_coverage * 100)}%`);
  if (breakdown.preference_penalty) scoreParts.push(`Preference penalty −${breakdown.preference_penalty}`);
  if (breakdown.final_score !== null && breakdown.final_score !== undefined) scoreParts.push(`Final score ${breakdown.final_score}`);
  if (scoreParts.length) matchCard.appendChild(el("p", { class: "small", text: scoreParts.join(" · ") }));
  const evidenceBlock = (title, items, emptyText) => el("div", { class: "evidence-block" }, [el("h4", { text: title }), listBlock(items, emptyText)]);
  matchCard.appendChild(el("div", { class: "evidence-grid" }, [
    evidenceBlock("Strong matching qualifications (direct evidence)", match.strong_matching_qualifications),
    evidenceBlock("Transferable experience", match.transferable_experience),
    evidenceBlock("Partially matching qualifications", match.partially_matching_qualifications),
    evidenceBlock("Missing qualifications", match.missing_qualifications),
    evidenceBlock("Mandatory requirement gaps", match.mandatory_requirement_gaps),
    evidenceBlock("Preferred qualification gaps", match.preferred_qualification_gaps),
    evidenceBlock("Items requiring confirmation", match.items_requiring_confirmation),
    evidenceBlock("Potential constraints", match.potential_constraints),
  ]));
  if (Array.isArray(match.preference_mismatches) && match.preference_mismatches.length) {
    matchCard.appendChild(el("h4", { text: "Soft preference mismatches (reduce ranking, not hard blocks)" }));
    matchCard.appendChild(listBlock(match.preference_mismatches));
  }
  const constraints = match.constraint_evaluations || [];
  const legalConfirmations = detail.legal_confirmations || {};
  if (constraints.length) {
    matchCard.appendChild(el("h3", { text: "Legal, immigration, and eligibility constraints" }));
    matchCard.appendChild(el("p", { class: "small muted", text: "These statements are never inferred. A needs-confirmation item requires your explicit per-application confirmation; a hard block prevents submission." }));
    for (const item of constraints) {
      const confirmed = legalConfirmations[item.category];
      const statusText = item.status === "hard_block" ? "Hard block" : item.status === "satisfied" ? "Satisfied by profile" : "Needs confirmation";
      const statusClass = item.status === "hard_block" ? "pill-invalid" : item.status === "satisfied" ? "pill-ready" : "pill-review";
      const row = el("div", { class: "constraint-row" }, [
        el("div", {}, [
          el("strong", { text: `${item.category || "constraint"} (${item.section || "required"})` }),
          el("p", { class: "small", text: item.requirement || "" }),
          el("p", { class: "small muted", text: item.reason || "" }),
        ]),
        el("div", { class: "row" }, [
          el("span", { class: `pill ${statusClass}`, text: statusText }),
          item.status === "needs_confirmation" && !confirmed ? button("Confirm for this application", "button button-secondary button-small", async () => {
            if (!window.confirm(`Confirm this legal/eligibility statement for this application only?\n\n${item.requirement || item.category}\n\nJob Agent records your explicit confirmation; it never infers eligibility.`)) return;
            try {
              await api("POST", `${base}/legal/confirm`, { category: item.category, approve: true });
              showToast("Constraint confirmation recorded for this application.", "success");
              reload();
            } catch (error) {
              showToast(errorMessage(error), "error");
            }
          }) : null,
          confirmed ? el("span", { class: "small muted", text: `Confirmed ${formatTimestamp(confirmed.at)}${confirmed.note ? " — " + confirmed.note : ""}` }) : null,
        ]),
      ]);
      matchCard.appendChild(row);
    }
  }
  if (detail.profile && Array.isArray(detail.profile.candidate_warnings) && detail.profile.candidate_warnings.length) {
    matchCard.appendChild(el("p", { class: "small muted", text: `Evidence warnings: ${detail.profile.candidate_warnings.join("; ")}` }));
  }
  mount.appendChild(matchCard);

  mount.appendChild(buildTailoringSection(detail, base, reload));
  mount.appendChild(buildQuestionsSection(detail, base, reload));
  mount.appendChild(buildSubmissionSection(detail, base, reload));
}

function buildTailoringSection(detail, base, reload) {
  const tailoring = detail.tailoring || {};
  const resume = detail.resume || {};
  const brief = tailoring.brief_data;
  const config = tailoring.config_data;
  const section = el("section", { class: "card" });
  const statusText = resume.reviewed ? "approved" : resume.prepared ? "needs_review" : resume.prepared === false ? "Missing" : "Missing";
  section.appendChild(el("div", { class: "row-between" }, [
    el("h2", { text: "Resume tailoring" }),
    statusBadge(statusText),
  ]));
  section.appendChild(el("p", { class: "small muted", text: "Tailoring uses only verified evidence from your confirmed profile and approved answers. Your master resume is never overwritten; generated PDFs stay inside your profile folders." }));
  if (resume.last_error) section.appendChild(inlineAlert(`Last generation error: ${resume.last_error}`, "error"));
  if (resume.rejected_at) {
    section.appendChild(el("p", { class: "small", text: `Generated version returned to editing on ${formatTimestamp(resume.rejected_at)}${resume.reject_note ? " — " + resume.reject_note : ""}.` }));
  }
  const errorMount = el("div");
  if (detail.jd_completeness === "missing") {
    section.appendChild(inlineAlert("Attach a complete job description before tailoring: a tailoring brief and match focus cannot be created without it.", "warning"));
  }
  if (!brief) {
    const briefButton = button("Generate tailoring brief", "button", async () => {
      clear(errorMount);
      briefButton.disabled = true;
      briefButton.textContent = "Preparing brief…";
      try {
        await api("POST", `${base}/tailoring/brief`, {});
        showToast("Tailoring brief generated from verified evidence.", "success");
        reload();
      } catch (error) {
        errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
        briefButton.disabled = false;
        briefButton.textContent = "Generate tailoring brief";
      }
    });
    section.appendChild(el("div", { class: "row" }, [briefButton]));
    section.appendChild(errorMount);
    section.appendChild(el("p", { class: "small muted", text: "No tailoring brief exists yet for this opportunity." }));
    return section;
  }

  const evidence = brief.verified_evidence || {};
  const recommendations = brief.recommendations || {};
  const briefDetails = el("details", { class: "details-block", attrs: { open: true } });
  briefDetails.appendChild(el("summary", { text: "Tailoring brief and recommended changes" }));
  briefDetails.appendChild(el("p", { class: "small muted", text: "Only verified items below may be used. Backend validation rejects tailoring terms that have no verified candidate evidence." }));
  if (Array.isArray(brief.rules) && brief.rules.length) {
    briefDetails.appendChild(el("ul", { class: "evidence-list" }, brief.rules.map((rule) => el("li", { text: String(rule) }))));
  }
  briefDetails.appendChild(el("div", { class: "evidence-grid" }, [
    el("div", { class: "evidence-block" }, [el("h4", { text: "Emphasize (verified)" }), listBlock((recommendations.emphasize || []).map((item) => `${item.item} — ${item.basis}`), "No direct matches identified.")]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Transferable (label clearly)" }), listBlock((recommendations.transferable || []).map((item) => `${item.item} — ${item.basis}`), "No transferable evidence identified.")]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Do not add (no verified evidence)" }), listBlock((recommendations.do_not_add || []).map((item) => item.item), "No unsupported gaps identified.")]),
  ]));
  briefDetails.appendChild(el("p", {
    class: "small muted",
    text: `Verified evidence: ${(evidence.skills || []).length} skill(s), ${(evidence.titles || []).length} title(s), ${(evidence.employers || []).length} employer(s), ${(evidence.education || []).length} education item(s), ${(evidence.certifications || []).length} certification(s), ${(evidence.projects || []).length} project(s).`,
  }));
  if (Array.isArray(evidence.skills) && evidence.skills.length) {
    briefDetails.appendChild(el("p", { class: "small", text: `Verified skills: ${evidence.skills.join(", ")}` }));
  }
  section.appendChild(briefDetails);
  if (!tailoring.tailoring_base_present) {
    section.appendChild(el("div", { class: "alert alert-warning" }, [
      document.createTextNode("The existing tailoring pipeline expects a master content file (tailoring-base.json) in your profile resume folder. Without it, PDF generation may fail verification; errors are shown honestly and never hidden."),
    ]));
  }

  // Reviewable tailoring configuration form
  const formCard = el("div", { class: "sub-section tailoring-form" });
  formCard.appendChild(el("h3", { text: "Tailoring configuration" }));
  formCard.appendChild(el("p", { class: "small muted", text: "Edit these fields instead of JSON. Saving validates every technical term against verified evidence; unsupported terms are rejected." }));
  const working = JSON.parse(JSON.stringify(config && typeof config === "object" ? config : {
    summary: "", skills: [], project_order: [], cover_paras: [],
    cover_company: (detail.job && detail.job.company) || "",
    cover_addr: (detail.job && detail.job.location) || "",
  }));
  const summaryInput = el("textarea", { value: working.summary || "", attrs: { placeholder: "Professional summary using only verified evidence", "aria-label": "Tailoring summary" } });
  const skillsMount = el("div");
  const skillRows = Array.isArray(working.skills)
    ? working.skills.map((pair) => (Array.isArray(pair) ? [String(pair[0] || ""), String(pair[1] || "")] : ["", ""]))
    : [];
  function renderSkillRows() {
    clear(skillsMount);
    skillRows.forEach((pair, index) => {
      const labelInput = el("input", { type: "text", value: pair[0], attrs: { placeholder: "Label (e.g., Tools)", "aria-label": "Skill group label" } });
      const textInput = el("input", { type: "text", value: pair[1], attrs: { placeholder: "Skills from verified evidence", "aria-label": "Skill group content" } });
      labelInput.addEventListener("input", () => { pair[0] = labelInput.value; });
      textInput.addEventListener("input", () => { pair[1] = textInput.value; });
      const remove = button("Remove", "button button-secondary button-small", () => { skillRows.splice(index, 1); renderSkillRows(); });
      skillsMount.appendChild(el("div", { class: "skill-row" }, [labelInput, textInput, remove]));
    });
    skillsMount.appendChild(button("Add skill group", "button button-secondary button-small", () => { skillRows.push(["", ""]); renderSkillRows(); }));
  }
  renderSkillRows();
  const projectKeys = Array.isArray(tailoring.project_keys) ? tailoring.project_keys : [];
  const projectInput = el("input", { type: "text", value: Array.isArray(working.project_order) ? working.project_order.join(", ") : "", attrs: { placeholder: projectKeys.length ? projectKeys.join(", ") : "Comma-separated project keys (optional)", "aria-label": "Project order" } });
  const coverParas = el("textarea", { value: Array.isArray(working.cover_paras) ? working.cover_paras.join("\n") : "", attrs: { placeholder: "One cover letter paragraph per line, using only verified experience", "aria-label": "Cover letter paragraphs" } });
  const coverCompany = el("input", { type: "text", value: working.cover_company || "", attrs: { placeholder: "Cover letter company", "aria-label": "Cover letter company" } });
  const coverAddr = el("input", { type: "text", value: working.cover_addr || "", attrs: { placeholder: "Cover letter address or location", "aria-label": "Cover letter address" } });
  formCard.appendChild(el("div", { class: "field" }, [el("label", { text: "Professional summary" }), summaryInput]));
  formCard.appendChild(el("div", { class: "field" }, [el("label", { text: "Skills groups" }), skillsMount]));
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Project order (optional)" }), projectInput,
    el("span", { class: "hint", text: projectKeys.length ? `Available project keys: ${projectKeys.join(", ")}` : "No project keys were found in tailoring-base.json." }),
  ]));
  formCard.appendChild(el("div", { class: "field" }, [el("label", { text: "Cover letter paragraphs" }), coverParas]));
  formCard.appendChild(el("div", { class: "grid grid-2" }, [
    el("div", { class: "field" }, [el("label", { text: "Cover letter company" }), coverCompany]),
    el("div", { class: "field" }, [el("label", { text: "Cover letter address" }), coverAddr]),
  ]));
  function collectConfig() {
    return {
      summary: summaryInput.value.trim(),
      skills: skillRows.map((pair) => [String(pair[0]).trim(), String(pair[1]).trim()]).filter((pair) => pair[0] || pair[1]),
      project_order: projectInput.value.split(",").map((item) => item.trim()).filter(Boolean),
      cover_paras: coverParas.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean),
      cover_company: coverCompany.value.trim(),
      cover_addr: coverAddr.value.trim(),
    };
  }
  const saveButton = button("Save tailoring draft", "button button-secondary", async () => {
    clear(errorMount);
    saveButton.disabled = true;
    try {
      await api("POST", `${base}/tailoring/config`, collectConfig());
      showToast("Tailoring draft saved and validated.", "success");
      reload();
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      saveButton.disabled = false;
    }
  });
  const generateButton = button("Generate tailored documents", "button", async () => {
    clear(errorMount);
    saveButton.disabled = true;
    generateButton.disabled = true;
    generateButton.textContent = "Generating documents…";
    try {
      await api("POST", `${base}/tailoring/config`, collectConfig());
      await api("POST", `${base}/tailoring/generate`, {});
      showToast("Tailored documents generated. Review them before approving.", "success");
      reload();
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      saveButton.disabled = false;
      generateButton.disabled = false;
      generateButton.textContent = "Generate tailored documents";
    }
  });
  formCard.appendChild(el("div", { class: "row" }, [saveButton, generateButton]));
  section.appendChild(formCard);
  section.appendChild(errorMount);

  // Generated documents and explicit approval
  const docsMount = el("div", { class: "sub-section" });
  docsMount.appendChild(el("h3", { text: "Generated documents" }));
  const docs = detail.documents || [];
  if (!docs.length) {
    docsMount.appendChild(el("p", { class: "small muted", text: resume.prepared ? "No generated PDF files are currently available on disk for this application." : "No tailored documents generated yet." }));
  } else {
    docsMount.appendChild(el("ul", { class: "doc-list" }, docs.map((doc) => el("li", { class: "doc-row" }, [
      el("span", {}, [el("strong", { text: doc.name }), ` (${doc.kind}${doc.size_bytes ? ", " + Math.max(1, Math.round(doc.size_bytes / 1024)) + " KB" : ""})`]),
      el("span", { class: "row" }, [
        linkButton("Preview", doc.preview_url, { newTab: true }),
        linkButton("Download", doc.download_url, { download: doc.name }),
      ]),
    ]))));
  }
  if (resume.prepared) {
    docsMount.appendChild(el("p", { class: "small", text: resume.reviewed ? `Approved for this application${resume.reviewed_at ? " on " + formatTimestamp(resume.reviewed_at) : ""}.` : "Waiting for your explicit review and approval. Approval is never automatic." }));
    const approveButton = button(resume.reviewed ? "Approved" : "Approve tailored resume", "button button-small", async () => {
      if (resume.reviewed) return;
      if (!window.confirm(`Approve the tailored resume for ${detail.job.title || "this role"} at ${detail.job.company || "this company"}?\n\nThis marks the generated documents reviewed for this application only. It does not submit an application and never changes your master resume.`)) return;
      try {
        await api("POST", `${base}/tailoring/approve`, { approve: true });
        showToast("Tailored resume approved for this application.", "success");
        reload();
      } catch (error) {
        errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      }
    }, { disabled: Boolean(resume.reviewed) });
    const rejectButton = button(resume.reviewed ? "Return to editing" : "Reject generated version", "button button-secondary button-small", async () => {
      if (!window.confirm("Reject this generated version and return to editing? Your brief and configuration are kept; generated files are not deleted automatically.")) return;
      try {
        await api("POST", `${base}/tailoring/reject`, {});
        showToast("Generated version rejected; returned to editing.", "success");
        reload();
      } catch (error) {
        errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      }
    });
    docsMount.appendChild(el("div", { class: "row" }, [approveButton, rejectButton]));
  }
  section.appendChild(docsMount);
  return section;
}

function buildQuestionsSection(detail, base, reload) {
  const section = el("section", { class: "card" });
  section.appendChild(el("div", { class: "row-between" }, [
    el("h2", { text: "Application questions & Answer Bank" }),
    statusBadge(detail.questions_reviewed ? "Ready" : "Needs review"),
  ]));
  section.appendChild(el("p", { class: "small muted", text: "Only approved, sufficiently relevant Answer Bank answers may be reused automatically. New answers start as needs review (or restricted for legal/immigration questions and are never auto-approved). Restricted questions require explicit per-application confirmation." }));
  const messageMount = el("div");
  section.appendChild(messageMount);
  const questions = Array.isArray(detail.questions) ? detail.questions : [];
  if (!questions.length) {
    section.appendChild(el("p", { class: "small muted", text: "No application questions are tracked yet. Add a question and check the Answer Bank." }));
  }
  for (const record of questions) section.appendChild(renderQuestionRecord(record, detail, base, reload, messageMount));
  const questionInput = el("input", { type: "text", attrs: { placeholder: "e.g., Are you authorized to work in this country?", "aria-label": "New application question" } });
  const checkButton = button("Check Answer Bank", "button button-secondary", async () => {
    clear(messageMount);
    const question = questionInput.value.trim();
    if (!question) {
      messageMount.appendChild(inlineAlert("Enter a question first.", "error"));
      return;
    }
    checkButton.disabled = true;
    try {
      const result = await api("POST", `${base}/questions/review`, { question });
      const notes = {
        approved: "Approved relevant answer found — review it and confirm for this application.",
        restricted: "Restricted/legal question: requires explicit per-application confirmation.",
        needs_confirmation: "Answer Bank candidate is not approved or has low relevance; provide or confirm an answer.",
        new_question: "No suitable Answer Bank answer; enter your answer.",
      };
      showToast(notes[result.status] || "Question saved for review.", "success");
      reload();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
      checkButton.disabled = false;
    }
  });
  section.appendChild(el("div", { class: "sub-section" }, [
    el("h3", { text: "Add an application question" }),
    el("div", { class: "row" }, [questionInput, checkButton]),
  ]));
  const reviewedButton = button(detail.questions_reviewed ? "Questions marked reviewed" : "Mark application questions reviewed", "button button-secondary button-small", async () => {
    if (detail.questions_reviewed) return;
    if (!window.confirm("Confirm that you reviewed all application questions and resolved any needing explicit confirmation?")) return;
    clear(messageMount);
    try {
      await api("POST", `${base}/questions/reviewed`, { confirm: true });
      showToast("Application questions marked reviewed.", "success");
      reload();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }, { disabled: Boolean(detail.questions_reviewed) });
  section.appendChild(el("div", { class: "row" }, [reviewedButton]));
  return section;
}

function renderQuestionRecord(record, detail, base, reload, messageMount) {
  const question = record.question || "";
  const restricted = Boolean(record.sensitive || record.status === "restricted");
  const confirmed = Boolean(record.confirmed_for_job || record.status === "confirmed_for_job");
  const answerText = record.proposed_answer || record.answer || "";
  const card = el("article", { class: "answer-card question-card" });
  card.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "answer-question", text: question }),
    statusBadge(record.status === "confirmed_for_job" ? "approved" : record.status || "needs_review"),
  ]));
  const source = record.source || {};
  let sourceText = "No Answer Bank match";
  if (source.type === "answer_bank") {
    sourceText = `Answer Bank: "${source.question || ""}" (${source.status || "unknown"}${source.score !== undefined ? ", relevance " + source.score : ""})`;
  } else if (source.type === "user") {
    sourceText = "Your answer";
  } else if (source.type === "per_use_confirmation") {
    sourceText = "Explicit per-use confirmation for this application";
  }
  card.appendChild(el("p", { class: "small muted", text: sourceText }));
  if (record.reason) card.appendChild(el("p", { class: "small", text: record.reason }));
  if (restricted) {
    card.appendChild(el("p", { class: "small warning-text", text: "Legal/immigration/sponsorship question: restricted — requires explicit per-use confirmation and is never auto-approved." }));
  }
  if (record.auto_reusable) {
    card.appendChild(el("p", { class: "small", text: "Approved and relevant: eligible for reuse according to the existing Answer Bank relevance rules." }));
  } else if (record.requires_user_confirmation && !confirmed) {
    card.appendChild(el("p", { class: "small", text: "Requires your explicit confirmation before use." }));
  }
  if (answerText) card.appendChild(el("div", { class: "answer-value", text: answerText }));
  if (!confirmed) {
    const textarea = el("textarea", { value: answerText, attrs: { placeholder: "Type your answer for this application…", "aria-label": `Answer for: ${question}` } });
    card.appendChild(textarea);
    const actionMount = el("div");
    async function call(path, payload, successMessage) {
      clear(actionMount);
      try {
        await api("POST", `${base}/questions/${path}`, payload);
        showToast(successMessage, "success");
        reload();
      } catch (error) {
        actionMount.appendChild(inlineAlert(errorMessage(error), "error"));
      }
    }
    const buttons = [];
    buttons.push(button("Save answer to Answer Bank", "button button-secondary button-small", () => {
      const value = textarea.value.trim();
      if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
      call("answer", { question, answer: value }, restricted ? "Answer saved as restricted (requires per-use confirmation)." : "Answer saved as needs review. Approve it explicitly before reuse.");
    }));
    if (restricted) {
      buttons.push(button("Confirm for this application only", "button button-small", () => {
        const value = textarea.value.trim();
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        if (!window.confirm(`Confirm this restricted/legal answer for this application only?\n\n${question}\n\n${value}\n\nThis confirmation applies only to this application; the answer stays restricted and is never automatically reused.`)) return;
        call("confirm", { question, approve: true, answer: value }, "Answer confirmed for this application only (Answer Bank status remains restricted).");
      }));
    } else if (record.status === "needs_review") {
      buttons.push(button("Approve for automatic reuse", "button button-small", () => {
        const value = textarea.value.trim() || answerText;
        if (!window.confirm(`Approve this answer for automatic reuse when relevant?\n\n${question}\n\n${value}`)) return;
        call("approve", { question, approve: true }, "Answer approved for reuse when relevant.");
      }));
    } else if (record.status === "approved") {
      buttons.push(button("Use this approved answer for this application", "button button-small", () => {
        const value = textarea.value.trim() || answerText;
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        call("confirm", { question, approve: true, answer: value }, "Approved answer confirmed for this application.");
      }));
    } else {
      buttons.push(button("Confirm this answer for this application", "button button-small", () => {
        const value = textarea.value.trim();
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        if (!window.confirm(`Confirm this answer for this application?\n\n${question}\n\n${value}`)) return;
        call("confirm", { question, approve: true, answer: value }, "Answer confirmed for this application.");
      }));
    }
    card.appendChild(el("div", { class: "row" }, buttons));
    card.appendChild(actionMount);
  } else {
    card.appendChild(el("p", { class: "small approval-note", text: record.status === "approved" ? "Approved for reuse when relevant." : "Confirmed for this application only." }));
  }
  card.appendChild(el("div", { class: "meta-row" }, [
    record.updated_at ? el("span", { text: `Updated ${formatTimestamp(record.updated_at)}` }) : null,
    record.confirmed_at ? el("span", { text: `Confirmed ${formatTimestamp(record.confirmed_at)}` }) : null,
  ]));
  return card;
}

function buildSubmissionSection(detail, base, reload) {
  const section = el("section", { class: "card" });
  const submission = detail.submission || {};
  section.appendChild(el("h2", { text: "Submission & human approval" }));
  section.appendChild(el("p", { class: "small muted", text: "Job Agent never submits an application automatically and never bypasses CAPTCHA or application safeguards. You submit manually in your visible browser, then record the submission here." }));
  const statePill = submission.submitted
    ? el("span", { class: "pill pill-approved", text: `Submitted by user${submission.submitted_at ? " on " + formatTimestamp(submission.submitted_at) : ""}` })
    : submission.approved
      ? el("span", { class: "pill pill-primary", text: `Submission approved${submission.approved_at ? " on " + formatTimestamp(submission.approved_at) : ""}` })
      : el("span", { class: "pill pill-neutral", text: "Not approved for submission" });
  section.appendChild(el("div", { class: "row" }, [statePill]));
  if (submission.submitted && !submission.tracker_recorded) {
    const warning = submission.tracker_error ? `: ${submission.tracker_error}` : ".";
    section.appendChild(inlineAlert(`Submission recorded, but the Excel tracker was not updated${warning}`, "warning"));
    section.appendChild(el("div", { class: "row" }, [
      button("Retry tracker sync", "button button-secondary button-small", async () => {
        if (!window.confirm("Retry syncing this recorded submission into the Excel tracker? Duplicate rows are avoided.")) return;
        try {
          await api("POST", `${base}/submission/record`, { confirm: true });
          showToast("Tracker sync retried.", "success");
          reload();
        } catch (error) {
          showToast(errorMessage(error), "error");
        }
      }),
    ]));
  }
  const errorMount = el("div");
  const panel = el("div");
  const noteInput = el("input", { type: "text", attrs: { placeholder: "Optional submission note (e.g., confirmation reference)", "aria-label": "Submission note" } });
  section.appendChild(errorMount);
  section.appendChild(panel);

  function renderReview(data) {
    clear(panel);
    const card = el("div", { class: "sub-section" });
    card.appendChild(el("h3", { text: data.ready_for_submission ? "Ready for explicit human approval" : "Submission blockers" }));
    if (Array.isArray(data.blockers) && data.blockers.length) {
      card.appendChild(el("ul", { class: "evidence-list blocker-list" }, data.blockers.map((blocker) => el("li", { text: blocker }))));
    } else {
      card.appendChild(el("p", { class: "small", text: "No blockers remain. Human approval is still required." }));
    }
    card.appendChild(el("p", { class: "small muted", text: `Human approval: ${data.human_approved ? "given" : "required"} · Automatic submission: never.` }));
    if (data.ready_for_submission && !data.human_approved) {
      card.appendChild(el("div", { class: "row" }, [
        button("Approve submission (I will submit manually)", "button", async () => {
          if (!window.confirm(`Approve submission for ${detail.job.title || "this role"} at ${detail.job.company || "this company"}?\n\nThis records your approval to proceed with manual submission only. Job Agent does not submit applications automatically.`)) return;
          clear(errorMount);
          try {
            await api("POST", `${base}/submission/approve`, { approve: true });
            showToast("Submission approved. Submit manually in your browser, then record it here.", "success");
            reload();
          } catch (error) {
            errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
          }
        }),
      ]));
    }
    if (data.human_approved && !submission.submitted) {
      const instructions = el("div", { class: "sub-section" }, [
        el("p", { class: "small", text: "Next: open the application page in your visible browser, complete and submit the application yourself (including any CAPTCHA or portal steps). Job Agent never clicks final submit." }),
      ]);
      if (detail.job && detail.job.url) instructions.appendChild(linkButton("Open application page", detail.job.url, { newTab: true }));
      instructions.appendChild(el("div", { class: "field" }, [el("label", { text: "Submission note (optional)" }), noteInput]));
      instructions.appendChild(el("div", { class: "row" }, [
        button("I submitted this application myself — record it", "button", async () => {
          const today = new Date().toISOString().slice(0, 10);
          const message = `Record that you submitted ${detail.job.title || "this role"} at ${detail.job.company || "this company"} yourself?\n\nThis will:\n- mark the workflow stage as "Submitted by user"\n- record your confirmed submission date (${today})\n- add or update one row in the Excel tracker (duplicate rows are avoided)\n\nOnly continue if you actually submitted the application in your browser.`;
          if (!window.confirm(message)) return;
          clear(errorMount);
          try {
            const result = await api("POST", `${base}/submission/record`, { confirm: true, note: noteInput.value.trim() || undefined });
            showToast(result.tracker_recorded ? "Submission recorded and added to the Excel tracker." : "Submission recorded; tracker sync needs attention.", result.tracker_recorded ? "success" : "error");
            reload();
          } catch (error) {
            errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
          }
        }),
      ]));
      card.appendChild(instructions);
    }
    panel.appendChild(card);
  }

  async function loadReview() {
    clear(errorMount);
    showLoadingMessage(panel, "Checking submission readiness…");
    try {
      const data = await api("GET", `${base}/submission`);
      renderReview(data);
    } catch (error) {
      clear(panel);
      panel.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }
  const autoLoad = submission.approved || submission.submitted
    || (detail.resume && detail.resume.reviewed && detail.questions_reviewed);
  if (autoLoad) {
    loadReview();
  } else {
    section.appendChild(el("div", { class: "row" }, [
      button("Check submission readiness", "button button-secondary", loadReview),
    ]));
  }

  if (submission.submitted || detail.follow_up_note || detail.workflow_state === "Follow-up / completed") {
    const followUpCard = el("div", { class: "sub-section" }, [el("h3", { text: "Follow-up" })]);
    if (detail.follow_up_note) followUpCard.appendChild(el("p", { class: "small", text: `Current follow-up note: ${detail.follow_up_note}` }));
    const followInput = el("input", { type: "text", attrs: { placeholder: "Follow-up note (e.g., recruiter screen scheduled)", "aria-label": "Follow-up note" } });
    followUpCard.appendChild(el("div", { class: "row" }, [
      followInput,
      button("Save follow-up note", "button button-secondary button-small", async () => {
        clear(errorMount);
        try {
          await api("POST", `${base}/follow-up`, { note: followInput.value.trim() });
          showToast("Follow-up recorded.", "success");
          reload();
        } catch (error) {
          errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
        }
      }),
    ]));
    section.appendChild(followUpCard);
  }
  return section;
}

boot();
