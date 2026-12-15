/* Job Agent local onboarding UI — vanilla JS, no external dependencies or inline HTML injection. */
"use strict";

const state = {
  startup: null,
  screen: "loading",
  onboardingStep: "welcome",
  mainPage: "dashboard",
  reviewDraft: null,
  toastTimer: null,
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
    message += " " + details.errors.join("; ");
  }
  return message;
}

function formatDate(value) {
  if (!value) return "";
  return String(value);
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
  else if (page === "find-jobs") renderFindJobsPage(content);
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
  content.appendChild(el("h1", { text: "Dashboard" }));
  content.appendChild(el("div", { class: "placeholder-box" }, [
    el("h2", { text: "Job search dashboard — planned for Phase 8" }),
    el("p", { text: "Phase 7 provides onboarding, profile management, Answer Bank, preferences, and readiness. Full job discovery, ranked opportunity review, resume preparation, and application workflow screens will be built in Phase 8." }),
    el("p", { class: "small muted", text: "No job results or application metrics are shown here yet; nothing is fabricated." }),
  ]));
  const readinessCard = el("section", { class: "card" }, [
    el("div", { class: "row-between" }, [
      el("h2", { text: "Profile readiness" }),
      button("Refresh", "button button-secondary button-small", () => loadReadiness()),
    ]),
  ]);
  const mount = el("div");
  readinessCard.appendChild(mount);
  content.appendChild(readinessCard);
  async function loadReadiness() {
    clear(mount);
    mount.appendChild(el("p", { class: "muted", text: "Checking readiness…" }));
    try {
      const data = await api("GET", "/api/readiness");
      renderReadinessPanel(mount, data.readiness, {
        onTrackerInit: async () => {
          try {
            await api("POST", "/api/tracker/init", {});
            showToast("Empty tracker created.", "success");
            await loadReadiness();
          } catch (error) {
            showToast(errorMessage(error), "error");
          }
        },
      });
    } catch (error) {
      clear(mount);
      mount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }
  await loadReadiness();
}

function renderFindJobsPage(content) {
  clear(content);
  content.appendChild(el("h1", { text: "Find Jobs" }));
  content.appendChild(el("div", { class: "placeholder-box" }, [
    el("h2", { text: "Find Jobs — planned for Phase 8" }),
    el("p", { text: "This section will host the full job-search dashboard: approved-company scanning, complete job description review, Tier A/B/C rankings, gap explanations, and opportunity selection." }),
    el("p", { class: "small muted", text: "No sample or fake job listings are displayed." }),
  ]));
}

function renderApplicationsPage(content) {
  clear(content);
  content.appendChild(el("h1", { text: "My Applications" }));
  content.appendChild(el("div", { class: "placeholder-box" }, [
    el("h2", { text: "My Applications — planned for Phase 8" }),
    el("p", { text: "This section will show your application stages, tracker rows, document review, answer confirmation, and explicit human approval steps." }),
    el("p", { class: "small muted", text: "No fake applications or activity metrics are displayed." }),
  ]));
}

async function renderMyResumePage(content) {
  clear(content);
  content.appendChild(el("h1", { text: "My Resume" }));
  const card = el("section", { class: "card" }, [loadingBlock("Loading resume status…")]);
  content.appendChild(card);
  try {
    const [statusData, reviewData] = await Promise.all([
      api("GET", "/api/resume/status"),
      api("GET", "/api/resume/review"),
    ]);
    clear(card);
    const resume = statusData.resume || {};
    card.appendChild(el("div", { class: "row-between" }, [
      el("h2", { text: "Master resume" }),
      statusBadge(resume.status || "Unknown"),
    ]));
    const names = resume.master_resume_names || [];
    card.appendChild(el("p", { text: names.length ? "Preserved file(s): " + names.join(", ") : "No master resume file is present." }));
    card.appendChild(el("p", { class: "small muted", text: "The original master resume is preserved and never overwritten by resume review or tailoring." }));
    if (reviewData.present && reviewData.artifact) {
      const artifact = reviewData.artifact;
      card.appendChild(el("h2", { text: "Profile extraction review" }));
      card.appendChild(el("p", { text: artifact.confirmed ? "Reviewed resume details are confirmed and saved in your profile." : "A resume extraction is waiting for confirmation." }));
      if (!artifact.confirmed) {
        card.appendChild(button("Continue review in onboarding", "button button-secondary", () => {
          state.onboardingStep = "review";
          renderOnboarding();
        }));
      }
    }
    card.appendChild(el("div", { class: "row" }, [
      button("Profile Settings", "button", () => renderMain("profile")),
      button("Profile readiness", "button button-secondary", () => renderMain("dashboard")),
    ]));
  } catch (error) {
    clear(card);
    card.appendChild(inlineAlert(errorMessage(error), "error"));
    card.appendChild(button("Retry", "button", () => renderMyResumePage(content)));
  }
}

boot();
