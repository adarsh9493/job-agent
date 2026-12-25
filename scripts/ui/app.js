/* Job Agent local onboarding UI — vanilla JS, no external dependencies or inline HTML injection. */
"use strict";

const state = {
  startup: null,
  screen: "loading",
  onboardingStep: "welcome",
  mainPage: "dashboard",
  reviewDraft: null,
  reviewDraftDirty: false,
  reviewDraftSha: "",
  profileDraft: null,
  profileDraftDirty: false,
  preferencesDraft: null,
  preferencesDraftDirty: false,
  answerNewDraft: null,
  answerEditDraft: null,
  questionnaireDrafts: {},
  questionnaireErrors: {},
  questionnaireExpanded: {},
  toastTimer: null,
  opportunityKey: null,
  reviewSuggestion: null,
};

let lastRouteHref = null;

const view = document.getElementById("view");
const statusPill = document.getElementById("status-pill");
const toastEl = document.getElementById("toast");

const ONBOARDING_STEPS = Object.freeze([
  Object.freeze({ key: "welcome", number: 1, label: "Welcome", heading: "Welcome / profile initialization" }),
  Object.freeze({ key: "resume", number: 2, label: "Resume", heading: "Resume upload" }),
  Object.freeze({ key: "review", number: 3, label: "Review", heading: "Resume review" }),
  Object.freeze({ key: "profile", number: 4, label: "Profile", heading: "Complete profile" }),
  Object.freeze({ key: "answers", number: 5, label: "Answer Bank", heading: "Answer Bank" }),
  Object.freeze({ key: "preferences", number: 6, label: "Preferences", heading: "Job preferences" }),
  Object.freeze({ key: "readiness", number: 7, label: "Readiness", heading: "Profile readiness" }),
]);

const ONBOARDING_STEP_KEYS = Object.freeze(ONBOARDING_STEPS.map((item) => item.key));
const ONBOARDING_STEP_BY_KEY = Object.freeze(
  Object.fromEntries(ONBOARDING_STEPS.map((item) => [item.key, item]))
);

const MAIN_NAV = [
  { key: "dashboard", label: "Dashboard", icon: "dashboard", group: "Workspace" },
  { key: "find-jobs", label: "Find Jobs", icon: "briefcase", group: "Workspace" },
  { key: "applications", label: "My Applications", icon: "clipboard", group: "Workspace" },
  { key: "resume", label: "My Resume", icon: "file", group: "Documents" },
  { key: "answers", label: "Answer Bank", icon: "message", group: "Documents" },
  { key: "preferences", label: "Job Preferences", icon: "sliders", group: "Settings" },
  { key: "profile", label: "Profile Settings", icon: "user", group: "Settings" },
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

const OPERATION_ICONS = {
  profile: "user",
  resume_tailoring: "file",
  job_scanning: "search",
  answer_bank_reuse: "message",
  application_fill: "clipboard",
  preferences: "sliders",
  tracker: "grid",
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

const WORKFLOW_STAGE_ORDER = [
  "Discovered",
  "Analyzed",
  "Ready for review",
  "Resume prepared",
  "Application questions reviewed",
  "Ready for submission",
  "Submitted by user",
  "Follow-up / completed",
];

function isSubmissionLocked(detail) {
  const submission = (detail && detail.submission) || {};
  const state = detail && detail.workflow_state;
  return Boolean(submission.submitted || state === "Submitted by user" || state === "Follow-up / completed");
}

const ICONS = {
  dashboard: [
    ["rect", { x: 3, y: 3, width: 7, height: 7, rx: 1.6 }],
    ["rect", { x: 14, y: 3, width: 7, height: 7, rx: 1.6 }],
    ["rect", { x: 3, y: 14, width: 7, height: 7, rx: 1.6 }],
    ["rect", { x: 14, y: 14, width: 7, height: 7, rx: 1.6 }],
  ],
  briefcase: [
    ["rect", { x: 3, y: 7, width: 18, height: 13, rx: 2 }],
    ["path", { d: "M8.5 7V5.5A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.5 1.5V7" }],
    ["path", { d: "M3 12.5h18" }],
  ],
  clipboard: [
    ["rect", { x: 5, y: 4, width: 14, height: 17, rx: 2 }],
    ["path", { d: "M9 4.5V3.8A.8.8 0 0 1 9.8 3h4.4a.8.8 0 0 1 .8.8v.7" }],
    ["path", { d: "M9 10h6M9 14h6M9 18h4" }],
  ],
  file: [
    ["path", { d: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" }],
    ["path", { d: "M14 3v5h5" }],
    ["path", { d: "M9 13h6M9 17h4" }],
  ],
  message: [
    ["path", { d: "M21 12a8 8 0 0 1-8 8H5l-2 2V12a9 9 0 0 1 9-9h1a8 8 0 0 1 8 8z" }],
    ["path", { d: "M8.5 11h7M8.5 15h4" }],
  ],
  sliders: [
    ["path", { d: "M4 7h10M18 7h2M4 17h2M10 17h10" }],
    ["circle", { cx: 16, cy: 7, r: 2 }],
    ["circle", { cx: 8, cy: 17, r: 2 }],
  ],
  user: [
    ["circle", { cx: 12, cy: 8, r: 4 }],
    ["path", { d: "M4.5 20a7.5 7.5 0 0 1 15 0" }],
  ],
  refresh: [
    ["path", { d: "M20 11a8 8 0 0 0-14.8-3.5L4 9" }],
    ["path", { d: "M4 4v5h5" }],
    ["path", { d: "M4 13a8 8 0 0 0 14.8 3.5L20 15" }],
    ["path", { d: "M20 20v-5h-5" }],
  ],
  search: [
    ["circle", { cx: 11, cy: 11, r: 6.5 }],
    ["path", { d: "M20 20l-4.2-4.2" }],
  ],
  external: [
    ["path", { d: "M14 4h6v6" }],
    ["path", { d: "M20 4l-9 9" }],
    ["path", { d: "M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4" }],
  ],
  download: [
    ["path", { d: "M12 4v11" }],
    ["path", { d: "M7.5 11L12 15.5 16.5 11" }],
    ["path", { d: "M5 20h14" }],
  ],
  eye: [
    ["path", { d: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" }],
    ["circle", { cx: 12, cy: 12, r: 2.8 }],
  ],
  plus: [["path", { d: "M12 5v14M5 12h14" }]],
  check: [["path", { d: "M5 12.5l4.2 4.2L19 7" }]],
  alert: [
    ["path", { d: "M12 4l9 15H3z" }],
    ["path", { d: "M12 10v4M12 17h.01" }],
  ],
  "alert-circle": [
    ["circle", { cx: 12, cy: 12, r: 9 }],
    ["path", { d: "M12 8v5M12 16h.01" }],
  ],
  info: [
    ["circle", { cx: 12, cy: 12, r: 9 }],
    ["path", { d: "M12 11v5M12 8h.01" }],
  ],
  x: [["path", { d: "M6 6l12 12M18 6L6 18" }]],
  trash: [
    ["path", { d: "M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13" }],
    ["path", { d: "M10 11v5M14 11v5" }],
  ],
  edit: [
    ["path", { d: "M4 20h4l11-11a2.4 2.4 0 0 0-3.4-3.4L4.6 16.6z" }],
    ["path", { d: "M13.5 6.5l3.4 3.4" }],
  ],
  lock: [
    ["rect", { x: 5, y: 11, width: 14, height: 9, rx: 2 }],
    ["path", { d: "M8 11V8a4 4 0 0 1 8 0v3" }],
  ],
  shield: [
    ["path", { d: "M12 3l8 3v6c0 4.5-3.2 7.6-8 9-4.8-1.4-8-4.5-8-9V6z" }],
    ["path", { d: "M8.8 12.2l2.2 2.2 4.3-4.5" }],
  ],
  upload: [
    ["path", { d: "M12 16V5" }],
    ["path", { d: "M7.5 9.5L12 5l4.5 4.5" }],
    ["path", { d: "M5 20h14" }],
  ],
  calendar: [
    ["rect", { x: 4, y: 5, width: 16, height: 16, rx: 2 }],
    ["path", { d: "M4 10h16M8 3v4M16 3v4" }],
  ],
  building: [
    ["path", { d: "M4 21V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v16" }],
    ["path", { d: "M15 9h4a1 1 0 0 1 1 1v11" }],
    ["path", { d: "M8 8h3M8 12h3M8 16h3M3 21h18" }],
  ],
  clock: [
    ["circle", { cx: 12, cy: 12, r: 9 }],
    ["path", { d: "M12 7v5l3.2 2" }],
  ],
  "arrow-left": [
    ["path", { d: "M19 12H5" }],
    ["path", { d: "M11 6l-6 6 6 6" }],
  ],
  "arrow-right": [
    ["path", { d: "M5 12h14" }],
    ["path", { d: "M13 6l6 6-6 6" }],
  ],
  grid: [
    ["rect", { x: 4, y: 4, width: 16, height: 16, rx: 2 }],
    ["path", { d: "M4 10h16M10 4v16" }],
  ],
  robot: [
    ["rect", { x: 4, y: 8, width: 16, height: 11, rx: 2 }],
    ["path", { d: "M12 4v4M8.5 13h.01M15.5 13h.01M9 16.5h6" }],
  ],
  map: [
    ["path", { d: "M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" }],
    ["circle", { cx: 12, cy: 10, r: 2.5 }],
  ],
  send: [
    ["path", { d: "M21 3L10 14" }],
    ["path", { d: "M21 3l-7 18-4-7-7-4z" }],
  ],
};

function icon(name, size = 18) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("icon");
  for (const [tag, attrs] of ICONS[name] || ICONS.info) {
    const child = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) child.setAttribute(key, String(value));
    svg.appendChild(child);
  }
  return svg;
}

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
  const node = el("button", {
    class: className || "button",
    text: label,
    attrs: { type: "button" },
    disabled: Boolean(options.disabled),
    on: onClick ? { click: onClick } : {},
  });
  if (options.icon) node.insertBefore(icon(options.icon, options.iconSize || 16), node.firstChild);
  if (options.title) node.title = options.title;
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

function showToast(message, kind = "") {
  if (!toastEl) return;
  clearTimeout(state.toastTimer);
  clear(toastEl);
  const iconName = kind === "success" ? "check" : kind === "error" ? "alert-circle" : "info";
  toastEl.appendChild(icon(iconName, 16));
  toastEl.appendChild(el("span", { text: message }));
  toastEl.className = "toast" + (kind ? ` toast-${kind}` : "");
  toastEl.hidden = false;
  state.toastTimer = setTimeout(() => { toastEl.hidden = true; }, 4800);
}

function setPill(text, className) {
  if (!statusPill) return;
  statusPill.textContent = text;
  statusPill.className = `pill ${className || "pill-neutral"}`;
}

function pageHeader(title, description, actions, options = {}) {
  const heading = el("div", { class: "page-heading" });
  if (options.eyebrow) heading.appendChild(el("span", { class: "eyebrow", text: options.eyebrow }));
  heading.appendChild(el("h1", { text: title }));
  if (description) heading.appendChild(el("p", { class: "page-description", text: description }));
  const actionRow = el("div", { class: "page-actions" });
  if (Array.isArray(actions)) actions.forEach((action) => action && actionRow.appendChild(action));
  else if (actions) actionRow.appendChild(actions);
  return el("header", { class: "page-header" }, [heading, actionRow.childNodes.length ? actionRow : null]);
}

function emptyState(iconName, title, message, actions) {
  const wrap = el("div", { class: "empty-state" }, [
    el("span", { class: "empty-state-icon", attrs: { "aria-hidden": "true" } }, icon(iconName || "info", 22)),
    el("h3", { text: title }),
  ]);
  if (message) wrap.appendChild(el("p", { text: message }));
  if (actions) {
    const row = el("div", { class: "empty-state-actions" });
    if (Array.isArray(actions)) actions.forEach((action) => action && row.appendChild(action));
    else row.appendChild(actions);
    wrap.appendChild(row);
  }
  return wrap;
}

function confirmAction(options) {
  const settings = options || {};
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.className = "modal confirm-dialog";
    const titleId = `confirm-title-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    dialog.setAttribute("aria-labelledby", titleId);
    const iconWrap = el("div", { class: "confirm-icon " + (settings.tone === "danger" ? "confirm-icon-danger" : "") });
    iconWrap.appendChild(icon(settings.tone === "danger" ? "alert" : "shield", 20));
    const body = el("div", { class: "confirm-body" }, [
      el("h2", { text: settings.title || "Confirm action", attrs: { id: titleId } }),
      el("p", { class: "confirm-message", text: settings.message || "Are you sure you want to continue?" }),
    ]);
    const cancelButton = button(settings.cancelLabel || "Cancel", "button button-secondary", () => finish(false));
    const confirmButton = button(
      settings.confirmLabel || "Confirm",
      "button" + (settings.tone === "danger" ? " button-danger" : ""),
      () => finish(true)
    );
    confirmButton.classList.add("confirm-primary");
    const footer = el("div", { class: "confirm-actions" }, [cancelButton, confirmButton]);
    const panel = el("div", { class: "modal-panel" }, [
      el("div", { class: "confirm-content" }, [iconWrap, body]),
      footer,
    ]);
    dialog.appendChild(panel);
    function finish(value) {
      dialog.close();
      dialog.remove();
      resolve(value);
    }
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      finish(false);
    });
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) finish(false);
    });
    document.body.appendChild(dialog);
    dialog.showModal();
    cancelButton.focus();
  });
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
    return el("p", { class: "small muted evidence-empty", text: emptyText });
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
  const node = el("a", { attrs });
  if (options.icon) node.appendChild(icon(options.icon, 15));
  node.appendChild(el("span", { text: label }));
  return node;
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
  const iconName = kind === "success" ? "check" : kind === "warning" ? "alert" : kind === "info" ? "info" : "alert-circle";
  return el("div", { class: `alert alert-${kind}`, attrs: { role: kind === "error" ? "alert" : "status" } }, [
    el("span", { class: "alert-icon", attrs: { "aria-hidden": "true" } }, icon(iconName, 16)),
    el("span", { class: "alert-text", text: message }),
  ]);
}

function loadingBlock(text = "Loading…") {
  return el("div", { class: "card loading-card", attrs: { role: "status" } }, [
    el("span", { class: "spinner", attrs: { "aria-hidden": "true" } }),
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

/* ---------------------------------------------------------------- onboarding routing */

function isOnboardingStep(step) {
  return ONBOARDING_STEP_KEYS.includes(step);
}

function onboardingStepInfo(step) {
  return isOnboardingStep(step) ? ONBOARDING_STEP_BY_KEY[step] : ONBOARDING_STEP_BY_KEY.welcome;
}

function onboardingHash(step) {
  return `#/onboarding/${step}`;
}

function currentHref() {
  return `${window.location.pathname}${window.location.search}${window.location.hash}`;
}

function baseLocation() {
  return `${window.location.pathname}${window.location.search}`;
}

function onboardingLocation(step) {
  return `${baseLocation()}${onboardingHash(step)}`;
}

function readOnboardingRoute() {
  const hash = window.location.hash || "";
  if (!hash) return { present: false, step: null, invalid: false };
  const match = /^#\/?onboarding(?:\/([^/?#]*))?$/i.exec(hash);
  if (!match) return { present: false, step: null, invalid: false };
  let raw = String(match[1] || "").trim().toLowerCase();
  try { raw = decodeURIComponent(raw); } catch (error) { /* keep raw value */ }
  if (raw && isOnboardingStep(raw)) return { present: true, step: raw, invalid: false, raw };
  return { present: true, step: null, invalid: true, raw };
}

function setOnboardingHash(step, options = {}) {
  const target = onboardingLocation(step);
  if (currentHref() !== target) {
    if (options.replace) window.history.replaceState({ onboardingStep: step }, "", target);
    else window.history.pushState({ onboardingStep: step }, "", target);
  }
  lastRouteHref = target;
}

function clearOnboardingHash() {
  if (/^#\/?onboarding(?:\/|$)/i.test(window.location.hash || "")) {
    window.history.replaceState({}, "", baseLocation());
  }
  lastRouteHref = currentHref();
}

function fallbackOnboardingStep() {
  const startup = state.startup || {};
  if (isOnboardingStep(startup.step)) return startup.step;
  if (isOnboardingStep(state.onboardingStep)) return state.onboardingStep;
  return startup.profile_exists ? "resume" : "welcome";
}

function navigateOnboarding(step, options = {}) {
  const target = isOnboardingStep(step) ? step : fallbackOnboardingStep();
  state.screen = "onboarding";
  state.onboardingStep = target;
  setOnboardingHash(target, { replace: Boolean(options.replace) });
  renderOnboarding();
}

function onboardingStepStatus(step) {
  const startup = state.startup || {};
  const resume = startup.resume_status || {};
  const operations = (startup.readiness && startup.readiness.operations) || {};
  const profileStatus = startup.profile_status || "";
  if (step === "welcome") {
    if (profileStatus === "Invalid") return "Invalid";
    return startup.profile_exists ? "Completed" : "Not started";
  }
  if (step === "resume") {
    if (profileStatus === "Invalid" || resume.status === "Invalid") return "Invalid";
    if (!resume.present) return "Not started";
    if (resume.unconfirmed_review) return "In progress";
    return "Completed";
  }
  if (step === "review") {
    if (profileStatus === "Invalid" || resume.status === "Invalid") return "Invalid";
    if (!resume.review_present && !resume.present) return "Not started";
    if (resume.unconfirmed_review) return "Needs review";
    if (resume.review_confirmed || startup.resume_ready) return "Completed";
    return "In progress";
  }
  if (step === "profile") {
    if (profileStatus === "Invalid") return "Invalid";
    if (!startup.profile_exists) return "Not started";
    if (startup.profile_ready) return "Completed";
    const profileOp = operations.profile && operations.profile.status;
    if (profileOp === "Invalid") return "Invalid";
    if (profileOp === "Needs review") return "Needs review";
    return "In progress";
  }
  if (step === "answers") {
    const op = operations.answer_bank_reuse && operations.answer_bank_reuse.status;
    if (op === "Invalid") return "Invalid";
    if (op === "Ready") return "Completed";
    if (op === "Needs review") return "Needs review";
    if (op === "Missing") {
      const bank = (startup.readiness && startup.readiness.checks
        && startup.readiness.checks.answer_bank) || {};
      if (bank.exists && Number(bank.answer_count || 0) > 0) return "Needs review";
      return "Not started";
    }
    return "Not started";
  }
  if (step === "preferences") {
    const op = operations.preferences && operations.preferences.status;
    if (op === "Invalid") return "Invalid";
    if (op === "Ready") return "Completed";
    return "Not started";
  }
  if (step === "readiness") {
    if (profileStatus === "Invalid") return "Invalid";
    if (!startup.profile_exists) return "Not started";
    if (startup.profile_ready && startup.resume_ready) return "Completed";
    if (resume.unconfirmed_review
        || (operations.profile && operations.profile.status === "Needs review")
        || (operations.resume_tailoring && operations.resume_tailoring.status === "Needs review")) {
      return "Needs review";
    }
    return "In progress";
  }
  return "Not started";
}

function statusClassForStep(status) {
  return "step-status-" + String(status || "Not started").toLowerCase().replace(/[^a-z]+/g, "-");
}

function scrollCurrentStepIntoView(stepKey) {
  const steps = document.querySelector("#onboarding-step-nav .steps");
  if (!steps) return;
  const current = steps.querySelector(`[data-onboarding-step-item="${stepKey}"]`);
  if (!current) return;
  const stepsRect = steps.getBoundingClientRect();
  const currentRect = current.getBoundingClientRect();
  if (currentRect.left < stepsRect.left) {
    steps.scrollLeft -= Math.max(0, stepsRect.left - currentRect.left) + 8;
  } else if (currentRect.right > stepsRect.right) {
    steps.scrollLeft += Math.max(0, currentRect.right - stepsRect.right) + 8;
  }
}

function onboardingNavigatorSignature() {
  const current = isOnboardingStep(state.onboardingStep) ? state.onboardingStep : "welcome";
  const statuses = ONBOARDING_STEPS.map(
    (item) => `${item.key}:${onboardingStepStatus(item.key)}`
  ).join("|");
  return `${current}|${statuses}`;
}

function renderOnboardingStepNavigator() {
  const nav = document.getElementById("onboarding-step-nav");
  if (!nav) return;
  clear(nav);
  nav.dataset.signature = onboardingNavigatorSignature();
  const currentStep = isOnboardingStep(state.onboardingStep) ? state.onboardingStep : "welcome";
  const currentInfo = onboardingStepInfo(currentStep);
  const currentIndex = ONBOARDING_STEPS.indexOf(currentInfo);
  nav.appendChild(el("div", { class: "onboarding-progress-head" }, [
    el("span", {
      class: "eyebrow",
      text: `Step ${currentInfo.number} of ${ONBOARDING_STEPS.length}: ${currentInfo.label}`,
    }),
    el("span", { class: "small muted step-current-label", text: `Current step: ${currentInfo.heading}` }),
  ]));
  const list = el("ol", { class: "steps", attrs: { "aria-label": "Onboarding steps" } });
  for (const item of ONBOARDING_STEPS) {
    const info = onboardingStepInfo(item.key);
    const status = onboardingStepStatus(info.key);
    const isCurrent = info.key === currentStep;
    const classes = ["step", statusClassForStep(status)];
    if (isCurrent) classes.push("step-current");
    if (status === "Completed" && !isCurrent) classes.push("step-done");
    const number = el("span", {
      class: "step-number",
      text: String(info.number),
      attrs: { "aria-hidden": "true", "data-step-number": String(info.number) },
    });
    const linkAttrs = {
      href: onboardingHash(info.key),
      "data-onboarding-step": info.key,
      "data-step-number": String(info.number),
      class: "step-link",
    };
    if (isCurrent) linkAttrs["aria-current"] = "step";
    const link = el("a", {
      attrs: linkAttrs,
      on: {
        click: (event) => {
          if (event.defaultPrevented || event.button !== 0 || event.metaKey
              || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          navigateOnboarding(info.key);
        },
      },
    }, [
      number,
      el("span", { class: "step-label", text: info.label }),
    ]);
    const statusNode = el("span", {
      class: "step-status",
      text: status,
      attrs: { "data-step-status": status },
    });
    list.appendChild(el("li", {
      class: classes.join(" "),
      attrs: {
        "data-onboarding-step-item": info.key,
        "data-step-status": status,
        "data-step-number": String(info.number),
      },
    }, [link, statusNode]));
  }
  nav.appendChild(list);
  const prev = currentIndex > 0 ? ONBOARDING_STEPS[currentIndex - 1] : null;
  const next = currentIndex >= 0 && currentIndex < ONBOARDING_STEPS.length - 1
    ? ONBOARDING_STEPS[currentIndex + 1] : null;
  const controls = el("div", { class: "step-nav-controls" });
  let prevButton;
  if (prev) {
    prevButton = button(`Previous: ${prev.label}`, "button button-secondary button-small", () => navigateOnboarding(prev.key), { icon: "arrow-left", iconSize: 14 });
    prevButton.dataset.stepNav = "previous";
  } else {
    prevButton = button("Previous step", "button button-secondary button-small", () => {}, { disabled: true });
    prevButton.dataset.stepNav = "previous";
  }
  controls.appendChild(prevButton);
  let nextButton;
  if (next) {
    nextButton = button(`Next: ${next.label}`, "button button-secondary button-small", () => navigateOnboarding(next.key), { icon: "arrow-right", iconSize: 14 });
    nextButton.dataset.stepNav = "next";
  } else {
    nextButton = button("Next step", "button button-secondary button-small", () => {}, { disabled: true });
    nextButton.dataset.stepNav = "next";
  }
  controls.appendChild(nextButton);
  nav.appendChild(controls);
  scrollCurrentStepIntoView(currentStep);
}

function refreshOnboardingNavigator() {
  if (state.screen !== "onboarding") return;
  const nav = document.getElementById("onboarding-step-nav");
  if (!nav) return;
  if (nav.dataset.signature === onboardingNavigatorSignature()) {
    scrollCurrentStepIntoView(
      isOnboardingStep(state.onboardingStep) ? state.onboardingStep : "welcome"
    );
    return;
  }
  renderOnboardingStepNavigator();
}

async function refreshStartupSnapshot() {
  try {
    state.startup = await api("GET", "/api/startup");
  } catch (error) {
    return;
  }
  refreshOnboardingNavigator();
}

function syncRouteFromLocation() {
  const href = currentHref();
  if (href === lastRouteHref) return;
  lastRouteHref = href;
  if (state.screen === "loading" || state.screen === "recovery") return;
  const route = readOnboardingRoute();
  if (route.present) {
    if (route.step) {
      if (state.screen === "onboarding" && state.onboardingStep === route.step) return;
      state.screen = "onboarding";
      state.onboardingStep = route.step;
      renderOnboarding();
      return;
    }
    if (state.screen === "onboarding") {
      const fallback = fallbackOnboardingStep();
      state.onboardingStep = fallback;
      setOnboardingHash(fallback, { replace: true });
      renderOnboarding();
    } else if (state.screen === "main") {
      clearOnboardingHash();
      renderMain(state.mainPage || "dashboard");
    }
    return;
  }
  if (state.screen === "onboarding") {
    const startup = state.startup || {};
    if (startup.screen === "main") {
      clearOnboardingHash();
      renderMain("dashboard");
      return;
    }
    const fallback = fallbackOnboardingStep();
    state.onboardingStep = fallback;
    setOnboardingHash(fallback, { replace: true });
    renderOnboarding();
  } else if (state.screen === "main") {
    renderMain(state.mainPage || "dashboard");
  }
}

window.addEventListener("hashchange", syncRouteFromLocation);
window.addEventListener("popstate", syncRouteFromLocation);
let onboardingResizeFrame = null;
window.addEventListener("resize", () => {
  if (onboardingResizeFrame !== null) cancelAnimationFrame(onboardingResizeFrame);
  onboardingResizeFrame = requestAnimationFrame(() => {
    onboardingResizeFrame = null;
    if (state.screen !== "onboarding") return;
    scrollCurrentStepIntoView(
      isOnboardingStep(state.onboardingStep) ? state.onboardingStep : "welcome"
    );
  });
});
window.addEventListener("beforeunload", (event) => {
  const dirty = Boolean(
    (state.reviewDraft && state.reviewDraftDirty)
    || state.profileDraftDirty
    || state.preferencesDraftDirty
    || state.answerEditDraft
    || (state.answerNewDraft
        && (state.answerNewDraft.question || state.answerNewDraft.answer))
    || hasUnsavedQuestionnaireDrafts()
  );
  if (!dirty) return undefined;
  event.preventDefault();
  event.returnValue = "";
  return "";
});

/* ---------------------------------------------------------------- startup */

async function boot() {
  setPill("Loading", "pill-neutral");
  try {
    const startup = await api("GET", "/api/startup");
    state.startup = startup;
    const route = readOnboardingRoute();
    if (startup.screen === "recovery") {
      renderRecovery(startup);
      lastRouteHref = currentHref();
      return;
    }
    if (startup.screen === "main") {
      if (route.present && route.step && startup.profile_exists) {
        state.onboardingStep = route.step;
        setOnboardingHash(route.step, { replace: true });
        renderOnboarding();
        return;
      }
      if (route.present) {
        window.history.replaceState({}, "", baseLocation());
      }
      lastRouteHref = currentHref();
      renderMain("dashboard");
      return;
    }
    if (route.present && route.step) {
      state.onboardingStep = route.step;
      setOnboardingHash(route.step, { replace: true });
    } else if (route.invalid) {
      const fallback = isOnboardingStep(startup.step) ? startup.step : "welcome";
      state.onboardingStep = fallback;
      setOnboardingHash(fallback, { replace: true });
    } else {
      state.onboardingStep = isOnboardingStep(startup.step) ? startup.step : "welcome";
      setOnboardingHash(state.onboardingStep, { replace: true });
    }
    renderOnboarding();
  } catch (error) {
    view.classList.remove("shell-view");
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
  view.classList.remove("shell-view");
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
  const step = isOnboardingStep(state.onboardingStep) ? state.onboardingStep : "welcome";
  state.onboardingStep = step;
  setPill("Onboarding", "pill-primary");
  view.classList.remove("shell-view");
  clear(view);
  window.scrollTo({ top: 0, left: 0 });
  const shell = el("div", { class: "onboarding-shell" + (step === "welcome" ? " welcome-shell" : "") });
  const progress = el("div", { class: "onboarding-progress" });
  progress.appendChild(el("nav", {
    id: "onboarding-step-nav",
    class: "onboarding-step-nav",
    attrs: { "aria-label": "Onboarding step navigator" },
  }));
  shell.appendChild(progress);
  view.appendChild(shell);
  renderOnboardingStepNavigator();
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
      const nextStep = isOnboardingStep(state.startup.step) && state.startup.step !== "welcome"
        ? state.startup.step : "resume";
      showToast("Local profile prepared. Nothing was overwritten.", "success");
      navigateOnboarding(nextStep);
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      continueButton.disabled = false;
      continueButton.textContent = "Create local profile & continue";
    }
  });
  const features = [
    { icon: "lock", title: "Local by default", text: "Everything stays local on this computer in your private profile folder." },
    { icon: "shield", title: "Private resume processing", text: "Your resume is never sent to an external service, and nothing is uploaded without your action." },
    { icon: "check", title: "You confirm what is verified", text: "You review and confirm extracted profile information before it is saved as verified." },
    { icon: "send", title: "Human approval required", text: "Application submission always requires your explicit approval." },
  ];
  container.appendChild(el("section", { class: "hero-card" }, [
    el("div", { class: "hero-copy" }, [
      el("span", { class: "eyebrow" }, [icon("shield", 14), el("span", { text: "Local-first career workspace" })]),
      el("h1", { text: "Welcome to Job Agent" }),
      el("p", { class: "hero-lead", text: "Organize your profile, reuse approved application answers, evaluate complete job descriptions, and prepare tailored applications from your real experience." }),
      el("p", { class: "muted small", text: "This first step creates the local profile folders, an empty profile skeleton, and an empty Answer Bank only if they do not already exist." }),
      errorMount,
      el("div", { class: "row hero-actions" }, [continueButton]),
    ]),
    el("div", { class: "feature-grid" }, features.map((item) => el("article", { class: "feature-item" }, [
      el("span", { class: "feature-icon", attrs: { "aria-hidden": "true" } }, icon(item.icon, 18)),
      el("div", {}, [el("h3", { text: item.title }), el("p", { text: item.text })]),
    ]))),
  ]));
  container.appendChild(el("p", {
    class: "footer-note",
    text: "Privacy: personal data is stored under the Git-ignored profile root. No credentials or secrets are displayed in this UI.",
  }));
}

/* ---------------------------------------------------------------- resume upload */

function renderResumeStep(container) {
  const card = el("section", { class: "card upload-card" });
  card.appendChild(pageHeader(
    "Add your master resume",
    "Upload your current master resume. Job Agent extracts the available information into a review draft—nothing is saved to your confirmed profile until you review and confirm it.",
  ));
  card.appendChild(el("div", { class: "alert alert-info" }, [
    el("span", { class: "alert-icon", attrs: { "aria-hidden": "true" } }, icon("info", 16)),
    el("span", {}, [
      el("strong", { text: "Local processing only. " }),
      document.createTextNode("Accepted formats: PDF, DOCX, TXT, MD. Maximum size 10 MB. An unconfirmed pending resume can be replaced; a confirmed master resume is preserved and never overwritten."),
    ]),
  ]));
  const resumeInfo = state.startup && state.startup.resume_status ? state.startup.resume_status : {};
  const masterNames = Array.isArray(resumeInfo.master_resume_names) ? resumeInfo.master_resume_names : [];
  const confirmedMaster = Boolean(
    resumeInfo.review_confirmed
    || (resumeInfo.present && !resumeInfo.unconfirmed_review && resumeInfo.status === "Ready")
  );
  if (confirmedMaster) {
    card.appendChild(el("div", { class: "alert alert-warning", attrs: { id: "confirmed-master-notice" } }, [
      el("strong", { text: "Confirmed master resume protected: " }),
      document.createTextNode(
        (masterNames.length ? masterNames.join(", ") : "your master resume")
        + ". This confirmed master resume is never overwritten here. A separate explicit replacement process is required to replace it."
      ),
    ]));
  } else if (resumeInfo.unconfirmed_review) {
    card.appendChild(el("div", { class: "alert alert-warning", attrs: { id: "pending-resume-notice" } }, [
      el("strong", { text: "Pending resume awaiting confirmation: " }),
      document.createTextNode(
        (resumeInfo.review_filename || masterNames[0] || "an uploaded resume")
        + ". Uploading another file below replaces this pending resume and its unconfirmed extracted fields. Nothing is confirmed or saved to your profile until you review and confirm."
      ),
      button("Continue to review", "button button-secondary button-small", () => navigateOnboarding("review")),
    ]));
  } else if (masterNames.length) {
    card.appendChild(el("div", { class: "alert alert-warning" }, [
      el("strong", { text: "Existing master resume: " }),
      document.createTextNode(masterNames.join(", ") + ". Uploading another file will not overwrite it."),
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
      const uploadResult = await uploadResumeFile(selectedFile, (percent) => {
        progress.value = percent;
        progressText.textContent = `Uploading… ${percent}%`;
      });
      progress.value = 100;
      progressText.textContent = "Resume processed. Opening review…";
      state.reviewDraft = null;
      state.reviewDraftDirty = false;
      state.reviewDraftSha = "";
      try {
        state.startup = await api("GET", "/api/startup");
      } catch (error) { /* startup refresh is optional */ }
      showToast(
        uploadResult && uploadResult.replaced_pending
          ? "Pending resume replaced. Review the new extracted information before confirming."
          : "Resume extracted. Review the extracted information before confirming.",
        "success"
      );
      navigateOnboarding("review");
    } catch (error) {
      progress.hidden = true;
      progressText.hidden = true;
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      uploadButton.disabled = false;
      uploadButton.textContent = "Upload resume";
    }
  });
  fileInput.setAttribute("id", "resume-file");
  card.appendChild(el("div", { class: "upload-zone" }, [
    el("span", { class: "upload-zone-icon", attrs: { "aria-hidden": "true" } }, icon("upload", 22)),
    el("div", { class: "upload-zone-copy" }, [
      el("label", { attrs: { for: "resume-file" }, text: "Resume file" }),
      el("span", { class: "hint", text: "PDF, DOCX, TXT, or MD · maximum 10 MB · original preserved" }),
    ]),
    fileInput,
    fileInfo,
  ]));
  card.appendChild(progress);
  card.appendChild(progressText);
  card.appendChild(errorMount);
  card.appendChild(el("div", { class: "form-actions" }, [uploadButton]));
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
  for (const key of ["education", "skills", "projects", "certifications", "employers", "job_titles", "employment_dates", "professional_experience", "missing_sections", "review_flags", "unassigned_experience"]) {
    if (Array.isArray(src[key])) out[key] = src[key].map((item) => String(item));
  }
  if (Array.isArray(src.experience)) {
    out.experience = src.experience.map((entry) => {
      if (typeof entry === "string") {
        return { title: entry, employer: "", dates: "", details: [], projects: [] };
      }
      const item = entry && typeof entry === "object" ? entry : {};
      const projects = Array.isArray(item.projects)
        ? item.projects.map((project) => {
          if (typeof project === "string") {
            return { name: project, dates: "", details: [] };
          }
          const value = project && typeof project === "object" ? project : {};
          return {
            ...value,
            name: typeof value.name === "string" ? value.name : "",
            dates: typeof value.dates === "string" ? value.dates : "",
            details: Array.isArray(value.details) ? value.details.map(String)
              : (typeof value.details === "string"
                ? value.details.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
                : []),
          };
        })
        : [];
      return {
        ...item,
        title: typeof item.title === "string" ? item.title : "",
        employer: typeof item.employer === "string" ? item.employer : "",
        dates: typeof item.dates === "string" ? item.dates : "",
        details: Array.isArray(item.details) ? item.details.map(String)
          : (typeof item.details === "string"
            ? item.details.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
            : []),
        projects,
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
  const sourceFilename = artifact && artifact.source_resume && artifact.source_resume.filename
    ? artifact.source_resume.filename : "";
  const sourceSha = artifact && artifact.source_resume && artifact.source_resume.sha256
    ? artifact.source_resume.sha256 : "";
  const markReviewDirty = () => {
    state.reviewDraft = extracted;
    state.reviewDraftDirty = true;
    if (sourceSha) state.reviewDraftSha = sourceSha;
  };
  container.appendChild(el("div", { class: "alert alert-warning" }, [
    el("strong", { text: "Unconfirmed extraction. " }),
    document.createTextNode("These details were extracted from your resume and are not verified yet. Edit or remove anything incorrect, then confirm explicitly."),
  ]));
  if (sourceFilename) {
    container.appendChild(el("div", { class: "notice-inline", attrs: { id: "review-source-filename" } }, [
      icon("file", 15),
      el("span", { class: "small muted", text: `Source resume: ${sourceFilename}` }),
    ]));
  }
  container.appendChild(pageHeader(
    "Review extracted information",
    "Fields are editable. Blank fields stay blank; nothing is invented or inferred. Work authorization, sponsorship, salary, and legal eligibility are never inferred from your resume.",
  ));
  if (Array.isArray(extracted.missing_sections) && extracted.missing_sections.length) {
    container.appendChild(el("div", { class: "notice-inline" }, [
      icon("info", 15),
      el("span", { class: "small muted", text: "Sections not found in the resume: " + extracted.missing_sections.join(", ") }),
    ]));
  }
  if (Array.isArray(extracted.review_flags) && extracted.review_flags.length) {
    const flagList = el("ul", { class: "evidence-list" }, extracted.review_flags.map((flag) => el("li", { text: String(flag) })));
    const flagAlert = el("div", { class: "alert alert-warning", attrs: { id: "review-flags" } }, [
      el("strong", { text: "Manual review needed. " }),
      document.createTextNode("Some resume content could not be assigned to an employment record with confidence. Nothing was invented; review the notes below."),
      flagList,
    ]);
    container.appendChild(flagAlert);
  }
  if (Array.isArray(extracted.unassigned_experience) && extracted.unassigned_experience.length) {
    container.appendChild(el("div", { class: "alert alert-info", attrs: { id: "unassigned-experience" } }, [
      el("strong", { text: "Unassigned experience content (preserved for manual review): " }),
      document.createTextNode(extracted.unassigned_experience.join(" · ")),
    ]));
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
    const optionalLabel = optional && !label.toLowerCase().includes("optional") ? " (optional)" : "";
    const input = el("input", { type: key === "email" ? "email" : "text", value: extracted.identity[key] || "", attrs: { "aria-label": label + optionalLabel } });
    input.addEventListener("input", () => { extracted.identity[key] = input.value; markReviewDirty(); });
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
      const title = el("input", { type: "text", value: entry.title || "", attrs: { "aria-label": `Role ${index + 1} job title` } });
      title.addEventListener("input", () => { entry.title = title.value; markReviewDirty(); });
      const employer = el("input", { type: "text", value: entry.employer || "", attrs: { "aria-label": `Role ${index + 1} employer` } });
      employer.addEventListener("input", () => { entry.employer = employer.value; markReviewDirty(); });
      const dates = el("input", { type: "text", value: entry.dates || "", attrs: { "aria-label": `Role ${index + 1} employment dates` } });
      dates.addEventListener("input", () => { entry.dates = dates.value; markReviewDirty(); });
      const details = el("textarea", { value: (entry.details || []).join("\n"), attrs: { "aria-label": `Role ${index + 1} responsibilities or highlights` } });
      details.addEventListener("input", () => {
        entry.details = details.value.split("\n").map((line) => line.trim()).filter(Boolean);
        markReviewDirty();
      });
      const remove = button("Remove role", "button button-danger button-small", () => {
        extracted.experience.splice(index, 1);
        markReviewDirty();
        renderExperience();
      });
      if (!Array.isArray(entry.projects)) entry.projects = [];
      const projectsMount = el("div", { class: "nested-projects", attrs: { "data-role-projects": String(index + 1) } });
      projectsMount.appendChild(el("div", { class: "row-between nested-projects-head" }, [
        el("h4", { text: "Projects under this role" }),
        button("Add project", "button button-secondary button-small", () => {
          if (!Array.isArray(entry.projects)) entry.projects = [];
          entry.projects.push({ name: "", dates: "", details: [] });
          markReviewDirty();
          renderExperience();
        }, { icon: "plus", iconSize: 14 }),
      ]));
      if (!entry.projects.length) {
        projectsMount.appendChild(el("p", { class: "small muted", text: "No projects added for this role." }));
      }
      entry.projects.forEach((project, projectIndex) => {
        if (!project || typeof project !== "object") {
          entry.projects[projectIndex] = { name: String(project || ""), dates: "", details: [] };
        }
        const currentProject = entry.projects[projectIndex];
        if (!Array.isArray(currentProject.details)) currentProject.details = [];
        const projectName = el("input", {
          type: "text",
          value: currentProject.name || "",
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} name` },
        });
        projectName.addEventListener("input", () => { currentProject.name = projectName.value; markReviewDirty(); });
        const projectDates = el("input", {
          type: "text",
          value: currentProject.dates || "",
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} dates` },
        });
        projectDates.addEventListener("input", () => { currentProject.dates = projectDates.value; markReviewDirty(); });
        const projectDetails = el("textarea", {
          value: (currentProject.details || []).join("\n"),
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} details` },
        });
        projectDetails.addEventListener("input", () => {
          currentProject.details = projectDetails.value.split("\n").map((line) => line.trim()).filter(Boolean);
          markReviewDirty();
        });
        const removeProject = button("Remove project", "button button-danger button-small", () => {
          entry.projects.splice(projectIndex, 1);
          markReviewDirty();
          renderExperience();
        });
        projectsMount.appendChild(el("div", { class: "entry-card nested-project-card", attrs: { "data-project-index": String(projectIndex + 1) } }, [
          el("div", { class: "row-between" }, [
            el("h3", { text: `Project ${projectIndex + 1}` }),
            removeProject,
          ]),
          el("div", { class: "grid grid-2" }, [
            el("div", { class: "field" }, [el("label", { text: "Project name" }), projectName]),
            el("div", { class: "field" }, [el("label", { text: "Project dates" }), projectDates]),
          ]),
          el("div", { class: "field" }, [
            el("label", { text: "Project responsibilities / achievements (one per line)" }),
            projectDetails,
          ]),
        ]));
      });
      expMount.appendChild(el("div", { class: "entry-card role-card", attrs: { "data-role-index": String(index + 1) } }, [
        el("div", { class: "row-between" }, [el("h3", { text: `Role ${index + 1}` }), remove]),
        el("div", { class: "grid grid-2" }, [
          el("div", { class: "field" }, [el("label", { text: "Job title" }), title]),
          el("div", { class: "field" }, [el("label", { text: "Employer" }), employer]),
          el("div", { class: "field" }, [el("label", { text: "Employment dates" }), dates]),
        ]),
        el("div", { class: "field" }, [
          el("label", { text: "Role responsibilities / highlights (one per line)" }),
          details,
        ]),
        projectsMount,
      ]));
    });
    expMount.appendChild(el("div", { class: "row" }, [
      button("Add role", "button button-secondary button-small", () => {
        extracted.experience.push({ title: "", employer: "", dates: "", details: [], projects: [] });
        markReviewDirty();
        renderExperience();
      }),
    ]));
  };
  renderExperience();
  expSection.appendChild(expMount);
  container.appendChild(expSection);

  const skillsSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Technical skills" })]);
  listEditor(skillsSection, "Skills", extracted.skills, markReviewDirty);
  container.appendChild(skillsSection);

  const eduSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Education" })]);
  listEditor(eduSection, "Education", extracted.education, markReviewDirty);
  container.appendChild(eduSection);

  const projSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Projects" })]);
  listEditor(projSection, "Projects", extracted.projects, markReviewDirty, true);
  container.appendChild(projSection);

  const certSection = el("section", { class: "card card-tight" }, [el("h2", { text: "Certifications" })]);
  listEditor(certSection, "Certifications", extracted.certifications, markReviewDirty, true);
  container.appendChild(certSection);

  const errorMount = el("div");
  const saveDraftButton = button("Save draft", "button button-secondary", async () => {
    clear(errorMount);
    saveDraftButton.disabled = true;
    try {
      const result = await api("PUT", "/api/resume/review", { extracted });
      extracted = normalizeExtracted(result.artifact.extracted);
      state.reviewDraft = extracted;
      state.reviewDraftDirty = false;
      state.reviewDraftSha = (result.artifact.source_resume && result.artifact.source_resume.sha256) || "";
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
      state.reviewDraftDirty = false;
      state.reviewDraftSha = "";
      showToast("Profile confirmed. You can continue to the Answer Bank.", "success");
      navigateOnboarding(state.startup.profile_ready ? "answers" : "profile");
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
      confirmButton.disabled = false;
      confirmButton.textContent = "Confirm profile details";
    }
  });
  const backToUploadButton = button("Back to upload", "button button-secondary", () => navigateOnboarding("resume"));
  container.appendChild(el("div", { class: "card" }, [
    errorMount,
    el("div", { class: "row" }, [backToUploadButton, saveDraftButton, confirmButton]),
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
      state.reviewDraft = null;
      state.reviewDraftDirty = false;
      state.reviewDraftSha = "";
      card.appendChild(el("p", { text: "No resume review is available yet." }));
      card.appendChild(el("div", { class: "row" }, [
        button("Upload a resume", "button", () => navigateOnboarding("resume")),
      ]));
      return;
    }
    if (data.artifact.confirmed) {
      state.reviewDraft = null;
      state.reviewDraftDirty = false;
      state.reviewDraftSha = "";
      const extracted = normalizeExtracted(data.artifact.extracted);
      card.appendChild(el("h1", { text: "Resume review confirmed" }));
      card.appendChild(el("div", { class: "alert alert-success", text: "These reviewed fields have been saved to your confirmed profile. You can edit profile details later in Profile Settings." }));
      const sourceName = data.artifact.source_resume && data.artifact.source_resume.filename
        ? data.artifact.source_resume.filename : "";
      if (sourceName) card.appendChild(el("p", { class: "small muted", text: `Confirmed source resume: ${sourceName}` }));
      card.appendChild(el("p", { class: "small muted", text: `Confirmed name: ${extracted.identity.legal_name || "(not set)"} · Skills: ${extracted.skills.length} · Roles: ${extracted.experience.length}` }));
      card.appendChild(el("div", { class: "row" }, [
        button("Continue to Answer Bank", "button", () => {
          navigateOnboarding(state.startup && state.startup.profile_ready ? "answers" : "profile");
        }),
        button("Edit profile settings", "button button-secondary", () => navigateOnboarding("profile")),
      ]));
      return;
    }
    const sha = (data.artifact.source_resume && data.artifact.source_resume.sha256) || "";
    const useDraft = Boolean(state.reviewDraft && state.reviewDraftDirty && state.reviewDraftSha === sha);
    const extracted = normalizeExtracted(useDraft ? state.reviewDraft : data.artifact.extracted);
    state.reviewDraft = extracted;
    state.reviewDraftSha = sha;
    if (!useDraft) state.reviewDraftDirty = false;
    clear(mount);
    buildReviewForm(mount, data.artifact, extracted);
  } catch (error) {
    clear(card);
    card.appendChild(el("h1", { text: "Resume review" }));
    card.appendChild(inlineAlert(errorMessage(error), "error"));
    card.appendChild(el("div", { class: "row" }, [
      button("Retry", "button", () => navigateOnboarding("review")),
      button("Back to upload", "button button-secondary", () => navigateOnboarding("resume")),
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
  const useStoredDraft = Boolean(onboarding && state.profileDraft && state.profileDraftDirty);
  const draft = JSON.parse(JSON.stringify(useStoredDraft ? state.profileDraft : data.profile));
  draft.identity = draft.identity && typeof draft.identity === "object" ? draft.identity : {};
  draft.work_authorization = draft.work_authorization && typeof draft.work_authorization === "object" ? draft.work_authorization : {};
  const markProfileDirty = () => {
    if (!onboarding) return;
    if (Array.isArray(experienceEntries)) {
      draft.experience = experienceEntries.map((entry) => {
        const { projects, ...metadata } = entry;
        return {
          ...metadata,
          title: String(entry.title || ""),
          employer: String(entry.employer || ""),
          dates: String(entry.dates || ""),
          details: Array.isArray(entry.details) ? entry.details.map(String) : [],
          projects: Array.isArray(projects)
            ? projects.map((project) => {
              const { ...projectMeta } = project;
              return {
                ...projectMeta,
                name: String(project.name || ""),
                dates: String(project.dates || ""),
                details: Array.isArray(project.details) ? project.details.map(String) : [],
              };
            })
            : [],
        };
      });
    }
    state.profileDraft = draft;
    state.profileDraftDirty = true;
  };
  const splitLines = (value) => String(value || "").split("\n").map((line) => line.trim()).filter(Boolean);

  container.appendChild(pageHeader(
    onboarding ? "Complete your profile" : "Profile Settings",
    onboarding ? "Some required details are missing. Fill them in below; work authorization is never inferred from your resume." : "Update your confirmed profile information. Changes are validated before saving.",
  ));

  const errorMount = el("div");
  const formCard = el("section", { class: "card form-card" });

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
    const optionalLabel = optional && !label.toLowerCase().includes("optional") ? " (optional)" : "";
    const input = el("input", { type, value: draft.identity[key] || "", attrs: { "aria-label": label + optionalLabel } });
    input.addEventListener("input", () => { draft.identity[key] = input.value; markProfileDirty(); });
    idGrid.appendChild(el("div", { class: "field" }, [
      el("label", { text: label + optionalLabel }),
      input,
    ]));
  }
  formCard.appendChild(idGrid);

  formCard.appendChild(el("h2", { text: "Work authorization" }));
  formCard.appendChild(el("p", { class: "small muted", text: "Enter this explicitly yourself. It is never inferred, and you can leave sensitive details blank until you need them." }));
  const authGrid = el("div", { class: "grid grid-2" });
  const statusField = el("input", { type: "text", value: draft.work_authorization.status || "", attrs: { placeholder: "e.g., US citizen / green card / visa type", "aria-label": "Work authorization status" } });
  statusField.addEventListener("input", () => { draft.work_authorization.status = statusField.value; markProfileDirty(); });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Work authorization status" }), statusField]));
  const visaField = el("input", { type: "text", value: draft.work_authorization.visa_type || "", attrs: { placeholder: "Optional", "aria-label": "Visa type (optional)" } });
  visaField.addEventListener("input", () => { draft.work_authorization.visa_type = visaField.value; markProfileDirty(); });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Visa type (optional)" }), visaField]));
  const expiryField = el("input", { type: "text", value: draft.work_authorization.expiry || "", attrs: { placeholder: "Optional", "aria-label": "Expiry (optional)" } });
  expiryField.addEventListener("input", () => { draft.work_authorization.expiry = expiryField.value; markProfileDirty(); });
  authGrid.appendChild(el("div", { class: "field" }, [el("label", { text: "Expiry (optional)" }), expiryField]));
  const boolSelect = (key, label) => {
    const current = draft.work_authorization[key];
    const select = el("select", { attrs: { "aria-label": label } }, [
      el("option", { value: "", text: "Not specified", selected: current === undefined || current === null || current === "" }),
      el("option", { value: "true", text: "Yes", selected: current === true || current === "true" }),
      el("option", { value: "false", text: "No", selected: current === false || current === "false" }),
    ]);
    select.addEventListener("change", () => {
      if (select.value === "true") draft.work_authorization[key] = true;
      else if (select.value === "false") draft.work_authorization[key] = false;
      else draft.work_authorization[key] = null;
      markProfileDirty();
    });
    return el("div", { class: "field" }, [el("label", { text: label }), select]);
  };
  authGrid.appendChild(boolSelect("sponsorship_now", "Sponsorship needed now (optional)"));
  authGrid.appendChild(boolSelect("sponsorship_future", "Sponsorship needed in future (optional)"));
  formCard.appendChild(authGrid);

  formCard.appendChild(el("h2", { text: "Skills and background" }));
  const skillsArea = el("textarea", { value: (Array.isArray(draft.skills) ? draft.skills : []).join("\n"), attrs: { placeholder: "One skill per line", "aria-label": "Technical skills (one per line, optional)" } });
  skillsArea.addEventListener("input", () => { draft.skills = splitLines(skillsArea.value); markProfileDirty(); });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Technical skills (one per line, optional)" }),
    skillsArea,
  ]));
  const educationArea = el("textarea", { value: (Array.isArray(draft.education) ? draft.education : []).join("\n"), attrs: { placeholder: "One education entry per line", "aria-label": "Education (one per line, optional)" } });
  educationArea.addEventListener("input", () => { draft.education = splitLines(educationArea.value); markProfileDirty(); });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Education (one per line, optional)" }),
    educationArea,
  ]));
  const projectsArea = el("textarea", { value: (Array.isArray(draft.projects) ? draft.projects : []).join("\n"), attrs: { placeholder: "One project per line", "aria-label": "Projects (one per line, optional)" } });
  projectsArea.addEventListener("input", () => { draft.projects = splitLines(projectsArea.value); markProfileDirty(); });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Projects (one per line, optional)" }),
    projectsArea,
  ]));
  const certArea = el("textarea", { value: (Array.isArray(draft.certifications) ? draft.certifications : []).join("\n"), attrs: { placeholder: "One certification per line", "aria-label": "Certifications (one per line, optional)" } });
  certArea.addEventListener("input", () => { draft.certifications = splitLines(certArea.value); markProfileDirty(); });
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Certifications (one per line, optional)" }),
    certArea,
  ]));
  const experienceEntries = (Array.isArray(draft.experience) ? draft.experience : []).map((entry) => {
    if (typeof entry === "string") {
      return { title: entry, employer: "", dates: "", details: [], projects: [] };
    }
    const item = entry && typeof entry === "object" ? entry : {};
    const projects = Array.isArray(item.projects)
      ? item.projects.map((project) => {
        if (typeof project === "string") {
          return { name: project, dates: "", details: [] };
        }
        const value = project && typeof project === "object" ? project : {};
        return {
          ...value,
          name: typeof value.name === "string" ? value.name : "",
          dates: typeof value.dates === "string" ? value.dates : "",
          details: Array.isArray(value.details) ? value.details.map(String)
            : (typeof value.details === "string"
              ? value.details.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
              : []),
        };
      })
      : [];
    return {
      ...item,
      title: typeof item.title === "string" ? item.title : "",
      employer: typeof item.employer === "string" ? item.employer : "",
      dates: typeof item.dates === "string" ? item.dates : "",
      details: Array.isArray(item.details) ? item.details.map(String)
        : (typeof item.details === "string"
          ? item.details.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
          : []),
      projects,
    };
  });
  const experienceMount = el("div");
  function renderExperienceEditor() {
    clear(experienceMount);
    if (!experienceEntries.length) {
      experienceMount.appendChild(el("p", { class: "small muted", text: "No experience entries yet. Add only roles that are genuinely yours." }));
    }
    experienceEntries.forEach((entry, index) => {
      const titleInput = el("input", { type: "text", value: entry.title, attrs: { "aria-label": `Role ${index + 1} job title` } });
      titleInput.addEventListener("input", () => { entry.title = titleInput.value; markProfileDirty(); });
      const employerInput = el("input", { type: "text", value: entry.employer, attrs: { "aria-label": `Role ${index + 1} employer` } });
      employerInput.addEventListener("input", () => { entry.employer = employerInput.value; markProfileDirty(); });
      const datesInput = el("input", { type: "text", value: entry.dates, attrs: { "aria-label": `Role ${index + 1} dates` } });
      datesInput.addEventListener("input", () => { entry.dates = datesInput.value; markProfileDirty(); });
      const detailsInput = el("textarea", { value: entry.details.join("\n"), attrs: { "aria-label": `Role ${index + 1} responsibilities` } });
      detailsInput.addEventListener("input", () => {
        entry.details = detailsInput.value.split("\n").map((line) => line.trim()).filter(Boolean);
        markProfileDirty();
      });
      const remove = button("Remove role", "button button-danger button-small", () => {
        experienceEntries.splice(index, 1);
        markProfileDirty();
        renderExperienceEditor();
      });
      if (!Array.isArray(entry.projects)) entry.projects = [];
      const projectsMount = el("div", { class: "nested-projects", attrs: { "data-role-projects": String(index + 1) } });
      projectsMount.appendChild(el("div", { class: "row-between nested-projects-head" }, [
        el("h4", { text: "Projects under this role" }),
        button("Add project", "button button-secondary button-small", () => {
          if (!Array.isArray(entry.projects)) entry.projects = [];
          entry.projects.push({ name: "", dates: "", details: [] });
          markProfileDirty();
          renderExperienceEditor();
        }, { icon: "plus", iconSize: 14 }),
      ]));
      if (!entry.projects.length) {
        projectsMount.appendChild(el("p", { class: "small muted", text: "No projects added for this role." }));
      }
      entry.projects.forEach((project, projectIndex) => {
        if (!project || typeof project !== "object") {
          entry.projects[projectIndex] = { name: String(project || ""), dates: "", details: [] };
        }
        const currentProject = entry.projects[projectIndex];
        if (!Array.isArray(currentProject.details)) currentProject.details = [];
        const projectName = el("input", {
          type: "text",
          value: currentProject.name || "",
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} name` },
        });
        projectName.addEventListener("input", () => { currentProject.name = projectName.value; markProfileDirty(); });
        const projectDates = el("input", {
          type: "text",
          value: currentProject.dates || "",
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} dates` },
        });
        projectDates.addEventListener("input", () => { currentProject.dates = projectDates.value; markProfileDirty(); });
        const projectDetails = el("textarea", {
          value: (currentProject.details || []).join("\n"),
          attrs: { "aria-label": `Role ${index + 1} project ${projectIndex + 1} details` },
        });
        projectDetails.addEventListener("input", () => {
          currentProject.details = projectDetails.value.split("\n").map((line) => line.trim()).filter(Boolean);
          markProfileDirty();
        });
        const removeProject = button("Remove project", "button button-danger button-small", () => {
          entry.projects.splice(projectIndex, 1);
          markProfileDirty();
          renderExperienceEditor();
        });
        projectsMount.appendChild(el("div", { class: "entry-card nested-project-card", attrs: { "data-project-index": String(projectIndex + 1) } }, [
          el("div", { class: "row-between" }, [
            el("h3", { text: `Project ${projectIndex + 1}` }),
            removeProject,
          ]),
          el("div", { class: "grid grid-2" }, [
            el("div", { class: "field" }, [el("label", { text: "Project name" }), projectName]),
            el("div", { class: "field" }, [el("label", { text: "Project dates" }), projectDates]),
          ]),
          el("div", { class: "field" }, [
            el("label", { text: "Project responsibilities (one per line)" }),
            projectDetails,
          ]),
        ]));
      });
      experienceMount.appendChild(el("div", { class: "entry-card role-card", attrs: { "data-role-index": String(index + 1) } }, [
        el("div", { class: "row-between" }, [el("h3", { text: `Role ${index + 1}` }), remove]),
        el("div", { class: "grid grid-2" }, [
          el("div", { class: "field" }, [el("label", { text: "Job title" }), titleInput]),
          el("div", { class: "field" }, [el("label", { text: "Employer" }), employerInput]),
          el("div", { class: "field" }, [el("label", { text: "Dates" }), datesInput]),
        ]),
        el("div", { class: "field" }, [
          el("label", { text: "Role responsibilities / highlights (one per line)" }),
          detailsInput,
        ]),
        projectsMount,
      ]));
    });
    experienceMount.appendChild(el("div", { class: "row" }, [
      button("Add role", "button button-secondary button-small", () => {
        experienceEntries.push({ title: "", employer: "", dates: "", details: [], projects: [] });
        markProfileDirty();
        renderExperienceEditor();
      }, { icon: "plus", iconSize: 14 }),
    ]));
  }
  renderExperienceEditor();
  formCard.appendChild(el("div", { class: "field" }, [
    el("span", { class: "field-label", text: "Experience entries (optional)" }),
    el("span", { class: "hint", text: "Each role supports title, employer, employment dates, role responsibilities, and nested projects with their own dates." }),
    experienceMount,
  ]));

  const saveButton = button("Save profile", "button", async () => {
    clear(errorMount);
    const payload = JSON.parse(JSON.stringify(draft));
    payload.identity = Object.fromEntries(Object.entries(payload.identity).map(([k, v]) => [k, String(v || "").trim()]));
    payload.work_authorization = Object.fromEntries(Object.entries(payload.work_authorization).map(([k, v]) => [k, typeof v === "string" ? v.trim() : v]));
    payload.skills = skillsArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.education = educationArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.projects = projectsArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.certifications = certArea.value.split("\n").map((line) => line.trim()).filter(Boolean);
    payload.experience = experienceEntries.map((entry) => {
      const { projects, ...metadata } = entry;
      return {
        ...metadata,
        title: entry.title.trim(),
        employer: entry.employer.trim(),
        dates: entry.dates.trim(),
        details: entry.details.map((line) => String(line).trim()).filter(Boolean),
        projects: (Array.isArray(projects) ? projects : []).map((project) => {
          const { ...projectMeta } = project;
          return {
            ...projectMeta,
            name: String(project.name || "").trim(),
            dates: String(project.dates || "").trim(),
            details: (Array.isArray(project.details) ? project.details : [])
              .map((line) => String(line).trim()).filter(Boolean),
          };
        }),
      };
    }).filter((entry) => entry.title || entry.employer || entry.dates || entry.details.length
      || entry.projects.length);
    saveButton.disabled = true;
    saveButton.textContent = "Saving…";
    try {
      const saved = await api("PUT", "/api/profile", payload);
      state.startup = saved.startup || state.startup;
      state.profileDraft = null;
      state.profileDraftDirty = false;
      showToast("Profile saved.", "success");
      if (onboarding) {
        const startup = await api("GET", "/api/startup");
        state.startup = startup;
        if (startup.profile_ready) {
          navigateOnboarding("answers");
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
  const profileActions = [saveButton];
  profileActions.push(button("Discard changes", "button button-secondary", () => {
    state.profileDraft = null;
    state.profileDraftDirty = false;
    renderProfileForm(container, options);
  }));
  formCard.appendChild(el("div", { class: "form-actions" }, profileActions));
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
  const unlinkedOnly = Boolean(options.unlinkedOnly);
  const answersEndpoint = unlinkedOnly ? "/api/answers?unlinked=true" : "/api/answers";
  const local = {
    answers: [],
    summary: null,
    filter: "all",
    search: "",
    editingQuestion: state.answerEditDraft ? state.answerEditDraft.question : null,
    editingValue: state.answerEditDraft ? state.answerEditDraft.value : "",
    loading: true,
    error: "",
  };
  const summaryMount = el("div", { class: "answer-summary row" });
  const messageMount = el("div");
  const searchInput = el("input", {
    type: "search",
    attrs: {
      placeholder: "Search questions or answers…",
      "aria-label": unlinkedOnly ? "Search legacy answers" : "Search answer bank",
    },
  });
  const searchWrap = el("div", { class: "search-field" }, [icon("search", 16), searchInput]);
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
        ? "button button-small active" : "button button-secondary button-small";
    });
  }
  const questionInput = el("input", { type: "text", attrs: { placeholder: "e.g., Will you require sponsorship?", "aria-label": "Question" } });
  const answerInput = el("textarea", { attrs: { placeholder: "Your answer", "aria-label": "Answer" } });
  if (state.answerNewDraft) {
    questionInput.value = state.answerNewDraft.question || "";
    answerInput.value = state.answerNewDraft.answer || "";
  }
  const rememberNewDraft = () => {
    if (questionInput.value || answerInput.value) {
      state.answerNewDraft = { question: questionInput.value, answer: answerInput.value };
    } else {
      state.answerNewDraft = null;
    }
  };
  questionInput.addEventListener("input", rememberNewDraft);
  answerInput.addEventListener("input", rememberNewDraft);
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
      state.answerNewDraft = null;
      showToast(result.answer && result.answer.status === "restricted"
        ? "Saved as restricted. Explicit approval of this exact answer is required before automatic reuse."
        : "Answer saved as needs review. Approve it explicitly before automatic reuse.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    } finally {
      addButton.disabled = false;
    }
  });
  const listMount = el("div", { class: "answer-list" });
  const filterMount = el("div", { class: "answer-toolbar" }, [
    searchWrap,
    el("div", { class: "filter-tabs", attrs: { role: "group", "aria-label": "Filter answers by status" } }, filterButtons),
    summaryMount,
  ]);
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
    const confirmed = await confirmAction({
      title: "Delete saved answer",
      message: "Delete this saved answer? This cannot be undone.",
      confirmLabel: "Delete answer",
      tone: "danger",
    });
    if (!confirmed) return;
    clear(messageMount);
    try {
      await api("DELETE", "/api/answers", { question });
      if (state.answerEditDraft && state.answerEditDraft.question === question) {
        state.answerEditDraft = null;
      }
      showToast("Answer deleted.", "success");
      await refresh();
    } catch (error) {
      messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
    }
  }

  function renderList() {
    clear(listMount);
    if (local.loading) {
      listMount.appendChild(el("p", {
        class: "muted",
        text: unlinkedOnly ? "Loading unlinked legacy answers…" : "Loading Answer Bank…",
      }));
      return;
    }
    if (local.error) {
      listMount.appendChild(inlineAlert(local.error, "error"));
      return;
    }
    const visible = visibleAnswers();
    if (!visible.length) {
      if (!local.answers.length && unlinkedOnly) {
        listMount.appendChild(emptyState(
          "message",
          "No unlinked legacy answers",
          "Custom legacy answers that do not match a canonical catalog question appear here. Canonical questions are managed in the Answer Bank above; nothing is migrated automatically.",
        ));
      } else {
        listMount.appendChild(emptyState(
          "message",
          local.answers.length
            ? (unlinkedOnly
              ? "No legacy answers match this search or filter"
              : "No answers match this search or filter")
            : "Your Answer Bank is empty",
          local.answers.length
            ? "Try a different search or status filter."
            : "Add a common application question and answer above. You can skip this step and add answers later.",
        ));
      }
      return;
    }
    for (const item of visible) {
      const status = item.status || "needs_review";
      const badge = el("span", { class: `pill ${STATUS_CLASSES[status] || "pill-neutral"}`, text: status.replace("_", " ") });
      const meta = el("div", { class: "meta-row" }, [badge]);
      if (item.created_at) meta.appendChild(el("span", { text: `Created ${formatDate(item.created_at)}` }));
      if (item.updated_at) meta.appendChild(el("span", { text: `Updated ${formatDate(item.updated_at)}` }));
      const actions = el("div", { class: "row answer-actions" });
      if (status === "needs_review" || status === "restricted") {
        actions.appendChild(button("Approve", "button button-small", () => approveAnswer(item.question), { icon: "check", iconSize: 14 }));
      }
      if (status === "approved") {
        actions.appendChild(button("Revoke approval", "button button-secondary button-small", () => revokeAnswer(item.question)));
      }
      actions.appendChild(button("Edit", "button button-secondary button-small", () => {
        local.editingQuestion = item.question;
        local.editingValue = item.answer;
        state.answerEditDraft = { question: item.question, value: item.answer };
        renderList();
      }, { icon: "edit", iconSize: 14 }));
      actions.appendChild(button("Delete", "button button-danger button-small", () => deleteAnswer(item.question), { icon: "trash", iconSize: 14 }));
      const card = el("article", { class: `answer-card answer-item answer-status-${status}` });
      const head = el("div", { class: "answer-item-head" });
      const titleBlock = el("div", { class: "answer-item-title" }, [
        el("div", { class: "answer-question", text: item.question }),
      ]);
      head.appendChild(titleBlock);
      head.appendChild(badge);
      card.appendChild(head);
      if (local.editingQuestion === item.question) {
        const editor = el("textarea", { value: local.editingValue, attrs: { "aria-label": "Edit answer" } });
        editor.addEventListener("input", () => {
          local.editingValue = editor.value;
          state.answerEditDraft = { question: item.question, value: editor.value };
        });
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
            state.answerEditDraft = null;
            showToast("Answer updated. It needs review again before reuse.", "success");
            await refresh();
          } catch (error) {
            messageMount.appendChild(inlineAlert(errorMessage(error), "error"));
          }
        });
        const cancelEdit = button("Cancel", "button button-secondary button-small", () => {
          local.editingQuestion = null;
          local.editingValue = "";
          state.answerEditDraft = null;
          renderList();
        });
        card.appendChild(el("div", { class: "row answer-edit-actions" }, [saveEdit, cancelEdit]));
      } else {
        card.appendChild(el("div", { class: "answer-value", text: item.answer }));
      }
      if (status === "restricted") {
        card.appendChild(el("p", { class: "answer-restricted-note" }, [
          icon("shield", 14),
          el("span", { text: `${item.reason || "Restricted sensitive question requires explicit approval."} - Explicit approval of this exact answer is required before automatic reuse; editing or revoking invalidates approval.` }),
        ]));
      } else if (item.approval_invalid_reason) {
        card.appendChild(el("p", { class: "small warning-text", text: item.approval_invalid_reason }));
      }
      const foot = el("div", { class: "answer-item-foot" }, [meta, actions]);
      card.appendChild(foot);
      listMount.appendChild(card);
    }
  }

  async function refresh() {
    try {
      const [data, startup] = await Promise.all([
        api("GET", answersEndpoint),
        api("GET", "/api/startup").catch(() => null),
      ]);
      if (startup) state.startup = startup;
      local.answers = data.answers || [];
      local.summary = data.summary || null;
      local.loading = false;
      local.error = "";
      renderSummary();
      renderList();
      refreshOnboardingNavigator();
    } catch (error) {
      local.loading = false;
      local.error = errorMessage(error);
      renderList();
    }
  }

  if (options.title) container.appendChild(pageHeader(options.title, options.intro || ""));
  container.appendChild(el("section", { class: "card answer-add-card" }, [
    el("div", { class: "card-heading card-heading-sm" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("plus", 16)),
      el("div", {}, [
        el("h2", { text: unlinkedOnly ? "Add a legacy answer" : "Add a saved answer" }),
        el("p", {
          class: "card-subtitle",
          text: unlinkedOnly
            ? "Add a custom question that does not match a canonical catalog question. If the question matches the catalog, the backend links it to the canonical Answer Bank instead of keeping it here. New or edited answers start as needs review; every answer, including sensitive answers, requires explicit approval of the exact content before automatic reuse."
            : "Answers may be reused only when sufficiently relevant and explicitly approved for the exact content. New, edited, or invalidated answers start as needs review; sensitive answers can be explicitly approved too, and editing or revoking invalidates approval.",
        }),
      ]),
    ]),
    messageMount,
    el("div", { class: "grid grid-2" }, [
      el("div", { class: "field" }, [el("label", { text: "Question" }), questionInput]),
      el("div", { class: "field" }, [el("label", { text: "Answer" }), answerInput]),
    ]),
    el("div", { class: "row" }, [addButton]),
  ]));
  container.appendChild(el("div", { class: "answer-toolbar-wrap" }, [filterMount]));
  container.appendChild(listMount);
  if (options.onContinue) {
    container.appendChild(el("div", { class: "row step-actions" }, [
      button(options.continueLabel || "Continue", "button", options.onContinue, { icon: "arrow-right" }),
    ]));
  }
  updateFilterButtons();
  refresh();
}

/* ---------------------------------------------------------------- canonical questionnaire (Phase 3A onboarding) */

function hasUnsavedQuestionnaireDrafts() {
  const drafts = state.questionnaireDrafts || {};
  return Object.keys(drafts).some((questionId) => {
    const entry = drafts[questionId];
    return Boolean(entry && entry.dirty);
  });
}

function cloneQuestionnaireValue(value) {
  if (Array.isArray(value)) return value.slice();
  if (value && typeof value === "object") return { ...value };
  return value;
}

function safeQuestionDomId(value) {
  return String(value || "question").replace(/[^A-Za-z0-9_-]/g, "-");
}

function questionnaireChoiceLabel(choice) {
  if (!choice || typeof choice !== "object") return "";
  const label = choice.label === undefined || choice.label === null ? choice.value : choice.label;
  return String(label === undefined || label === null ? "" : label);
}

function isLongQuestionnaireText(question) {
  const id = String((question && question.id) || "");
  return id.endsWith("_details")
    || id.endsWith("additional_information")
    || id.endsWith("relocation_locations");
}

function questionIsProfileSourced(question) {
  const q = question || {};
  return Boolean(
    q.profile_source
    || q.source_of_truth
    || q.from_source_of_truth
    || q.origin === "profile"
    || q.origin === "preferences"
  );
}

function questionRequiresConfirmation(question) {
  const q = question || {};
  if (q.approved === true && q.approval_valid === true) return false;
  return Boolean(
    q.explicit_confirmation_required === true
    || q.reuse_policy === "per_application_confirmation"
    || q.status === "requires_confirmation"
    || q.status === "restricted"
    || q.answer_status === "restricted"
    || q.requires_confirmation === true
  );
}

function questionIsConditionalInvalid(question) {
  const q = question || {};
  return Boolean(
    q.conditional_invalid
    || q.status === "conditional_unavailable"
    || q.state === "conditional_unavailable"
    || (q.available === false && q.answered === true)
  );
}

function questionSourceInfo(question) {
  const q = question || {};
  const source = String(q.profile_source || q.source_of_truth || q.authoritative_source || "");
  if (!source && q.origin !== "profile" && q.origin !== "preferences") return null;
  const isPreferences = source.startsWith("preferences.") || q.origin === "preferences";
  if (isPreferences) {
    return {
      kind: "preferences",
      label: "Job Preferences",
      detail: `Job Preferences (${source || "preferences"})`,
      source: source || "preferences",
      step: "preferences",
      actionLabel: "Edit in Job Preferences",
      badge: "From Job Preferences",
    };
  }
  const isIdentity = source.startsWith("identity.");
  return {
    kind: isIdentity ? "profile" : "profile-section",
    label: "Profile",
    detail: isIdentity
      ? `Profile (${source})`
      : `Profile section (${source || "profile"})`,
    source: source || "profile",
    step: "profile",
    actionLabel: "Edit in Profile",
    badge: isIdentity ? "From Profile" : "From Profile section",
  };
}

function questionStatusBadge(question) {
  const q = question || {};
  if (q.approved === true && (q.approval_valid === true || q.status === "answered_approved"
      || q.status === "approved")) {
    return { text: "Approved", className: "pill-approved" };
  }
  if (q.approval_status === "invalidated") {
    return { text: "Approval invalidated", className: "pill-invalid" };
  }
  const status = String(q.status || q.state || "not_answered");
  if (status === "answered_needs_review" || status === "needs_review") {
    return { text: "Needs review", className: "pill-review" };
  }
  if (status === "answered_approved" || status === "approved") {
    return { text: "Approved", className: "pill-approved" };
  }
  if (status === "answered_from_profile") {
    return { text: "From source of truth", className: "pill-primary" };
  }
  if (status === "requires_confirmation" || status === "restricted") {
    return { text: "Requires confirmation", className: "pill-restricted" };
  }
  if (status === "skipped") {
    return { text: "Skipped", className: "pill-optional" };
  }
  if (status === "conditional_unavailable") {
    return { text: "Conditional unavailable", className: "pill-restricted" };
  }
  return { text: "Not answered", className: "pill-neutral" };
}

function initialQuestionDraftValue(question) {
  const q = question || {};
  const raw = q.structured_value !== undefined ? q.structured_value : q.value;
  const type = String(q.answer_type || "");
  if (type === "boolean") {
    return typeof raw === "boolean" ? raw : null;
  }
  if (type === "multi_choice") {
    return Array.isArray(raw) ? raw.map((item) => String(item)) : [];
  }
  if (type === "single_choice") {
    return typeof raw === "string" ? raw : "";
  }
  if (type === "range") {
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      const min = raw.min === undefined || raw.min === null ? raw.minimum : raw.min;
      const max = raw.max === undefined || raw.max === null ? raw.maximum : raw.max;
      return {
        min: min === undefined || min === null ? "" : String(min),
        max: max === undefined || max === null ? "" : String(max),
      };
    }
    if (Array.isArray(raw) && raw.length === 2) {
      return { min: String(raw[0] ?? ""), max: String(raw[1] ?? "") };
    }
    return { min: "", max: "" };
  }
  if (raw === undefined || raw === null) return "";
  return String(raw);
}

function normalizeQuestionDraft(question, draftValue) {
  const q = question || {};
  const type = String(q.answer_type || "");
  const choices = Array.isArray(q.choices) ? q.choices : [];

  if (type === "boolean") {
    if (typeof draftValue !== "boolean") {
      return { valid: false, error: "Choose Yes or No." };
    }
    return { valid: true, value: draftValue, display: draftValue ? "Yes" : "No" };
  }

  if (type === "text" || type === "location") {
    const text = String(draftValue ?? "").trim();
    if (!text) {
      return { valid: false, error: type === "location" ? "Enter a location." : "Enter an answer." };
    }
    return { valid: true, value: text, display: text };
  }

  if (type === "date") {
    const text = String(draftValue ?? "").trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      return { valid: false, error: "Enter a date in YYYY-MM-DD format." };
    }
    return { valid: true, value: text, display: text };
  }

  if (type === "numeric") {
    const text = String(draftValue ?? "").trim();
    if (!text) return { valid: false, error: "Enter a number." };
    const number = Number(text);
    if (!Number.isFinite(number)) {
      return { valid: false, error: "Enter a finite number." };
    }
    return { valid: true, value: number, display: text };
  }

  if (type === "range") {
    const range = draftValue && typeof draftValue === "object" && !Array.isArray(draftValue)
      ? draftValue : {};
    const minText = String(range.min ?? "").trim();
    const maxText = String(range.max ?? "").trim();
    if (!minText || !maxText) {
      return { valid: false, error: "Enter both a minimum and a maximum value." };
    }
    const min = Number(minText);
    const max = Number(maxText);
    if (!Number.isFinite(min) || !Number.isFinite(max)) {
      return { valid: false, error: "Enter finite numbers for minimum and maximum." };
    }
    if (min > max) {
      return { valid: false, error: "Minimum must not exceed maximum." };
    }
    return {
      valid: true,
      value: { min, max },
      display: `${minText} to ${maxText}`,
    };
  }

  if (type === "single_choice") {
    const selected = typeof draftValue === "string" ? draftValue : "";
    if (!selected) return { valid: false, error: "Choose an option." };
    const choice = choices.find((item) => String(item.value) === selected);
    if (!choice) return { valid: false, error: "Choose one of the available options." };
    return { valid: true, value: choice.value, display: questionnaireChoiceLabel(choice) };
  }

  if (type === "multi_choice") {
    const selected = Array.isArray(draftValue) ? draftValue.map((item) => String(item)) : [];
    if (!selected.length) return { valid: false, error: "Select at least one option." };
    const selectedSet = new Set(selected);
    const ordered = choices.filter((item) => selectedSet.has(String(item.value)));
    if (ordered.length !== selectedSet.size) {
      return { valid: false, error: "One or more selected options are not available." };
    }
    return {
      valid: true,
      value: ordered.map((item) => item.value),
      display: ordered.map((item) => questionnaireChoiceLabel(item)).join(", "),
    };
  }

  return { valid: false, error: "This answer type is not supported by the questionnaire interface." };
}

function describeQuestionCondition(question, questionMap) {
  const q = question || {};
  const condition = q.conditional_on;
  if (!condition || typeof condition !== "object") {
    return "This question is available only when its prerequisite condition is satisfied.";
  }
  const parentId = String(condition.question_id || "");
  const parent = questionMap && questionMap[parentId] ? questionMap[parentId] : null;
  const parentLabel = parent && parent.question ? String(parent.question) : (parentId || "the prerequisite question");
  let operator = condition.operator;
  let expected = condition.value;
  if (!operator) {
    operator = ["equals", "not_equals", "in", "answered"].find((key) =>
      Object.prototype.hasOwnProperty.call(condition, key)
    );
    if (operator) expected = condition[operator];
  }
  const labelFor = (value) => {
    if (typeof value === "boolean") return value ? "Yes" : "No";
    if (parent && Array.isArray(parent.choices)) {
      const match = parent.choices.find((choice) => String(choice.value) === String(value));
      if (match) return questionnaireChoiceLabel(match);
    }
    return String(value);
  };
  if (operator === "equals") return `Available when “${parentLabel}” is “${labelFor(expected)}”.`;
  if (operator === "not_equals") return `Available when “${parentLabel}” is not “${labelFor(expected)}”.`;
  if (operator === "in") {
    const values = Array.isArray(expected) ? expected.map(labelFor) : [labelFor(expected)];
    return `Available when “${parentLabel}” is one of: ${values.join(", ")}.`;
  }
  if (operator === "answered") {
    return expected === false
      ? `Available when “${parentLabel}” has not been answered.`
      : `Available once “${parentLabel}” has been answered.`;
  }
  return `Available only when the prerequisite “${parentLabel}” is satisfied.`;
}

function staleReasonLabel(reason) {
  const key = String(reason || "");
  const labels = {
    catalog_version_changed: "saved with a different catalog version",
    answer_value_not_valid_for_current_catalog: "saved value is not valid for the current catalog",
    catalog_policy_requires_confirmation: "current catalog policy requires explicit confirmation",
    conditional_prerequisite_not_satisfied: "conditional prerequisite is not currently satisfied",
    conditional_approval_dependency_changed: "conditional approval dependency changed",
    conditional_approval_invalidated: "conditional approval was invalidated",
    question_id_not_in_catalog: "question is no longer in the catalog",
  };
  return labels[key] || key.replace(/_/g, " ") || "review required";
}

function renderCanonicalQuestionnaire(container, options = {}) {
  const settings = options || {};
  const onboardingOnly = settings.onboardingOnly !== false;
  const onboardingQueryValue = onboardingOnly ? "true" : "false";
  clear(container);
  const mount = el("div", { class: "questionnaire" });
  container.appendChild(mount);

  if (!state.questionnaireDrafts || typeof state.questionnaireDrafts !== "object") {
    state.questionnaireDrafts = {};
  }
  if (!state.questionnaireErrors || typeof state.questionnaireErrors !== "object") {
    state.questionnaireErrors = {};
  }
  if (!state.questionnaireExpanded || typeof state.questionnaireExpanded !== "object") {
    state.questionnaireExpanded = {};
  }

  let snapshot = null;
  let progressData = null;
  let staleData = null;
  let loading = true;
  let fatalError = "";
  let refreshError = "";
  let fetching = false;
  let questionMap = {};
  let endpointStaleMap = new Map();
  let interactionSerial = 0;
  let searchQuery = "";
  let activeFilter = "all";
  let categoriesMount = null;
  let categoryNavMount = null;
  let filterResultCount = null;
  let filterSearchInput = null;
  let filterClearButton = null;
  let filterButtons = [];
  let totalQuestionCount = 0;
  const localBusy = {};

  function staleEntries() {
    const fromEndpoint = staleData && Array.isArray(staleData.answers) ? staleData.answers : [];
    const fromSnapshot = snapshot && Array.isArray(snapshot.stale_answers) ? snapshot.stale_answers : [];
    const list = fromEndpoint.length ? fromEndpoint : fromSnapshot;
    const count = Math.max(
      fromEndpoint.length,
      fromSnapshot.length,
      Number(progressData && Array.isArray(progressData.stale_answers)
        ? progressData.stale_answers.length : 0) || 0
    );
    return { list, count };
  }

  async function fetchAll() {
    const [snap, progress, stale] = await Promise.all([
      api("GET", `/api/questionnaire?onboarding_only=${onboardingQueryValue}&apply_conditions=false`),
      api("GET", `/api/questionnaire/progress?onboarding_only=${onboardingQueryValue}`),
      api("GET", "/api/questionnaire/stale"),
    ]);
    if (!snap || !Array.isArray(snap.categories)) {
      throw new Error("The questionnaire response was malformed.");
    }
    snapshot = snap;
    progressData = progress || {};
    staleData = stale || { answers: [] };
  }

  async function refreshAfterMutation() {
    try {
      await fetchAll();
      fatalError = "";
      refreshError = "";
    } catch (error) {
      refreshError = errorMessage(error);
    }
    renderAll();
    await refreshStartupSnapshot();
  }

  async function loadQuestionnaire(loadOptions = {}) {
    if (fetching) return;
    fetching = true;
    if (loadOptions.initial || !snapshot) {
      loading = true;
      renderAll();
    }
    try {
      await fetchAll();
      fatalError = "";
      refreshError = "";
      loading = false;
    } catch (error) {
      loading = false;
      if (snapshot) refreshError = errorMessage(error);
      else fatalError = errorMessage(error);
    } finally {
      fetching = false;
      renderAll();
    }
  }

  function setCardBusy(card, busy) {
    if (!card) return;
    card.setAttribute("aria-busy", busy ? "true" : "false");
    if (!busy) return;
    card.querySelectorAll("input, textarea, select, button").forEach((node) => {
      node.disabled = true;
    });
  }

  function buildControl(q, draftValue, onChange, controlOptions = {}) {
    const disabled = Boolean(controlOptions.disabled);
    const errorId = controlOptions.errorId || "";
    const type = String(q.answer_type || "");
    const choices = Array.isArray(q.choices) ? q.choices : [];
    const domBase = `questionnaire-${safeQuestionDomId(q.id)}`;
    const describedBy = errorId || null;

    if (type === "boolean") {
      const group = el("fieldset", {
        class: "questionnaire-control-group questionnaire-boolean-group",
        attrs: {
          disabled: disabled ? true : null,
          "aria-describedby": describedBy,
        },
      });
      group.appendChild(el("legend", { class: "sr-only", text: String(q.question || q.id || "") }));
      [["Yes", true], ["No", false]].forEach(([label, boolValue], index) => {
        const id = `${domBase}-bool-${index}`;
        const input = el("input", {
          type: "radio",
          id,
          name: `${domBase}-boolean`,
          value: boolValue ? "true" : "false",
          checked: draftValue === boolValue,
          disabled,
        });
        input.addEventListener("change", () => {
          if (input.checked) onChange(boolValue);
        });
        group.appendChild(el("label", { class: "radio-item questionnaire-radio-item", attrs: { for: id } }, [
          input,
          el("span", { text: label }),
        ]));
      });
      return group;
    }

    if (type === "single_choice") {
      const id = `${domBase}-select`;
      const select = el("select", { id, disabled, attrs: { "aria-describedby": describedBy } });
      const current = typeof draftValue === "string" ? draftValue : "";
      select.appendChild(el("option", {
        value: "",
        text: "Select an option",
        disabled: true,
        selected: current === "",
      }));
      choices.forEach((choice) => {
        const value = String(choice.value);
        const option = el("option", {
          value,
          text: questionnaireChoiceLabel(choice),
          selected: current === value,
        });
        if (choice.is_decline) option.dataset.decline = "true";
        select.appendChild(option);
      });
      select.addEventListener("change", () => onChange(select.value));
      return el("div", { class: "questionnaire-control" }, [
        el("label", { class: "sr-only", attrs: { for: id }, text: String(q.question || q.id || "") }),
        select,
      ]);
    }

    if (type === "multi_choice") {
      const selected = new Set(Array.isArray(draftValue) ? draftValue.map((item) => String(item)) : []);
      const group = el("fieldset", {
        class: "questionnaire-control-group questionnaire-multi-group",
        attrs: {
          disabled: disabled ? true : null,
          "aria-describedby": describedBy,
        },
      });
      group.appendChild(el("legend", { class: "sr-only", text: String(q.question || q.id || "") }));
      const grid = el("div", { class: "checkbox-grid questionnaire-checkbox-grid" });
      choices.forEach((choice, index) => {
        const id = `${domBase}-choice-${index}`;
        const value = String(choice.value);
        const input = el("input", {
          type: "checkbox",
          id,
          name: `${domBase}-multi`,
          value,
          checked: selected.has(value),
          disabled,
        });
        input.addEventListener("change", () => {
          if (input.checked) selected.add(value);
          else selected.delete(value);
          const ordered = choices
            .filter((item) => selected.has(String(item.value)))
            .map((item) => item.value);
          onChange(ordered);
        });
        const labelClass = "checkbox-item questionnaire-checkbox-item"
          + (choice.is_decline ? " questionnaire-decline-option" : "");
        const label = el("label", { class: labelClass, attrs: { for: id } }, [
          input,
          el("span", { text: questionnaireChoiceLabel(choice) }),
        ]);
        if (choice.is_decline) label.dataset.decline = "true";
        grid.appendChild(label);
      });
      group.appendChild(grid);
      return group;
    }

    if (type === "range") {
      const current = draftValue && typeof draftValue === "object" && !Array.isArray(draftValue)
        ? draftValue : { min: "", max: "" };
      const minId = `${domBase}-min`;
      const maxId = `${domBase}-max`;
      const group = el("fieldset", {
        class: "questionnaire-control-group questionnaire-range-group",
        attrs: {
          disabled: disabled ? true : null,
          "aria-describedby": describedBy,
        },
      });
      group.appendChild(el("legend", { class: "sr-only", text: String(q.question || q.id || "") }));
      const fields = el("div", { class: "questionnaire-range-fields" });
      const minInput = el("input", {
        type: "number",
        id: minId,
        value: String(current.min ?? ""),
        step: "any",
        inputmode: "decimal",
        disabled,
      });
      const maxInput = el("input", {
        type: "number",
        id: maxId,
        value: String(current.max ?? ""),
        step: "any",
        inputmode: "decimal",
        disabled,
      });
      minInput.addEventListener("input", () => onChange({ min: minInput.value, max: maxInput.value }));
      maxInput.addEventListener("input", () => onChange({ min: minInput.value, max: maxInput.value }));
      fields.appendChild(el("div", { class: "field questionnaire-range-field" }, [
        el("label", { attrs: { for: minId }, text: "Minimum" }),
        minInput,
      ]));
      fields.appendChild(el("div", { class: "field questionnaire-range-field" }, [
        el("label", { attrs: { for: maxId }, text: "Maximum" }),
        maxInput,
      ]));
      group.appendChild(fields);
      return group;
    }

    if (type === "text" || type === "location") {
      const id = `${domBase}-text`;
      const value = typeof draftValue === "string" ? draftValue : String(draftValue ?? "");
      const control = isLongQuestionnaireText(q)
        ? el("textarea", {
            id,
            value,
            rows: 3,
            disabled,
            attrs: { "aria-describedby": describedBy },
          })
        : el("input", {
            type: "text",
            id,
            value,
            disabled,
            attrs: { "aria-describedby": describedBy },
          });
      control.addEventListener("input", () => onChange(control.value));
      return el("div", { class: "questionnaire-control" }, [
        el("label", { class: "sr-only", attrs: { for: id }, text: String(q.question || q.id || "") }),
        control,
      ]);
    }

    if (type === "numeric") {
      const id = `${domBase}-numeric`;
      const input = el("input", {
        type: "number",
        id,
        value: typeof draftValue === "string" ? draftValue : String(draftValue ?? ""),
        step: "any",
        inputmode: "decimal",
        disabled,
        attrs: { "aria-describedby": describedBy },
      });
      input.addEventListener("input", () => onChange(input.value));
      return el("div", { class: "questionnaire-control" }, [
        el("label", { class: "sr-only", attrs: { for: id }, text: String(q.question || q.id || "") }),
        input,
      ]);
    }

    if (type === "date") {
      const id = `${domBase}-date`;
      const input = el("input", {
        type: "date",
        id,
        value: typeof draftValue === "string" ? draftValue : String(draftValue ?? ""),
        disabled,
        attrs: { "aria-describedby": describedBy },
      });
      input.addEventListener("input", () => onChange(input.value));
      input.addEventListener("change", () => onChange(input.value));
      return el("div", { class: "questionnaire-control" }, [
        el("label", { class: "sr-only", attrs: { for: id }, text: String(q.question || q.id || "") }),
        input,
      ]);
    }

    return el("p", { class: "small muted", text: "This answer type is not supported by the questionnaire interface." });
  }

  function buildQuestionCard(q) {
    const qid = String(q.id || "");
    const domBase = `questionnaire-${safeQuestionDomId(qid)}`;
    const labelId = `${domBase}-label`;
    const errorId = `${domBase}-error`;
    const profileSourced = questionIsProfileSourced(q);
    const conditionalInvalid = !profileSourced && questionIsConditionalInvalid(q);
    const unavailableUnanswered = !profileSourced && !conditionalInvalid && q.available === false;
    const restricted = questionRequiresConfirmation(q);
    const skipped = !profileSourced && !conditionalInvalid && (q.skipped === true || q.status === "skipped");
    const answeredBank = !profileSourced && q.answered === true;
    const currentStatus = String(q.status || q.state || "not_answered");
    const busy = Boolean(localBusy[qid]);

    let draftValue = cloneQuestionnaireValue(initialQuestionDraftValue(q));
    let editEpoch = 0;
    const existingDraft = !profileSourced ? state.questionnaireDrafts[qid] : null;
    if (existingDraft && existingDraft.dirty) {
      draftValue = cloneQuestionnaireValue(existingDraft.value);
    }

    const cardClasses = ["questionnaire-question"];
    if (restricted) cardClasses.push("question-restricted");
    if (unavailableUnanswered) cardClasses.push("question-disabled");
    if (conditionalInvalid) cardClasses.push("question-conditional-invalid");
    if (profileSourced) cardClasses.push("question-source-card");
    if (skipped) cardClasses.push("question-skipped");
    const card = el("article", {
      class: cardClasses.join(" "),
      dataset: {
        questionId: qid,
        answerType: String(q.answer_type || ""),
        status: currentStatus,
        categoryId: String(q.category_id || ""),
        sensitivity: String(q.sensitivity || ""),
        reusePolicy: String(q.reuse_policy || ""),
        onboardingSuitable: q.onboarding_suitable === true ? "true" : "false",
      },
      attrs: { "aria-labelledby": labelId },
    });

    const head = el("div", { class: "questionnaire-question-head" });
    const titleWrap = el("div", { class: "questionnaire-question-title" });
    titleWrap.appendChild(el("h3", {
      class: "questionnaire-question-text",
      attrs: { id: labelId },
      text: String(q.question || qid),
    }));
    if (q.description) {
      titleWrap.appendChild(el("p", {
        class: "questionnaire-question-description small muted",
        text: String(q.description),
      }));
    }
    head.appendChild(titleWrap);

    const badge = (text, className) => el("span", { class: `pill ${className || "pill-neutral"}`, text });
    const badges = el("div", { class: "questionnaire-question-badges" });
    badges.appendChild(badge(q.required ? "Required" : "Optional", q.required ? "pill-primary" : "pill-neutral"));
    if (!onboardingOnly) {
      badges.appendChild(badge(
        q.onboarding_suitable === true ? "Onboarding" : "Application-only",
        q.onboarding_suitable === true ? "pill-onboarding" : "pill-application-only"
      ));
    }
    if (!profileSourced) badges.appendChild(badge("Global Answer Bank", "pill-neutral"));
    badges.appendChild(badge(
      restricted ? "Restricted — confirmation required" : "Reusable after approval",
      restricted ? "pill-restricted" : "pill-neutral"
    ));
    const statusBadge = questionStatusBadge(q);
    badges.appendChild(badge(statusBadge.text, statusBadge.className));
    const sourceInfo = questionSourceInfo(q);
    if (sourceInfo) badges.appendChild(badge(sourceInfo.badge, "pill-primary"));
    head.appendChild(badges);
    card.appendChild(head);

    if (!onboardingOnly && q.onboarding_suitable !== true) {
      card.appendChild(el("p", {
        class: "questionnaire-scope-note small muted",
        text: "Application-only question: not part of onboarding. Saving an answer stores it explicitly in the global Answer Bank under this question's reuse or confirmation policy. Per-application answers remain in the job workspace and are never promoted automatically.",
      }));
    }

    if (profileSourced) {
      const info = sourceInfo || {
        label: "the authoritative source",
        detail: String(q.profile_source || q.source_of_truth || "authoritative source"),
        step: "profile",
        actionLabel: "Edit in Profile",
      };
      card.appendChild(el("p", {
        class: "questionnaire-source-note small muted",
        text: `Authoritative source: ${info.detail}`,
      }));
      const mappedUnsupported = q.source_mapping_supported === false;
      const mappingError = String(q.source_mapping_error || (mappedUnsupported ? (q.reason || "") : "") || "");
      const valueText = q.answered ? String(q.display_value ?? q.answer ?? "").trim() : "";
      if (q.answered) {
        card.appendChild(el("div", {
          class: "questionnaire-readonly-value",
          text: valueText || "(empty value)",
        }));
      } else if (!mappedUnsupported) {
        card.appendChild(el("p", {
          class: "small muted questionnaire-source-empty",
          text: `No value is currently set in ${info.label}.`,
        }));
      } else {
        card.appendChild(el("p", {
          class: "small muted questionnaire-source-empty",
          text: "No value is available from the authoritative source.",
        }));
      }
      if (mappedUnsupported || mappingError) {
        card.appendChild(inlineAlert(
          mappingError || "This profile section is structured data and cannot populate this question without inference.",
          "warning"
        ));
      }
      const profileStatusText = q.approved
        ? `Explicitly approved for reuse${q.approval_fingerprint ? " (fingerprint " + String(q.approval_fingerprint).slice(0, 12) + ")" : ""}. Editing this profile value or its source invalidates approval.`
        : (q.approval_status === "invalidated"
           ? `Previous approval is invalidated: ${q.approval_invalid_reason || "profile value/source changed"}. Re-approve this exact fact before reuse.`
           : (q.answered ? "Profile presence alone does not authorize automatic reuse. Explicitly approve this exact fact and source before reuse." : ""));
      if (profileStatusText) {
        card.appendChild(el("p", {
          class: `small ${q.approved ? "muted" : "warning-text"}`,
          text: profileStatusText,
        }));
      }
      if (state.questionnaireErrors[qid]) {
        card.appendChild(inlineAlert(String(state.questionnaireErrors[qid]), "error"));
      }
      const actions = el("div", { class: "questionnaire-actions" });
      const editHandler = info.kind === "preferences"
        ? settings.onEditPreferences : settings.onEditProfile;
      if (typeof editHandler === "function") {
        const editorLink = el("a", {
          class: "button button-secondary button-small",
          attrs: { href: "#" },
        });
        editorLink.appendChild(icon("edit", 15));
        editorLink.appendChild(el("span", { text: info.actionLabel }));
        editorLink.addEventListener("click", (event) => {
          event.preventDefault();
          editHandler();
        });
        actions.appendChild(editorLink);
      } else {
        actions.appendChild(linkButton(info.actionLabel, onboardingHash(info.step || "profile"), {
          className: "button button-secondary button-small",
          icon: "edit",
        }));
      }
      if (q.answered && !mappedUnsupported) {
        const profileBusy = Boolean(localBusy[qid]);
        if (q.approved === true) {
          actions.appendChild(button("Revoke approval", "button button-secondary button-small",
            async () => {
              if (localBusy[qid]) return;
              localBusy[qid] = "revoking-profile";
              setCardBusy(card, true);
              try {
                await api("POST", "/api/questionnaire/answers/revoke", { question_id: qid });
                delete localBusy[qid];
                delete state.questionnaireErrors[qid];
                showToast("Profile fact approval revoked.", "success");
                await refreshAfterMutation();
              } catch (error) {
                delete localBusy[qid];
                state.questionnaireErrors[qid] = errorMessage(error);
                renderAll();
              }
            }, { disabled: profileBusy }));
        } else {
          actions.appendChild(button("Approve", "button button-secondary button-small",
            async () => {
              if (localBusy[qid]) return;
              localBusy[qid] = "approving-profile";
              setCardBusy(card, true);
              try {
                await api("POST", "/api/questionnaire/answers/approve", { question_id: qid });
                delete localBusy[qid];
                delete state.questionnaireErrors[qid];
                showToast("Profile-backed fact approved for reuse.", "success");
                await refreshAfterMutation();
              } catch (error) {
                delete localBusy[qid];
                state.questionnaireErrors[qid] = errorMessage(error);
                renderAll();
              }
            }, { disabled: profileBusy }));
        }
      }
      card.appendChild(actions);
      return card;
    }

    const combinedReasons = [];
    if (Array.isArray(q.stale_reasons)) combinedReasons.push(...q.stale_reasons);
    const endpointEntry = endpointStaleMap.get(qid)
      || endpointStaleMap.get(`text:${String(q.question || "")}`);
    if (endpointEntry && Array.isArray(endpointEntry.reasons)) {
      combinedReasons.push(...endpointEntry.reasons);
    }
    const uniqueReasons = Array.from(new Set(
      combinedReasons.filter(Boolean).map((item) => String(item))
    ));
    const nonConditionalReasons = uniqueReasons.filter((reason) => !reason.startsWith("conditional_"));

    if (conditionalInvalid) {
      let warningText = String(
        q.reason
        || "Conditional prerequisite is not currently satisfied; the saved answer is preserved for review and requires renewed approval or confirmation once the prerequisite is valid again."
      );
      if (nonConditionalReasons.length) {
        warningText += " Additional issues: " + nonConditionalReasons.map(staleReasonLabel).join("; ") + ".";
      }
      warningText += " Renewed approval or fresh confirmation may be required after the prerequisite becomes valid again.";
      warningText += " This preserved answer cannot be approved or reused while unavailable.";
      card.appendChild(inlineAlert(warningText, "warning"));
      card.appendChild(el("p", {
        class: "questionnaire-conditional-note small muted",
        text: describeQuestionCondition(q, questionMap),
      }));
    } else if (uniqueReasons.length) {
      card.appendChild(inlineAlert(
        `This saved answer is out of alignment with the current catalog: ${uniqueReasons.map(staleReasonLabel).join("; ")}. Review or update it before relying on it.`,
        "warning"
      ));
    }
    if (unavailableUnanswered) {
      card.appendChild(el("p", {
        class: "questionnaire-conditional-note small muted",
        text: describeQuestionCondition(q, questionMap),
      }));
    }
    if (restricted) {
      card.appendChild(el("p", { class: "answer-restricted-note questionnaire-restricted-note" }, [
        icon("shield", 14),
        el("span", {
          text: answeredBank
            ? "Restricted answer: not yet approved for reuse. Fresh confirmation is required when saving an edited sensitive answer; explicit approval of this exact answer is required before automatic reuse."
            : "Restricted question: saving an answer requires a fresh confirmation. The saved answer is not approved for automatic reuse until you explicitly approve that exact answer.",
        }),
      ]));
    }

    const errorMount = el("div", {
      class: "questionnaire-question-error",
      attrs: { id: errorId, role: "alert" },
    });
    card.appendChild(errorMount);
    const renderCardError = () => {
      clear(errorMount);
      const message = state.questionnaireErrors[qid];
      if (message) errorMount.appendChild(inlineAlert(String(message), "error"));
    };
    renderCardError();

    const setDraftValue = (nextValue) => {
      draftValue = cloneQuestionnaireValue(nextValue);
      editEpoch += 1;
      interactionSerial += 1;
      state.questionnaireDrafts[qid] = {
        value: cloneQuestionnaireValue(draftValue),
        dirty: true,
      };
      if (Object.prototype.hasOwnProperty.call(state.questionnaireErrors, qid)) {
        delete state.questionnaireErrors[qid];
        renderCardError();
      }
    };

    let saveButton = null;

    async function handleSave() {
      if (localBusy[qid]) return;
      const usesUpdate = answeredBank;
      const normalized = normalizeQuestionDraft(q, draftValue);
      if (!normalized.valid) {
        state.questionnaireErrors[qid] = normalized.error;
        renderCardError();
        return;
      }
      let finalNormalized = normalized;
      if (restricted) {
        localBusy[qid] = "confirming";
        const requestEpoch = editEpoch;
        const serialAtOpen = interactionSerial;
        const rawSnapshot = JSON.stringify(draftValue);
        const valueFingerprint = JSON.stringify(normalized.value);
        const accepted = await confirmAction({
          title: "Confirm restricted answer",
          message: `Question:\n${q.question}\n\nAnswer:\n${normalized.display}\n\nThis answer is sensitive/restricted. Fresh confirmation is required to save this answer; explicit approval of this exact content is required before automatic reuse.`,
          confirmLabel: usesUpdate ? "Update restricted answer" : "Save restricted answer",
          cancelLabel: "Cancel",
          tone: "danger",
        });
        if (!accepted) {
          delete localBusy[qid];
          if (saveButton && typeof saveButton.focus === "function") saveButton.focus();
          return;
        }
        const afterConfirm = normalizeQuestionDraft(q, draftValue);
        const currentRaw = JSON.stringify(draftValue);
        if (
          editEpoch !== requestEpoch
          || interactionSerial !== serialAtOpen
          || currentRaw !== rawSnapshot
          || !afterConfirm.valid
          || JSON.stringify(afterConfirm.value) !== valueFingerprint
        ) {
          delete localBusy[qid];
          state.questionnaireErrors[qid] = "The answer changed while confirmation was open. Review the answer and save again.";
          renderAll();
          return;
        }
        finalNormalized = afterConfirm;
      }

      localBusy[qid] = usesUpdate ? "updating" : "saving";
      setCardBusy(card, true);
      const payload = { question_id: qid, value: finalNormalized.value };
      if (restricted) payload.confirm = true;
      try {
        const result = usesUpdate
          ? await api("PUT", "/api/questionnaire/answers", payload)
          : await api("POST", "/api/questionnaire/answers", payload);
        delete state.questionnaireDrafts[qid];
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        if (restricted) {
          showToast("Restricted answer saved. It requires explicit approval before automatic reuse.", "success");
        } else if (result && result.unchanged) {
          showToast("No changes to the saved answer.", "success");
        } else if (usesUpdate) {
          showToast("Answer updated. It needs review again before reuse.", "success");
        } else {
          showToast("Answer saved as needs review. Approve it before automatic reuse.", "success");
        }
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    async function handleClear() {
      if (localBusy[qid]) return;
      localBusy[qid] = "clear-confirming";
      const epochAtOpen = editEpoch;
      const accepted = await confirmAction({
        title: "Clear saved answer",
        message: `Question:\n${q.question}\n\nThis will remove the saved Answer Bank answer. This cannot be undone.`,
        confirmLabel: "Clear answer",
        cancelLabel: "Cancel",
        tone: "danger",
      });
      if (!accepted) {
        delete localBusy[qid];
        // A background refresh may have rendered the card while the confirmation was open.
        renderAll();
        return;
      }
      if (editEpoch !== epochAtOpen) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = "The answer changed while the clear confirmation was open. Review the answer and try again.";
        renderAll();
        return;
      }
      localBusy[qid] = "clearing";
      setCardBusy(card, true);
      try {
        await api("DELETE", "/api/questionnaire/answers", { question_id: qid });
        delete state.questionnaireDrafts[qid];
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        showToast("Saved answer cleared.", "success");
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    async function handleSkip() {
      if (localBusy[qid]) return;
      localBusy[qid] = "skipping";
      setCardBusy(card, true);
      try {
        await api("POST", "/api/questionnaire/skip", { question_id: qid });
        delete state.questionnaireDrafts[qid];
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        showToast("Question skipped. It is not counted as answered or completed.", "success");
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    async function handleUnskip() {
      if (localBusy[qid]) return;
      localBusy[qid] = "unskipping";
      setCardBusy(card, true);
      try {
        await api("POST", "/api/questionnaire/unskip", { question_id: qid });
        delete state.questionnaireDrafts[qid];
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        showToast("Question returned to unanswered.", "success");
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    async function handleApprove() {
      if (localBusy[qid]) return;
      localBusy[qid] = "approving";
      setCardBusy(card, true);
      try {
        await api("POST", "/api/questionnaire/answers/approve", { question_id: qid });
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        showToast("Answer approved for reuse.", "success");
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    async function handleRevoke() {
      if (localBusy[qid]) return;
      localBusy[qid] = "revoking";
      setCardBusy(card, true);
      try {
        await api("POST", "/api/questionnaire/answers/revoke", { question_id: qid });
        delete state.questionnaireErrors[qid];
        delete localBusy[qid];
        showToast("Approval revoked. The answer needs review again.", "success");
        await refreshAfterMutation();
      } catch (error) {
        delete localBusy[qid];
        state.questionnaireErrors[qid] = errorMessage(error);
        renderAll();
      }
    }

    if (skipped) {
      card.appendChild(el("p", {
        class: "questionnaire-skipped-note small muted",
        text: "This question is marked skipped. Skipped questions are not counted as answered or completed.",
      }));
      if (q.available === false) {
        card.appendChild(el("p", {
          class: "questionnaire-conditional-note small muted",
          text: describeQuestionCondition(q, questionMap),
        }));
      }
      const actions = el("div", { class: "questionnaire-actions" });
      actions.appendChild(button("Unskip", "button button-secondary button-small", handleUnskip, {
        disabled: busy,
      }));
      card.appendChild(actions);
      return card;
    }

    if (conditionalInvalid) {
      const preserved = String(q.display_value ?? q.answer ?? "").trim() || "(empty saved answer)";
      card.appendChild(el("div", {
        class: "questionnaire-readonly-value questionnaire-preserved-answer",
        text: preserved,
      }));
      const actions = el("div", { class: "questionnaire-actions" });
      if (answeredBank) {
        actions.appendChild(button("Clear", "button button-danger button-small", handleClear, {
          icon: "trash",
          iconSize: 14,
          disabled: busy,
        }));
      }
      card.appendChild(actions);
      return card;
    }

    if (unavailableUnanswered) {
      card.appendChild(buildControl(q, draftValue, setDraftValue, { disabled: true, errorId }));
      return card;
    }

    if (answeredBank) {
      const savedText = String(q.display_value ?? q.answer ?? "").trim();
      if (savedText) {
        card.appendChild(el("p", {
          class: "questionnaire-saved-answer small muted",
          text: `Saved answer: ${savedText}`,
        }));
      }
    }
    card.appendChild(buildControl(q, draftValue, setDraftValue, { disabled: busy, errorId }));

    const actions = el("div", { class: "questionnaire-actions" });
    saveButton = button(answeredBank ? "Update" : "Save", "button button-small", handleSave, {
      icon: "check",
      iconSize: 14,
      disabled: busy,
    });
    actions.appendChild(saveButton);
    const canApprove = answeredBank
      && !conditionalInvalid
      && !q.approved
      && (currentStatus === "answered_needs_review" || currentStatus === "requires_confirmation");
    const canRevoke = answeredBank
      && !conditionalInvalid
      && q.approved === true
      && currentStatus === "answered_approved";
    if (canApprove) {
      actions.appendChild(button("Approve", "button button-secondary button-small", handleApprove, {
        icon: "check",
        iconSize: 14,
        disabled: busy,
      }));
    }
    if (canRevoke) {
      actions.appendChild(button("Revoke approval", "button button-secondary button-small", handleRevoke, {
        disabled: busy,
      }));
    }
    if (answeredBank) {
      actions.appendChild(button("Clear", "button button-danger button-small", handleClear, {
        icon: "trash",
        iconSize: 14,
        disabled: busy,
      }));
    } else if (!q.required) {
      actions.appendChild(button("Skip", "button button-secondary button-small", handleSkip, {
        disabled: busy,
      }));
    }
    card.appendChild(actions);
    return card;
  }

  function buildCategory(category, visibleQuestions = null, filtering = false) {
    const cid = String(category.id || "");
    const bodyId = `questionnaire-category-${safeQuestionDomId(cid)}-body`;
    let isOpen = state.questionnaireExpanded[cid] !== false;
    const allCategoryQuestions = Array.isArray(category.questions) ? category.questions : [];
    const categoryQuestions = Array.isArray(visibleQuestions)
      ? visibleQuestions : allCategoryQuestions;
    const section = el("section", {
      class: "card questionnaire-category",
      dataset: { categoryId: cid },
    });

    const head = el("div", { class: "questionnaire-category-head" });
    const titleWrap = el("div", { class: "questionnaire-category-title-wrap" });
    const h2 = el("h2", { class: "questionnaire-category-heading" });
    const caret = el("span", {
      class: "questionnaire-category-caret",
      attrs: { "aria-hidden": "true" },
      text: isOpen ? "▾" : "▸",
    });
    const toggle = el("button", {
      class: "questionnaire-category-toggle",
      attrs: {
        type: "button",
        "aria-expanded": String(isOpen),
        "aria-controls": bodyId,
      },
    }, [
      caret,
      el("span", { class: "questionnaire-category-name", text: String(category.name || cid) }),
    ]);
    h2.appendChild(toggle);
    titleWrap.appendChild(h2);
    if (category.description) {
      titleWrap.appendChild(el("p", {
        class: "questionnaire-category-description small muted",
        text: String(category.description),
      }));
    }
    head.appendChild(titleWrap);

    const progressCategories = (progressData && Array.isArray(progressData.categories))
      ? progressData.categories : [];
    const cp = progressCategories.find((item) => item && item.id === cid) || null;
    let total = 0;
    let answered = 0;
    let ready = 0;
    let needsReview = 0;
    let requiresConfirmation = 0;
    let skippedCount = 0;
    if (!filtering && cp) {
      total = typeof cp.total === "number" ? cp.total : categoryQuestions.length;
      answered = typeof cp.answered === "number"
        ? cp.answered
        : categoryQuestions.filter((item) => item.answered).length;
      const counts = cp.counts || {};
      ready = Number(counts.answered_approved || 0) + Number(counts.answered_from_profile || 0);
      needsReview = Number(counts.answered_needs_review || 0);
      requiresConfirmation = Number(counts.requires_confirmation || 0);
      skippedCount = Number(counts.skipped || 0);
    } else {
      const countStatus = (status) => categoryQuestions.filter((item) =>
        String(item.status || item.state || "") === status
      ).length;
      total = categoryQuestions.length;
      answered = categoryQuestions.filter((item) => item.answered === true).length;
      ready = countStatus("answered_approved") + countStatus("answered_from_profile");
      needsReview = countStatus("answered_needs_review");
      requiresConfirmation = countStatus("requires_confirmation");
      skippedCount = countStatus("skipped");
    }

    const progressWrap = el("div", { class: "questionnaire-category-progress" });
    progressWrap.appendChild(el("span", {
      class: "pill pill-neutral",
      text: `${answered} of ${total} answered`,
    }));
    progressWrap.appendChild(el("span", {
      class: `pill ${ready > 0 ? "pill-approved" : "pill-neutral"}`,
      text: `${ready} ready`,
    }));
    if (needsReview > 0) {
      progressWrap.appendChild(el("span", {
        class: "pill pill-review",
        text: `${needsReview} need review`,
      }));
    }
    if (requiresConfirmation > 0) {
      progressWrap.appendChild(el("span", {
        class: "pill pill-restricted",
        text: `${requiresConfirmation} need confirmation`,
      }));
    }
    if (skippedCount > 0) {
      progressWrap.appendChild(el("span", {
        class: "pill pill-optional",
        text: `${skippedCount} skipped`,
      }));
    }
    head.appendChild(progressWrap);
    section.appendChild(head);

    const body = el("div", {
      class: "questionnaire-category-body",
      attrs: { id: bodyId },
    });
    body.hidden = !isOpen;
    if (!categoryQuestions.length) {
      body.appendChild(el("p", { class: "small muted", text: "No questions in this category." }));
    } else {
      categoryQuestions.forEach((item) => body.appendChild(buildQuestionCard(item)));
    }
    toggle.addEventListener("click", () => {
      isOpen = !isOpen;
      state.questionnaireExpanded[cid] = isOpen;
      body.hidden = !isOpen;
      toggle.setAttribute("aria-expanded", String(isOpen));
      caret.textContent = isOpen ? "▾" : "▸";
    });
    section.appendChild(body);
    return section;
  }

  function questionnaireFilterDefinitions() {
    const filters = [
      ["all", "All"],
      ["onboarding", "Onboarding"],
    ];
    if (!onboardingOnly) filters.push(["application_only", "Application-only"]);
    filters.push(
      ["needs_review", "Needs review"],
      ["approved", "Approved"],
      ["restricted", "Restricted"],
      ["unanswered", "Not answered"],
      ["skipped", "Skipped"],
    );
    return filters;
  }

  function questionnaireQuestionMatches(q, category, normalizedSearch) {
    const status = String(q.status || q.state || "not_answered");
    if (activeFilter === "onboarding" && q.onboarding_suitable !== true) return false;
    if (activeFilter === "application_only" && q.onboarding_suitable === true) return false;
    if (activeFilter === "needs_review" && status !== "answered_needs_review") return false;
    if (activeFilter === "approved" && status !== "answered_approved") return false;
    if (activeFilter === "restricted" && !questionRequiresConfirmation(q)) return false;
    if (activeFilter === "unanswered" && (q.answered === true || status !== "not_answered")) return false;
    if (activeFilter === "skipped" && status !== "skipped") return false;
    if (!normalizedSearch) return true;
    const pieces = [
      q.id,
      q.question,
      q.description,
      q.category_id,
      category && category.name,
      category && category.description,
      q.display_value,
      q.answer,
      q.reason,
      q.source_of_truth,
    ];
    if (Array.isArray(q.choices)) {
      q.choices.forEach((choice) => {
        if (choice && choice.value !== undefined && choice.value !== null) pieces.push(choice.value);
        if (choice) pieces.push(questionnaireChoiceLabel(choice));
      });
    }
    if (q.answer_type === "boolean") pieces.push("yes", "no");
    const haystack = pieces.filter((item) => item !== undefined && item !== null && item !== "")
      .join(" ")
      .toLowerCase();
    return haystack.includes(normalizedSearch);
  }

  function updateQuestionnaireFilterControls() {
    filterButtons.forEach((btn) => {
      const active = btn.dataset.filter === activeFilter;
      btn.className = active
        ? "button button-small active" : "button button-secondary button-small";
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (filterClearButton) {
      const hasFilter = activeFilter !== "all" || Boolean(searchQuery.trim());
      filterClearButton.disabled = !hasFilter;
      filterClearButton.hidden = !hasFilter;
    }
  }

  function clearQuestionnaireFilters() {
    searchQuery = "";
    activeFilter = "all";
    if (filterSearchInput) filterSearchInput.value = "";
    updateQuestionnaireFilterControls();
    renderCategories();
  }

  function jumpToQuestionnaireCategory(cid) {
    if (!categoriesMount) return;
    const section = Array.from(categoriesMount.querySelectorAll(".questionnaire-category"))
      .find((item) => item.dataset.categoryId === cid);
    if (!section) return;
    const body = section.querySelector(".questionnaire-category-body");
    const toggle = section.querySelector(".questionnaire-category-toggle");
    if (body && body.hidden && toggle) toggle.click();
    if (typeof section.scrollIntoView === "function") {
      section.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    if (toggle && typeof toggle.focus === "function") {
      toggle.focus({ preventScroll: true });
    }
  }

  function renderCategories() {
    if (!categoriesMount || !snapshot) return;
    clear(categoriesMount);
    if (categoryNavMount) clear(categoryNavMount);
    const normalizedSearch = searchQuery.trim().toLowerCase();
    const filtering = activeFilter !== "all" || Boolean(normalizedSearch);
    const categories = Array.isArray(snapshot.categories) ? snapshot.categories : [];
    let visibleCount = 0;
    categories.forEach((category) => {
      const allQuestions = Array.isArray(category.questions) ? category.questions : [];
      const visibleQuestions = allQuestions.filter((item) =>
        questionnaireQuestionMatches(item, category, normalizedSearch)
      );
      if (!visibleQuestions.length) return;
      visibleCount += visibleQuestions.length;
      categoriesMount.appendChild(buildCategory(category, visibleQuestions, filtering));
      if (categoryNavMount) {
        const navButton = button(
          `Jump to ${String(category.name || category.id || "")}`,
          "questionnaire-category-nav-button",
          () => jumpToQuestionnaireCategory(String(category.id || "")),
          { icon: "arrow-right", iconSize: 14 }
        );
        navButton.dataset.categoryNav = String(category.id || "");
        categoryNavMount.appendChild(navButton);
      }
    });
    if (!visibleCount) {
      categoriesMount.appendChild(emptyState(
        "search",
        "No questions match your search or filters",
        "Try a different search term or clear the active filter to see all questions.",
        [button("Clear search and filters", "button button-secondary", clearQuestionnaireFilters)],
      ));
    }
    if (filterResultCount) {
      filterResultCount.textContent = `Showing ${visibleCount} of ${totalQuestionCount} questions`;
    }
    updateQuestionnaireFilterControls();
  }

  function renderSummary() {
    const progress = progressData || (snapshot && snapshot.progress) || {};
    const stale = staleEntries();
    const categories = snapshot && Array.isArray(snapshot.categories) ? snapshot.categories : [];
    let conditionalUnavailableCount = 0;
    let onboardingQuestionCount = 0;
    let applicationOnlyQuestionCount = 0;
    categories.forEach((category) => {
      (Array.isArray(category.questions) ? category.questions : []).forEach((item) => {
        if (item && item.available === false) conditionalUnavailableCount += 1;
        if (item && item.onboarding_suitable === true) onboardingQuestionCount += 1;
        else if (item) applicationOnlyQuestionCount += 1;
      });
    });
    const section = el("section", { class: "card questionnaire-summary" });
    section.appendChild(el("h2", { text: "Questionnaire progress" }));
    section.appendChild(el("p", {
      class: "section-hint",
      text: onboardingOnly
        ? "Questions reflect the current catalog and conditional availability. Profile and preferences answers remain in their authoritative source; every profile-backed fact requires explicit approval of its exact value and source before automatic reuse."
        : "All catalog questions are shown, with application-only questions marked separately from onboarding questions. Answers saved here are explicit global Answer Bank entries. Per-application answers remain in the job workspace and are never promoted automatically. Every answer, including sensitive answers, requires explicit approval of the exact content before automatic reuse.",
    }));
    const pills = el("div", { class: "row questionnaire-summary-pills" });
    const addPill = (text, className) => pills.appendChild(el("span", {
      class: `pill ${className || "pill-neutral"}`,
      text,
    }));
    addPill(`Applicable: ${Number(progress.total || 0)}`, "pill-neutral");
    addPill(`Answered: ${Number(progress.answered || 0)}`, "pill-neutral");
    addPill(`Ready: ${Number(progress.ready_count || 0)}`, "pill-approved");
    addPill(`Needs review: ${Number(progress.answered_needs_review || 0)}`, "pill-review");
    addPill(
      `Requires confirmation: ${Number(progress.requires_confirmation ?? progress.requires_explicit_confirmation ?? 0)}`,
      "pill-restricted"
    );
    addPill(`Not answered: ${Number(progress.not_answered || 0)}`, "pill-neutral");
    addPill(`Skipped: ${Number(progress.skipped || 0)}`, "pill-optional");
    if (!onboardingOnly) {
      addPill(`Onboarding questions: ${onboardingQuestionCount}`, "pill-onboarding");
      addPill(`Application-only questions: ${applicationOnlyQuestionCount}`, "pill-application-only");
    }
    if (conditionalUnavailableCount > 0) {
      addPill(`Conditional unavailable: ${conditionalUnavailableCount}`, "pill-neutral");
    }
    if (stale.count > 0) addPill(`Stale answers: ${stale.count}`, "pill-invalid");
    section.appendChild(pills);

    const allReady = Boolean(progress.complete) && stale.count === 0;
    if (allReady) {
      section.appendChild(inlineAlert(
        "All applicable answers are ready (approved or sourced from your confirmed profile/preferences).",
        "success"
      ));
    } else if (stale.count > 0) {
      section.appendChild(inlineAlert(
        "Not all applicable answers are ready: some saved answers are stale or no longer available. Review the warnings below before relying on them for applications.",
        "warning"
      ));
    } else {
      section.appendChild(inlineAlert(
        "Not all applicable questions are answered or approved yet. Answer Bank is optional; you can continue and return later.",
        "info"
      ));
    }

    if (stale.count > 0) {
      const entries = stale.list.slice();
      const snapshotStale = snapshot && Array.isArray(snapshot.stale_answers) ? snapshot.stale_answers : [];
      snapshotStale.forEach((entry) => {
        const exists = entries.some((item) =>
          String(item.question_id || "") === String(entry.question_id || "")
          && String(item.question || "") === String(entry.question || "")
        );
        if (!exists) entries.push(entry);
      });
      const list = el("ul", { class: "questionnaire-stale-summary small" });
      const seen = new Set();
      entries.forEach((entry) => {
        const qid = String(entry.question_id || "");
        const question = String(entry.question || (questionMap[qid] && questionMap[qid].question) || qid || "Unknown question");
        const reasons = Array.isArray(entry.reasons)
          ? entry.reasons.map(staleReasonLabel).join("; ")
          : "";
        const key = `${qid}|${question}|${reasons}`;
        if (seen.has(key)) return;
        seen.add(key);
        list.appendChild(el("li", {
          text: `${question}${reasons ? ` — ${reasons}` : ""}`,
        }));
      });
      section.appendChild(el("h3", { text: "Stale answer warnings" }));
      section.appendChild(list);
    }
    mount.appendChild(section);
  }

  function renderAll() {
    interactionSerial += 1;
    clear(mount);
    categoriesMount = null;
    categoryNavMount = null;
    filterResultCount = null;
    filterSearchInput = null;
    filterClearButton = null;
    filterButtons = [];
    const headerActions = [];
    if (typeof settings.onOpenLegacy === "function") {
      headerActions.push(button(
        "Jump to legacy answers",
        "button button-secondary",
        settings.onOpenLegacy,
        { icon: "message" }
      ));
    }
    headerActions.push(button(
      "Refresh questionnaire",
      "button button-secondary",
      () => {
        loadQuestionnaire({ initial: false });
      },
      { icon: "refresh", disabled: fetching }
    ));
    mount.appendChild(pageHeader(
      settings.title || "Answer Bank",
      settings.intro || "Answer common application questions from the catalog. Answers stay local. Every reusable answer or profile-backed fact requires explicit approval of its exact value and source.",
      headerActions
    ));

    if (loading && !snapshot) {
      mount.appendChild(loadingBlock("Loading questionnaire…"));
      renderContinueAction();
      return;
    }
    if (fatalError) {
      mount.appendChild(el("section", { class: "card" }, [
        inlineAlert(fatalError, "error"),
        el("div", { class: "row" }, [
          button("Retry", "button", () => loadQuestionnaire({ initial: true })),
        ]),
      ]));
      renderContinueAction();
      return;
    }
    if (refreshError) {
      mount.appendChild(inlineAlert(
        "The questionnaire could not be refreshed: " + refreshError + " Try refreshing again.",
        "error"
      ));
    }
    if (snapshot) {
      questionMap = {};
      const categories = Array.isArray(snapshot.categories) ? snapshot.categories : [];
      totalQuestionCount = 0;
      categories.forEach((category) => {
        (Array.isArray(category.questions) ? category.questions : []).forEach((item) => {
          if (item && item.id) questionMap[String(item.id)] = item;
          if (item) totalQuestionCount += 1;
        });
      });
      endpointStaleMap = new Map();
      staleEntries().list.forEach((entry) => {
        if (entry && entry.question_id) endpointStaleMap.set(String(entry.question_id), entry);
        if (entry && entry.question) endpointStaleMap.set(`text:${String(entry.question)}`, entry);
      });
      renderSummary();

      const filterSection = el("section", {
        class: "card questionnaire-filter-card",
        attrs: { "aria-label": "Answer Bank search and filters" },
      });
      const filterRow = el("div", { class: "questionnaire-filter-row" });
      filterSearchInput = el("input", {
        type: "search",
        value: searchQuery,
        attrs: {
          placeholder: "Search questions, choices, or answers…",
          "aria-label": "Search Answer Bank questions or answers",
        },
      });
      filterSearchInput.addEventListener("input", () => {
        searchQuery = filterSearchInput.value;
        updateQuestionnaireFilterControls();
        renderCategories();
      });
      const filterSearchWrap = el("div", { class: "search-field questionnaire-filter-search" }, [
        icon("search", 16),
        filterSearchInput,
      ]);
      filterRow.appendChild(filterSearchWrap);

      const filterDefs = questionnaireFilterDefinitions();
      if (!filterDefs.some(([key]) => key === activeFilter)) activeFilter = "all";
      filterButtons = filterDefs.map(([key, label]) => {
        const btn = button(label, "button button-secondary button-small", () => {
          activeFilter = key;
          updateQuestionnaireFilterControls();
          renderCategories();
        });
        btn.dataset.filter = key;
        return btn;
      });
      const filterTabs = el("div", {
        class: "filter-tabs questionnaire-filter-tabs",
        attrs: { role: "group", "aria-label": "Filter questions" },
      }, filterButtons);
      filterRow.appendChild(filterTabs);
      filterClearButton = button(
        "Clear search and filters",
        "button button-secondary button-small",
        clearQuestionnaireFilters
      );
      filterRow.appendChild(filterClearButton);
      filterSection.appendChild(filterRow);
      filterResultCount = el("p", {
        class: "questionnaire-result-count small muted",
        attrs: { role: "status" },
      });
      filterSection.appendChild(filterResultCount);
      categoryNavMount = el("nav", {
        class: "questionnaire-category-nav",
        attrs: { "aria-label": "Questionnaire category navigation" },
      });
      filterSection.appendChild(categoryNavMount);
      mount.appendChild(filterSection);

      categoriesMount = el("div", { class: "questionnaire-categories" });
      mount.appendChild(categoriesMount);
      updateQuestionnaireFilterControls();
      renderCategories();
    }
    renderContinueAction();
  }

  function renderContinueAction() {
    if (typeof settings.onContinue !== "function") return;
    mount.appendChild(el("div", { class: "row step-actions questionnaire-step-actions" }, [
      button(settings.continueLabel || "Continue", "button", settings.onContinue, {
        icon: "arrow-right",
      }),
    ]));
  }

  loadQuestionnaire({ initial: true });
}

function renderAnswersStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  renderCanonicalQuestionnaire(mount, {
    title: "Answer Bank",
    intro: "Review common application questions from the catalog. Profile and preferences answers remain in your confirmed data and require explicit approval before reuse; sensitive answers can also be explicitly approved for reuse.",
    continueLabel: "Continue to preferences",
    onContinue: () => navigateOnboarding("preferences"),
  });
}

function renderMainAnswerBankPage(content) {
  const jumpToLegacy = () => {
    const section = document.getElementById("legacy-answer-bank");
    if (!section) return;
    if (typeof section.scrollIntoView === "function") {
      section.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    const heading = section.querySelector("h2");
    if (heading && typeof heading.focus === "function") {
      heading.setAttribute("tabindex", "-1");
      heading.focus({ preventScroll: true });
    }
  };
  renderCanonicalQuestionnaire(content, {
    onboardingOnly: false,
    title: "Answer Bank",
    intro: "Manage all canonical application answers across the 9 catalog categories. Answers saved here are explicit global Answer Bank entries. Application-only questions are marked and are not part of onboarding; per-application answers remain in the job workspace and are never promoted automatically. Sensitive answers can be explicitly approved for reuse; every approval is bound to the exact answer value and source.",
    onEditProfile: () => renderMain("profile"),
    onEditPreferences: () => renderMain("preferences"),
    onOpenLegacy: jumpToLegacy,
  });
  const legacySection = el("section", {
    class: "card questionnaire-legacy-section",
    attrs: { id: "legacy-answer-bank" },
  });
  const legacyHeading = el("div", { class: "card-heading questionnaire-legacy-heading" }, [
    el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("message", 16)),
    el("div", {}, [
      el("h2", { attrs: { tabindex: "-1" }, text: "Unlinked legacy answers" }),
      el("p", {
        class: "card-subtitle",
        text: "Custom legacy answers that do not match any canonical catalog question. They are preserved as-is and excluded from the canonical list to prevent duplicates. Canonical questions are managed above; legacy answers are never migrated, approved, deleted, or modified automatically.",
      }),
    ]),
  ]);
  legacySection.appendChild(legacyHeading);
  const legacyMount = el("div", { class: "questionnaire-legacy-mount" });
  legacySection.appendChild(legacyMount);
  content.appendChild(legacySection);
  renderAnswerBankManager(legacyMount, { unlinkedOnly: true });
}

/* ---------------------------------------------------------------- preferences form */

const EMPLOYMENT_TYPE_OPTIONS = Object.freeze([
  Object.freeze({ value: "full_time", label: "Full-time" }),
  Object.freeze({ value: "part_time", label: "Part-time" }),
  Object.freeze({ value: "contract", label: "Contract" }),
  Object.freeze({ value: "temporary", label: "Temporary" }),
  Object.freeze({ value: "internship", label: "Internship" }),
]);
const EMPLOYMENT_TYPE_PREFERENCE_OPTIONS = Object.freeze([
  Object.freeze({ value: "full_time", label: "Full-time" }),
  Object.freeze({ value: "contract", label: "Contract" }),
  Object.freeze({ value: "either", label: "Either" }),
]);

function normalizeEmploymentType(value) {
  const text = String(value ?? "").trim();
  if (!text) return "";
  const key = text.toLowerCase().replace(/[\s-]+/g, "_");
  if (["full_time", "part_time", "contract", "temporary", "internship", "either"].includes(key)) {
    return key;
  }
  return text;
}

function normalizeEmploymentTypePreference(value) {
  const key = normalizeEmploymentType(value);
  return ["full_time", "contract", "either"].includes(key) ? key : "";
}

function employmentTypeLabel(value) {
  const normalized = normalizeEmploymentType(value);
  const option = [...EMPLOYMENT_TYPE_OPTIONS, ...EMPLOYMENT_TYPE_PREFERENCE_OPTIONS]
    .find((item) => item.value === normalized);
  return option ? option.label : String(value ?? "");
}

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
  const useStoredDraft = Boolean(onboarding && state.preferencesDraft && state.preferencesDraftDirty);
  const draft = JSON.parse(JSON.stringify(useStoredDraft ? state.preferencesDraft : (data.preferences || {})));
  const prefDescription = "All fields are optional. No defaults are invented; leave anything blank that you have not configured. Invalid values are rejected before saving.";
  container.appendChild(pageHeader(onboarding ? "Job preferences" : "Job Preferences", prefDescription));
  const errorMount = el("div");
  const messageMount = el("div");
  const warningMount = el("div", { class: "preferences-warning-mount" });
  const renderWarnings = (warnings) => {
    clear(warningMount);
    (Array.isArray(warnings) ? warnings : []).forEach((warning) => {
      if (String(warning || "").trim()) warningMount.appendChild(inlineAlert(String(warning), "warning"));
    });
  };
  renderWarnings(data.validation && data.validation.warnings);
  const formCard = el("section", { class: "card form-card" });
  const markPreferencesDirty = () => {
    if (!onboarding) return;
    state.preferencesDraft = draft;
    state.preferencesDraftDirty = true;
  };
  const rolesSection = el("div", { class: "form-section" }, [
    el("h2", { text: "Roles and locations" }),
    el("p", { class: "section-hint", text: "Describe the roles and places you want discovery and ranking to favor." }),
  ]);
  const compSection = el("div", { class: "form-section" }, [
    el("h2", { text: "Exclusions and compensation" }),
    el("p", { class: "section-hint", text: "Optional constraints; exclusions reduce ranking while hard exclusions require explicit preference entries." }),
  ]);
  const logisticsSection = el("div", { class: "form-section" }, [
    el("h2", { text: "Logistics and cover letter" }),
    el("p", { class: "section-hint", text: "Helpful context for applications and follow-up; these do not affect matching scores." }),
  ]);

  const listField = (key, label, placeholder, lines = false) => {
    const value = Array.isArray(draft[key]) ? draft[key].join(lines ? "\n" : ", ") : "";
    const input = lines
      ? el("textarea", { value, attrs: { placeholder, "aria-label": `${label} (optional)` } })
      : el("input", { type: "text", value, attrs: { placeholder, "aria-label": `${label} (optional)` } });
    input.dataset.prefKey = key;
    input.dataset.prefKind = "list";
    input.dataset.prefLines = lines ? "1" : "0";
    input.addEventListener("input", () => {
      draft[key] = String(input.value || "").split(lines ? /\r?\n/ : /,/).map((item) => item.trim()).filter(Boolean);
      markPreferencesDirty();
    });
    return el("div", { class: "field" }, [
      el("label", { text: `${label} (optional)` }),
      input,
    ]);
  };
  rolesSection.appendChild(listField("target_titles", "Target job titles", "e.g., ADAS Validation Engineer", true));
  rolesSection.appendChild(listField("locations", "Preferred locations", "e.g., Detroit, MI", true));

  const hadEmploymentTypes = Object.prototype.hasOwnProperty.call(draft, "employment_types");
  const initialEmploymentTypesRaw = Array.isArray(draft.employment_types)
    ? draft.employment_types.filter((item) => typeof item === "string" && item.trim())
    : [];
  const standardEmploymentValues = new Set(EMPLOYMENT_TYPE_OPTIONS.map((item) => item.value));
  const extraEmploymentTypes = [];
  const seenExtraEmployment = new Set();
  for (const rawItem of initialEmploymentTypesRaw) {
    const normalizedItem = normalizeEmploymentType(rawItem);
    if (standardEmploymentValues.has(normalizedItem)) continue;
    if (seenExtraEmployment.has(rawItem)) continue;
    seenExtraEmployment.add(rawItem);
    extraEmploymentTypes.push(rawItem);
  }
  const employmentTypesSelect = el("select", {
    attrs: {
      multiple: true,
      size: String(Math.max(3, EMPLOYMENT_TYPE_OPTIONS.length + extraEmploymentTypes.length)),
      "aria-label": "Employment types (optional)",
    },
    dataset: { prefKey: "employment_types", prefKind: "employment_types" },
  });
  for (const optionDef of EMPLOYMENT_TYPE_OPTIONS) {
    const option = el("option", { value: optionDef.value, text: optionDef.label });
    option.selected = initialEmploymentTypesRaw.some(
      (item) => normalizeEmploymentType(item) === optionDef.value
    );
    employmentTypesSelect.appendChild(option);
  }
  for (const rawItem of extraEmploymentTypes) {
    const option = el("option", {
      value: rawItem,
      text: normalizeEmploymentType(rawItem) === "either"
        ? "Either (legacy - review or remove)"
        : `${rawItem.trim()} (preserved custom)`,
    });
    option.selected = true;
    employmentTypesSelect.appendChild(option);
  }
  employmentTypesSelect.addEventListener("change", markPreferencesDirty);

  function buildEmploymentTypesSelection() {
    const selected = new Set(
      Array.from(employmentTypesSelect.selectedOptions).map((option) => option.value)
    );
    const output = [];
    for (const rawItem of initialEmploymentTypesRaw) {
      const normalizedItem = normalizeEmploymentType(rawItem);
      const selectedKey = standardEmploymentValues.has(normalizedItem)
        ? normalizedItem : rawItem;
      if (selected.has(selectedKey) && !output.includes(rawItem)) output.push(rawItem);
    }
    const initialCanonical = new Set(
      initialEmploymentTypesRaw.map((item) => normalizeEmploymentType(item))
    );
    for (const optionDef of EMPLOYMENT_TYPE_OPTIONS) {
      if (selected.has(optionDef.value) && !initialCanonical.has(optionDef.value)) {
        output.push(optionDef.value);
      }
    }
    for (const rawItem of extraEmploymentTypes) {
      if (selected.has(rawItem) && !output.includes(rawItem)) output.push(rawItem);
    }
    return output;
  }

  const hadEmploymentPreference = Object.prototype.hasOwnProperty.call(
    draft, "employment_type_preference"
  );
  const initialEmploymentPreference = normalizeEmploymentTypePreference(
    draft.employment_type_preference
  );
  const employmentPreferenceSelect = el("select", {
    attrs: { "aria-label": "Employment type preference (optional)" },
    dataset: { prefKey: "employment_type_preference", prefKind: "employment_preference" },
  });
  employmentPreferenceSelect.appendChild(el("option", { value: "", text: "Not specified" }));
  for (const optionDef of EMPLOYMENT_TYPE_PREFERENCE_OPTIONS) {
    employmentPreferenceSelect.appendChild(
      el("option", { value: optionDef.value, text: optionDef.label })
    );
  }
  employmentPreferenceSelect.value = initialEmploymentPreference;
  employmentPreferenceSelect.addEventListener("change", markPreferencesDirty);

  const employmentTypesField = el("div", { class: "field" }, [
    el("label", { text: "Employment types (optional)" }),
    employmentTypesSelect,
    el("p", {
      class: "small muted",
      text: "Select every employment arrangement you would consider (multi-select).",
    }),
  ]);
  rolesSection.appendChild(el("div", { class: "grid grid-2" }, [
    listField("work_modes", "Work modes", "e.g., remote, hybrid, onsite"),
    employmentTypesField,
  ]));
  rolesSection.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Employment type preference (optional)" }),
    employmentPreferenceSelect,
    el("p", {
      class: "small muted",
      text: "Separate single-select primary preference (full-time, contract, or either). Stored independently from the employment types list.",
    }),
  ]));
  compSection.appendChild(listField("exclusions", "Exclusions", "e.g., manager roles, security clearance", true));

  const relocationSelect = el("select", { attrs: { "aria-label": "Relocation preference (optional)" } }, [
    el("option", { value: "", text: "Not specified" }),
    el("option", { value: "true", text: "Open to relocation" }),
    el("option", { value: "false", text: "Not open to relocation" }),
  ]);
  if (draft.relocation === true) relocationSelect.value = "true";
  else if (draft.relocation === false) relocationSelect.value = "false";
  relocationSelect.addEventListener("change", () => {
    if (relocationSelect.value === "true") draft.relocation = true;
    else if (relocationSelect.value === "false") draft.relocation = false;
    else draft.relocation = null;
    markPreferencesDirty();
  });
  const salaryInput = el("input", {
    type: "text",
    value: draft.salary_floor === undefined || draft.salary_floor === null ? "" : String(draft.salary_floor),
    attrs: { placeholder: "Optional number or note", "aria-label": "Salary floor (optional)" },
  });
  salaryInput.addEventListener("input", () => {
    draft.salary_floor = salaryInput.value;
    markPreferencesDirty();
  });
  compSection.appendChild(el("div", { class: "grid grid-2" }, [
    el("div", { class: "field" }, [
      el("label", { text: "Relocation preference (optional)" }),
      relocationSelect,
    ]),
    el("div", { class: "field" }, [
      el("label", { text: "Salary floor (optional)" }),
      salaryInput,
    ]),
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
      attrs: { placeholder, "aria-label": `${label} (optional)` },
    });
    input.addEventListener("input", () => {
      draft[key] = input.value;
      markPreferencesDirty();
    });
    simpleInputs[key] = input;
    logisticsSection.appendChild(el("div", { class: "field" }, [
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
    const builtEmploymentTypes = buildEmploymentTypesSelection();
    if (builtEmploymentTypes.length || hadEmploymentTypes) {
      payload.employment_types = builtEmploymentTypes;
    } else {
      delete payload.employment_types;
    }
    const employmentPreference = employmentPreferenceSelect.value;
    if (!employmentPreference) {
      if (hadEmploymentPreference) payload.employment_type_preference = null;
      else delete payload.employment_type_preference;
    } else {
      payload.employment_type_preference = employmentPreference;
    }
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
      state.preferencesDraft = null;
      state.preferencesDraftDirty = false;
      renderWarnings(saved.validation && saved.validation.warnings);
      if (onboarding) {
        try { state.startup = await api("GET", "/api/startup"); } catch (error) { /* optional */ }
        refreshOnboardingNavigator();
      }
      showToast("Preferences saved.", "success");
      messageMount.appendChild(inlineAlert("Preferences saved and validated.", "success"));
    } catch (error) {
      errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
    } finally {
      saveButton.disabled = false;
      saveButton.textContent = "Save preferences";
    }
  });
  const logisticsFields = logisticsSection.querySelectorAll(".field");
  if (logisticsFields.length >= 3) {
    const logisticsGrid = el("div", { class: "grid grid-3" });
    logisticsFields.forEach((field) => logisticsGrid.appendChild(field));
    logisticsSection.appendChild(logisticsGrid);
  }
  formCard.append(warningMount, rolesSection, compSection, logisticsSection);
  formCard.appendChild(errorMount);
  formCard.appendChild(messageMount);
  const prefActions = [saveButton];
  prefActions.push(button("Discard changes", "button button-secondary", () => {
    state.preferencesDraft = null;
    state.preferencesDraftDirty = false;
    renderPreferencesForm(container, options);
  }));
  formCard.appendChild(el("div", { class: "form-actions" }, prefActions));
  container.appendChild(formCard);
  if (onboarding) {
    container.appendChild(el("div", { class: "row step-actions" }, [
      button("Continue to readiness", "button", onContinue || (() => navigateOnboarding("readiness")), { icon: "arrow-right" }),
    ]));
  }
}

function renderPreferencesStep(container) {
  const mount = el("div");
  container.appendChild(mount);
  renderPreferencesForm(mount, {
    onboarding: true,
    onContinue: () => navigateOnboarding("readiness"),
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
    const statusClass = String(op.status || "").toLowerCase().replace(/[^a-z]+/g, "-");
    const card = el("article", { class: `readiness-card readiness-status-${statusClass}` }, [
      el("div", { class: "readiness-card-top" }, [
        el("span", { class: "readiness-icon", attrs: { "aria-hidden": "true" } }, icon(OPERATION_ICONS[key] || "check", 17)),
        el("h3", { text: label }),
        statusBadge(op.status),
      ]),
      el("p", { class: "readiness-message", text: op.message || "" }),
    ]);
    if (op.next_step) card.appendChild(el("p", { class: "small muted readiness-next", text: "Next: " + op.next_step }));
    if (key === "tracker" && op.status === "Missing" && options.onTrackerInit) {
      card.appendChild(el("div", { class: "row" }, [
        button("Create empty tracker", "button button-secondary button-small", options.onTrackerInit),
      ]));
    }
    grid.appendChild(card);
  }
  container.appendChild(grid);
  if (Array.isArray(report.next_steps) && report.next_steps.length) {
    const nextCard = el("div", { class: "next-steps-card" }, [
      el("h3", { text: "Suggested next steps" }),
      el("ol", { class: "next-steps-list" }, report.next_steps.map((step) => el("li", { text: step }))),
    ]);
    container.appendChild(nextCard);
  }
}

async function renderReadinessStep(container) {
  container.appendChild(el("h1", { text: "Profile readiness" }));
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
      refreshOnboardingNavigator();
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
      actionMount.appendChild(button("Back to preferences", "button button-secondary", () => navigateOnboarding("preferences")));
      actionMount.appendChild(button("Edit profile details", "button button-secondary", () => navigateOnboarding("profile")));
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
  clearOnboardingHash();
  setPill("Profile ready", "pill-ready");
  view.classList.add("shell-view");
  clear(view);
  window.scrollTo({ top: 0, left: 0 });
  const layout = el("div", { class: "shell-layout" });
  const sidebar = el("aside", { class: "sidebar" });
  const nav = el("nav", { class: "sidebar-nav", attrs: { "aria-label": "Main navigation" } });
  const groups = [];
  for (const item of MAIN_NAV) {
    if (!groups.includes(item.group)) groups.push(item.group);
  }
  for (const groupName of groups) {
    const group = el("div", { class: "nav-group" }, [
      el("span", { class: "nav-group-label", text: groupName }),
    ]);
    for (const item of MAIN_NAV.filter((entry) => entry.group === groupName)) {
      const btn = button(item.label, "nav-button" + (item.key === page ? " active" : ""), () => {
        if (item.key === "find-jobs") state.opportunityKey = null;
        renderMain(item.key);
      }, { icon: item.icon, iconSize: 18 });
      if (item.key === page) btn.setAttribute("aria-current", "page");
      group.appendChild(btn);
    }
    nav.appendChild(group);
  }
  sidebar.appendChild(nav);
  sidebar.appendChild(el("div", { class: "sidebar-footer" }, [
    el("span", { class: "sidebar-footer-icon", attrs: { "aria-hidden": "true" } }, icon("shield", 18)),
    el("div", {}, [
      el("strong", { text: "Local-only workspace" }),
      el("span", { text: "Your profile stays on this computer." }),
    ]),
  ]));
  const mainColumn = el("div", { class: "main-column" });
  const content = el("section", { class: "content-area" });
  mainColumn.appendChild(content);
  layout.appendChild(sidebar);
  layout.appendChild(mainColumn);
  view.appendChild(layout);

  if (page === "dashboard") renderDashboardPage(content);
  else if (page === "find-jobs") {
    if (state.opportunityKey) renderOpportunityWorkspacePage(content, state.opportunityKey);
    else renderFindJobsPage(content);
  }
  else if (page === "applications") renderApplicationsPage(content);
  else if (page === "resume") renderMyResumePage(content);
  else if (page === "answers") renderMainAnswerBankPage(content);
  else if (page === "preferences") {
    renderPreferencesForm(content, {});
  } else if (page === "profile") {
    renderProfileForm(content, {});
  } else renderDashboardPage(content);
}

async function renderDashboardPage(content) {
  clear(content);
  content.appendChild(pageHeader(
    "Dashboard",
    "Your job search at a glance — readiness, discovery, and active applications.",
    [button("Refresh", "button button-secondary", () => renderDashboardPage(content), { icon: "refresh" })],
  ));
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
    statCard("Discovered opportunities", String(opp.total || 0), "stat-neutral", "briefcase"),
    statCard("Tier A — Strong", String(byTier.A || 0), "tier-a", "check"),
    statCard("Tier B — Potential", String(byTier.B || 0), "tier-b", "search"),
    statCard("Tier C — Weak", String(byTier.C || 0), "tier-c", "alert"),
    statCard("Incomplete JD", String(byTier.Incomplete || 0), "tier-incomplete", "file"),
  ]));
  const columns = el("div", { class: "dashboard-columns" });
  const mainColumn = el("div", { class: "dashboard-main" });
  const sideColumn = el("div", { class: "dashboard-side" });
  columns.appendChild(mainColumn);
  columns.appendChild(sideColumn);
  mount.appendChild(columns);

  const workflowStates = (data.applications && data.applications.workflow) || {};
  const workflowCount = Object.values(workflowStates).reduce((total, count) => total + Number(count || 0), 0);
  const tracker = data.applications && data.applications.tracker;
  const appsCard = el("section", { class: "card" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("clipboard", 18)),
      el("div", {}, [
        el("h2", { text: "Applications" }),
        el("p", { class: "card-subtitle", text: "From saved workflow state and the Excel tracker. No metrics are fabricated." }),
      ]),
    ]),
  ]);
  if (!workflowCount && (!tracker || !tracker.total)) {
    appsCard.appendChild(emptyState("clipboard", "No applications yet", "Discover opportunities in Find Jobs, then prepare and track applications here.", [
      button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); }, { icon: "briefcase" }),
    ]));
  } else {
    const chips = el("div", { class: "summary-chips" });
    for (const [stateName, count] of Object.entries(workflowStates)) {
      chips.appendChild(el("div", { class: "summary-chip" }, [
        el("span", { class: "summary-chip-value", text: String(count) }),
        el("span", { class: "summary-chip-label", text: stateName || "Unknown" }),
      ]));
    }
    if (tracker && tracker.by_status) {
      for (const [status, count] of Object.entries(tracker.by_status)) {
        chips.appendChild(el("div", { class: "summary-chip summary-chip-muted" }, [
          el("span", { class: "summary-chip-value", text: String(count) }),
          el("span", { class: "summary-chip-label", text: `Tracker · ${status || "blank"}` }),
        ]));
      }
    }
    appsCard.appendChild(chips);
  }
  appsCard.appendChild(el("p", {
    class: "summary-note",
    text: tracker
      ? `Excel tracker: ${tracker.total || 0} row(s) recorded.`
      : `Excel tracker: ${(data.applications && data.applications.tracker_status) || "Missing"}. Create an empty tracker from readiness or My Applications when ready.`,
  }));
  mainColumn.appendChild(appsCard);

  const discoveryCard = el("section", { class: "card" });
  renderLastDiscoverySummary(discoveryCard, data.last_discovery || {}, { onGoToFindJobs: () => renderMain("find-jobs") });
  mainColumn.appendChild(discoveryCard);

  const activityCard = el("section", { class: "card" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("clock", 18)),
      el("div", {}, [
        el("h2", { text: "Recent workflow activity" }),
        el("p", { class: "card-subtitle", text: "Latest recorded transitions across your opportunities." }),
      ]),
    ]),
  ]);
  if (!data.recent_activity || !data.recent_activity.length) {
    activityCard.appendChild(el("p", { class: "small muted", text: "No workflow activity yet." }));
  } else {
    activityCard.appendChild(renderActivityList(data.recent_activity));
  }
  mainColumn.appendChild(activityCard);

  const reviewCard = el("section", { class: "card" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("check", 18)),
      el("div", {}, [
        el("h2", { text: "Items requiring your review" }),
        el("p", { class: "card-subtitle", text: "Explicit actions still waiting on you." }),
      ]),
    ]),
  ]);
  const items = data.review_items || [];
  if (!items.length) {
    reviewCard.appendChild(el("p", { class: "small muted", text: "Nothing requires review right now." }));
  } else {
    for (const item of items) {
      const row = el("div", { class: "review-item" }, [
        el("span", { class: "review-item-icon", attrs: { "aria-hidden": "true" } }, icon(
          item.kind === "resume_review" || item.kind === "resume_confirmation" ? "file" : item.kind === "record_submission" ? "send" : "message",
          16
        )),
        el("span", { class: "review-item-label", text: item.label || item.kind || "Review item" }),
      ]);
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
  sideColumn.appendChild(reviewCard);

  const followUpCard = el("section", { class: "card" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("calendar", 18)),
      el("div", {}, [
        el("h2", { text: "Follow-ups due" }),
        el("p", { class: "card-subtitle", text: "Applied tracker rows older than 7 days." }),
      ]),
    ]),
  ]);
  if (!data.follow_ups || !data.follow_ups.length) {
    followUpCard.appendChild(el("p", { class: "small muted", text: "No follow-ups are due based on tracker dates." }));
  } else {
    followUpCard.appendChild(el("ul", { class: "evidence-list" }, data.follow_ups.map((item) => el("li", { text: `${item.company || "Unknown"} — applied ${item.applied || "date unknown"}` }))));
  }
  sideColumn.appendChild(followUpCard);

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
      el("div", { class: "card-heading" }, [
        el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("shield", 18)),
        el("div", {}, [
          el("h2", { text: "Profile readiness" }),
          el("p", { class: "card-subtitle", text: "Operations are evaluated independently." }),
        ]),
      ]),
      button("Refresh readiness", "button button-secondary button-small", async () => {
        try {
          const report = await api("GET", "/api/readiness");
          renderReadinessPanel(readinessMount, report.readiness, readinessOptions);
        } catch (error) {
          clear(readinessMount);
          readinessMount.appendChild(inlineAlert(errorMessage(error), "error"));
        }
      }, { icon: "refresh" }),
    ]),
  ]);
  readinessCard.appendChild(readinessMount);
  renderReadinessPanel(readinessMount, data.readiness, readinessOptions);
  mount.appendChild(readinessCard);
}

async function renderFindJobsPage(content) {
  clear(content);
  content.appendChild(pageHeader(
    "Find Jobs",
    "Scan approved companies, review matched opportunities, and choose where to apply.",
    [button("Refresh", "button button-secondary", () => renderFindJobsPage(content), { icon: "refresh" })],
  ));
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
    card.appendChild(el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("search", 18)),
      el("div", {}, [
        el("h2", { text: "Discovery" }),
        el("p", { class: "card-subtitle", text: "Scan approved company career boards using the existing scanner adapters and matching rules." }),
      ]),
    ]));
    const layoutGrid = el("div", { class: "discovery-layout" });
    const companiesMount = el("div", { class: "sub-section discovery-companies" });
    renderApprovedCompanies(companiesMount, config, async () => { await refreshAll(); });
    layoutGrid.appendChild(companiesMount);
    const controls = el("div", { class: "sub-section discovery-controls" });
    controls.appendChild(el("h3", { text: "Preferences and exclusions applied" }));
    controls.appendChild(renderPreferenceSummary(config.preferences || {}));
    const resultMount = el("div", { class: "discovery-result" });
    const adjacent = el("input", { type: "checkbox", checked: local.discoveryOptions.include_adjacent, attrs: { id: "discover-adjacent" } });
    adjacent.addEventListener("change", () => { local.discoveryOptions.include_adjacent = adjacent.checked; });
    const maxDays = el("input", { type: "number", value: String(local.discoveryOptions.max_days), attrs: { id: "discover-max-days", min: "1", max: "30", "aria-label": "Maximum posting age in days" } });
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
    controls.appendChild(el("div", { class: "discovery-options" }, [
      el("div", { class: "field" }, [
        el("span", { class: "field-label", text: "Title policy" }),
        el("label", { class: "checkbox-item", attrs: { for: "discover-adjacent" } }, [adjacent, " Include adjacent-title roles for full-JD review (strict tester titles remain the default)"]),
      ]),
      el("div", { class: "field field-inline" }, [
        el("label", { for: "discover-max-days", text: "Maximum posting age (days)" }),
        maxDays,
      ]),
    ]));
    controls.appendChild(el("p", { class: "small muted", text: "Discovery scans only approved companies using the existing board adapters, applies configured exclusions, freshness and duplicate checks, requires a complete job description before a tier is assigned, and never invents postings." }));
    controls.appendChild(el("div", { class: "row" }, [runButton]));
    controls.appendChild(resultMount);
    layoutGrid.appendChild(controls);
    card.appendChild(layoutGrid);
    const lastCard = el("div", { class: "sub-section discovery-last-scan" });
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
    const listCard = el("div", { class: "opportunities-section" });
    const headerRow = el("div", { class: "section-header-row" }, [
      el("div", {}, [
        el("h2", { text: "Opportunities" }),
        el("p", { class: "section-subtitle", text: `${ranked.length} evaluated · ${(report.filtered || []).length} filtered during discovery` }),
      ]),
    ]);
    const last = report.last_discovery || {};
    headerRow.appendChild(el("span", { class: "last-scan-chip" }, [
      icon("clock", 14),
      el("span", { text: last.generated_at ? `Last scan ${formatTimestamp(last.generated_at)}` : "No discovery scan yet" }),
    ]));
    listCard.appendChild(headerRow);
    if (!last.generated_at) {
      listCard.appendChild(el("p", { class: "small muted", text: "Run discovery above once approved companies are configured. Opportunities with no job description stay Incomplete rather than being guessed." }));
    }
    const filterCard = el("div", { class: "filter-bar" });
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
    const searchWrap = el("div", { class: "search-field" }, [icon("search", 16), searchInput]);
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
    filterCard.appendChild(el("div", { class: "filters" }, [
      searchWrap, tierSelect, companySelect, sortSelect,
      el("label", { class: "checkbox-item", attrs: { for: "show-incomplete" } }, [incompleteCheck, " Show incomplete"]),
    ]));
    listCard.appendChild(filterCard);
    const listMountCards = el("div", { class: "opportunity-list" });
    listCard.appendChild(listMountCards);
    listMount.appendChild(listCard);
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
        target.appendChild(emptyState(
          "briefcase",
          ranked.length ? "No opportunities match these filters" : "No discovered opportunities yet",
          ranked.length
            ? "Try clearing the search or selecting a different tier or company."
            : "Add approved companies and run discovery above. Opportunities with no job description are kept as Incomplete rather than guessed.",
        ));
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
  content.appendChild(pageHeader(
    "My Applications",
    "Track every active application across workflow state and the Excel tracker.",
    [button("Refresh", "button button-secondary", () => renderApplicationsPage(content), { icon: "refresh" })],
  ));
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
  const trackerCard = el("section", { class: "card card-tight tracker-status-card" });
  trackerCard.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading card-heading-sm" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("grid", 16)),
      el("div", {}, [
        el("h2", { text: "Excel tracker" }),
        el("p", { class: "card-subtitle", text: trackerExists ? "Local workbook in the fixed 12-column schema." : "Create an empty tracker to record manual applications." }),
      ]),
    ]),
    statusBadge(trackerStatus === "Ready" ? "Ready" : trackerStatus),
  ]));
  if (trackerExists && data.tracker.summary) {
    const summary = data.tracker.summary;
    const counts = Object.entries(summary.by_status || {}).map(([key, value]) => `${key || "blank"}: ${value}`).join(" · ");
    trackerCard.appendChild(el("p", { class: "small tracker-summary-line", text: `${summary.total || 0} tracker row(s) recorded${counts ? " — " + counts : ""}.` }));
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
    mount.appendChild(emptyState(
      "clipboard",
      "No applications recorded yet",
      "Applications appear here from saved workflow state and the Excel tracker after you prepare an application and record your manual submission. Nothing is fabricated.",
      [button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); }, { icon: "briefcase" })],
    ));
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
  const searchWrap = el("div", { class: "search-field" }, [icon("search", 16), searchInput]);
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
    listMount.appendChild(el("div", { class: "app-table-head", attrs: { "aria-hidden": "true" } }, [
      el("span", { text: "Role" }),
      el("span", { text: "Match" }),
      el("span", { text: "Stage" }),
      el("span", { text: "Details" }),
      el("span", { text: "Updated" }),
      el("span", { text: "Actions" }),
    ]));
    listMount.appendChild(el("p", { class: "list-count", text: `${visible.length} of ${records.length} application record(s) shown.` }));
    if (!visible.length) {
      listMount.appendChild(emptyState("clipboard", "No applications match these filters", "Try clearing the search or choosing another filter."));
      return;
    }
    for (const record of visible) listMount.appendChild(renderApplicationRecord(record, statuses, () => renderApplicationsPage(content)));
  }
  searchInput.addEventListener("input", () => { local.search = searchInput.value; renderList(); });
  companySelect.addEventListener("change", () => { local.company = companySelect.value; renderList(); });
  tierSelect.addEventListener("change", () => { local.tier = tierSelect.value; renderList(); });
  statusSelect.addEventListener("change", () => { local.status = statusSelect.value; renderList(); });
  sortSelect.addEventListener("change", () => { local.sort = sortSelect.value; renderList(); });
  mount.appendChild(el("div", { class: "filter-bar" }, [
    el("div", { class: "filters" }, [searchWrap, companySelect, tierSelect, statusSelect, sortSelect]),
  ]));
  mount.appendChild(el("div", { class: "applications-table" }, [listMount]));
  renderList();
}

async function renderMyResumePage(content) {
  clear(content);
  content.appendChild(pageHeader(
    "My Resume",
    "Your preserved master resume and the tailored versions generated for specific opportunities.",
    [button("Refresh", "button button-secondary", () => renderMyResumePage(content), { icon: "refresh" })],
  ));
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
  const masterCard = el("section", { class: "card master-resume-card" });
  masterCard.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon card-heading-icon-lg", attrs: { "aria-hidden": "true" } }, icon("file", 20)),
      el("div", {}, [
        el("h2", { text: "Master resume" }),
        el("p", { class: "card-subtitle", text: "Your original master resume is preserved byte-for-byte. Tailored resumes are generated separately and never replace it." }),
      ]),
    ]),
    el("span", { class: "pill pill-primary", text: "Master — never overwritten" }),
  ]));
  const filesGrid = el("div", { class: "master-file-row" });
  const files = master.files || [];
  if (files.length) {
    files.forEach((name) => filesGrid.appendChild(el("span", { class: "file-chip" }, [icon("file", 15), el("span", { text: name })])));
  } else {
    filesGrid.appendChild(el("span", { class: "small muted", text: "No master resume file is present." }));
  }
  filesGrid.appendChild(statusBadge(master.status || "Unknown"));
  masterCard.appendChild(filesGrid);
  const reviewPanel = el("div", { class: "resume-review-panel" }, [
    el("h3", { text: "Profile extraction review" }),
  ]);
  if (!review.present) {
    reviewPanel.appendChild(el("p", { class: "small muted", text: "No resume review artifact is present." }));
  } else {
    reviewPanel.appendChild(el("p", { class: "small", text: review.confirmed ? `Confirmed${review.confirmed_at ? " on " + formatTimestamp(review.confirmed_at) : ""}. Extracted details were reviewed before saving to your profile.` : "A resume extraction is waiting for your explicit confirmation; it is not used for matching until confirmed." }));
    reviewPanel.appendChild(el("div", { class: "row" }, [
      statusBadge(review.confirmed ? "Ready" : "Needs review"),
      review.source_filename ? el("span", { class: "small muted", text: `Source: ${review.source_filename}` }) : null,
    ]));
    if (!review.confirmed) {
      reviewPanel.appendChild(button("Continue review in onboarding", "button button-secondary", () => {
        navigateOnboarding("review");
      }));
    }
  }
  masterCard.appendChild(reviewPanel);
  masterCard.appendChild(el("div", { class: "row" }, [
    button("Profile Settings", "button button-secondary", () => renderMain("profile"), { icon: "user" }),
    button("Profile readiness", "button button-secondary", () => renderMain("dashboard"), { icon: "shield" }),
  ]));
  mount.appendChild(masterCard);

  const generatedCard = el("section", { class: "card" });
  generatedCard.appendChild(el("div", { class: "card-heading" }, [
    el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("clipboard", 18)),
    el("div", {}, [
      el("h2", { text: "Tailored resumes" }),
      el("p", { class: "card-subtitle", text: "Stored in your profile's generated-resume folders. Approval is an explicit per-application action and never happens automatically." }),
    ]),
  ]));
  const generated = data.generated || [];
  if (!generated.length) {
    generatedCard.appendChild(emptyState(
      "file",
      "No tailored resumes yet",
      "Open an opportunity in Find Jobs to create a tailoring brief and generate documents.",
      [button("Go to Find Jobs", "button", () => { state.opportunityKey = null; renderMain("find-jobs"); }, { icon: "briefcase" })],
    ));
  }
  for (const job of generated) {
    const card = el("article", { class: "tailored-job-card" });
    const resumeInfo = job.resume || {};
    card.appendChild(el("div", { class: "row-between tailored-job-head" }, [
      el("div", {}, [
        el("h3", { text: `${job.title || "Role"} — ${job.company || "Company"}` }),
        el("p", { class: "small muted", text: `Application stage: ${job.workflow_state || "Unknown"}` }),
      ]),
      statusBadge(resumeInfo.reviewed ? "approved" : "needs_review"),
    ]));
    card.appendChild(el("p", { class: "small tailored-status", text: resumeInfo.reviewed ? `Approved for this application${resumeInfo.reviewed_at ? " on " + formatTimestamp(resumeInfo.reviewed_at) : ""}.` : resumeInfo.prepared ? "Generated — waiting for your explicit review and approval." : resumeInfo.rejected_at ? "Generated version was rejected; edit the tailoring configuration and regenerate." : "No generated resume is recorded for this opportunity." }));
    if (resumeInfo.prepared_at) card.appendChild(el("p", { class: "small muted", text: `Generated ${formatTimestamp(resumeInfo.prepared_at)}.` }));
    if (resumeInfo.rejected_at) card.appendChild(el("p", { class: "small muted", text: `Last rejected/returned to editing: ${formatTimestamp(resumeInfo.rejected_at)}` }));
    if (resumeInfo.last_error) card.appendChild(inlineAlert(resumeInfo.last_error, "error"));
    const docs = job.documents || [];
    if (!docs.length) {
      card.appendChild(el("p", { class: "small muted", text: "No generated PDF files are available on disk." }));
    } else {
      card.appendChild(el("ul", { class: "doc-list" }, docs.map((doc) => el("li", { class: "doc-row doc-card" }, [
        el("span", { class: "doc-icon", attrs: { "aria-hidden": "true" } }, icon(doc.kind === "Cover letter" ? "message" : "file", 18)),
        el("span", { class: "doc-copy" }, [
          el("strong", { text: doc.name }),
          el("span", { class: "small muted", text: `${doc.kind}${doc.size_bytes ? " · " + Math.max(1, Math.round(doc.size_bytes / 1024)) + " KB" : ""}${doc.updated_at ? " · " + formatTimestamp(doc.updated_at) : ""}` }),
        ]),
        el("span", { class: "row doc-actions" }, [
          linkButton("Preview", doc.preview_url, { newTab: true, icon: "eye" }),
          linkButton("Download", doc.download_url, { download: doc.name, icon: "download" }),
        ]),
      ]))));
    }
    card.appendChild(el("div", { class: "row" }, [
      button("Open opportunity workspace", "button button-secondary button-small", () => {
        state.opportunityKey = job.workflow_key;
        renderMain("find-jobs");
      }, { icon: "arrow-right" }),
      job.documents && job.documents[0] ? linkButton("Preview resume", job.documents[0].preview_url, { newTab: true, icon: "eye" }) : null,
    ]));
    generatedCard.appendChild(card);
  }
  mount.appendChild(generatedCard);
}

/* ---------------------------------------------------------------- dashboard/find-jobs helpers */

function statCard(label, value, className, iconName) {
  return el("article", { class: `stat-card ${className || ""}` }, [
    el("div", { class: "stat-card-head" }, [
      el("span", { class: "stat-label", text: label }),
      el("span", { class: "stat-icon", attrs: { "aria-hidden": "true" } }, icon(iconName || "grid", 16)),
    ]),
    el("div", { class: "stat-value", text: value }),
  ]);
}

function scanStateLabel(state) {
  const labels = {
    success: "successful",
    partial: "partial results",
    empty: "successful — no current postings",
    malformed: "malformed response",
    failed: "failed",
    unsupported: "unsupported (manual search only)",
  };
  return labels[state] || state || "unknown";
}

function freshnessPill(freshness) {
  if (!freshness || !freshness.status) return null;
  if (freshness.status === "stale") {
    return el("span", { class: "pill pill-review", text: freshness.message || "Stale posting" });
  }
  if (freshness.status === "unknown") {
    return el("span", { class: "pill pill-neutral", text: "Freshness unknown", attrs: { title: freshness.message || "Posting date unknown" } });
  }
  if (freshness.status === "fresh") {
    if (typeof freshness.age_days === "number" && freshness.age_days < 0) {
      return el("span", { class: "pill pill-neutral", text: "Freshness unknown", attrs: { title: freshness.message || "Posting date ambiguous" } });
    }
    return el("span", { class: "pill pill-approved", text: freshness.age_days === 0 || freshness.age_days === null ? "Fresh" : `Fresh · ${freshness.age_days}d`, attrs: { title: freshness.message || "" } });
  }
  return null;
}

function renderLastDiscoverySummary(container, last, options = {}) {
  clear(container);
  const header = el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("clock", 18)),
      el("div", {}, [
        el("h2", { text: "Last discovery scan" }),
        el("p", { class: "card-subtitle", text: "Latest scanner run and filters applied." }),
      ]),
    ]),
  ]);
  if (options.onGoToFindJobs) {
    header.appendChild(button("Go to Find Jobs", "button button-secondary button-small", () => {
      state.opportunityKey = null;
      options.onGoToFindJobs();
    }, { icon: "briefcase" }));
  }
  container.appendChild(header);
  if (!last || !last.generated_at) {
    container.appendChild(el("p", { class: "small muted", text: "No discovery scan has been recorded yet. Run discovery in Find Jobs to populate opportunities." }));
    return;
  }
  const filters = last.filters || {};
  container.appendChild(el("p", { class: "small muted scan-meta", text: `Scanned ${formatTimestamp(last.generated_at)} · ${filters.include_adjacent ? "adjacent titles included" : "strict tester titles only"} · max age ${filters.max_days ?? "?"} days` }));
  container.appendChild(el("div", { class: "summary-chips" }, [
    el("div", { class: "summary-chip" }, [el("span", { class: "summary-chip-value", text: String(last.reviewed ?? 0) }), el("span", { class: "summary-chip-label", text: "Reviewed" })]),
    el("div", { class: "summary-chip" }, [el("span", { class: "summary-chip-value", text: String(last.filtered ?? 0) }), el("span", { class: "summary-chip-label", text: "Filtered" })]),
    el("div", { class: "summary-chip" }, [el("span", { class: "summary-chip-value", text: String(last.omitted ?? 0) }), el("span", { class: "summary-chip-label", text: "Omitted" })]),
  ]));
  const scan = last.scan_report;
  if (scan) {
    const outcomes = scan.outcomes || {};
    const outcomeBits = [];
    if (outcomes.empty) outcomeBits.push(`${outcomes.empty} successful but empty`);
    if (outcomes.partial) outcomeBits.push(`${outcomes.partial} partial`);
    if (outcomes.malformed) outcomeBits.push(`${outcomes.malformed} malformed`);
    if (outcomes.unsupported) outcomeBits.push(`${outcomes.unsupported} unsupported`);
    if (scan.malformed_count) outcomeBits.push(`${scan.malformed_count} malformed record(s)`);
    if (scan.incomplete_count) outcomeBits.push(`${scan.incomplete_count} incomplete record(s)`);
    container.appendChild(el("p", { class: "small", text: `Company scan: ${scan.scanned_count ?? 0} scanned, ${scan.unscanned_count ?? 0} unscanned, ${scan.failed_count ?? 0} failed, ${scan.posting_count ?? 0} posting(s) fetched${outcomeBits.length ? " — " + outcomeBits.join(", ") : ""}.` }));
    if (Array.isArray(scan.companies) && scan.companies.length) {
      container.appendChild(el("details", { class: "details-block" }, [
        el("summary", { text: "Company scan details" }),
        el("ul", { class: "evidence-list" }, scan.companies.map((item) => {
          const state = item.scan_state || item.status;
          const bits = [
            `${item.company}: ${scanStateLabel(state)}`,
            item.adapter ? `(${item.adapter})` : "",
            item.posting_count ? `${item.posting_count} posting(s)` : "",
            item.last_success_at ? `last success ${formatTimestamp(item.last_success_at)}` : "no successful check yet",
            item.last_partial_at ? `last partial ${formatTimestamp(item.last_partial_at)}` : "",
            item.malformed_count ? `${item.malformed_count} malformed skipped` : "",
            item.incomplete_count ? `${item.incomplete_count} incomplete` : "",
            item.message ? item.message : "",
          ].filter(Boolean);
          return el("li", { text: bits.join(" — ") });
        })),
      ]));
    }
  }
  if (last.quality) {
    const quality = last.quality;
    const bits = [];
    if (quality.malformed) bits.push(`${quality.malformed} malformed record(s)`);
    if (quality.incomplete) bits.push(`${quality.incomplete} incomplete record(s)`);
    if (quality.duplicates) bits.push(`${quality.duplicates} duplicate(s)`);
    if (quality.unknown_date) bits.push(`${quality.unknown_date} unknown date(s)`);
    if (quality.invalid_url) bits.push(`${quality.invalid_url} invalid URL(s) removed`);
    if (bits.length) container.appendChild(el("p", { class: "small muted", text: `Posting checks: ${bits.join(", ")}.` }));
  }
  if (Array.isArray(last.warnings) && last.warnings.length) {
    container.appendChild(el("div", { class: "alert alert-warning" }, [
      el("span", { class: "alert-icon", attrs: { "aria-hidden": "true" } }, icon("alert", 16)),
      el("div", {}, [
        el("strong", { text: "Scan warnings" }),
        el("ul", { class: "evidence-list" }, last.warnings.map((warning) => el("li", { text: String(warning) }))),
      ]),
    ]));
  }
}

function renderActivityList(items) {
  return el("ol", { class: "timeline" }, items.map((item) => el("li", { class: "timeline-item" }, [
    el("span", { class: "timeline-dot", attrs: { "aria-hidden": "true" } }),
    el("div", { class: "timeline-body" }, [
      el("p", { class: "timeline-title", text: `${item.title || "Role"} · ${item.company || "Company"}` }),
      el("p", { class: "timeline-meta", text: `${item.stage || ""}${item.note ? " — " + item.note : ""} · ${formatTimestamp(item.at)}` }),
    ]),
  ])));
}

function renderDiscoveryResult(result) {
  const scan = result.scan || {};
  const status = result.status || "partial";
  const kind = status === "success" ? "success" : status === "error" ? "error" : "warning";
  const label = status === "success" ? "Discovery complete"
    : status === "unsupported" ? "No automated scanner adapters for the approved companies"
    : status === "partial" ? "Discovery completed with partial results"
    : status === "error" ? "Discovery could not scan the configured companies"
    : "Discovery finished with no postings";
  const outcomes = scan.outcomes || {};
  const details = [];
  if (outcomes.empty) details.push(`${outcomes.empty} source(s) successfully returned no postings`);
  if (outcomes.partial) details.push(`${outcomes.partial} source(s) returned partial results`);
  if (outcomes.malformed) details.push(`${outcomes.malformed} source(s) returned malformed records`);
  if (scan.malformed_count) details.push(`${scan.malformed_count} malformed record(s) skipped`);
  if (scan.incomplete_count) details.push(`${scan.incomplete_count} incomplete record(s)`);
  if (outcomes.unsupported) details.push(`${outcomes.unsupported} company source(s) unsupported for automated scanning`);
  const box = el("div", { class: `alert alert-${kind}` });
  box.appendChild(el("strong", { text: label }));
  box.appendChild(el("p", {
    text: `Scanned ${scan.scanned_count ?? 0} of ${scan.approved_company_count ?? 0} approved companies; fetched ${scan.posting_count ?? 0} posting(s); evaluated ${(result.counts && result.counts.reviewed) || 0}; filtered ${(result.counts && result.counts.filtered) || 0}; omitted ${(result.counts && result.counts.omitted) || 0}.`,
  }));
  if (details.length) box.appendChild(el("p", { class: "small", text: details.join(" · ") + "." }));
  const warnings = result.warnings || [];
  if (warnings.length) {
    box.appendChild(el("ul", { class: "evidence-list" }, warnings.map((warning) => el("li", { text: String(warning) }))));
  }
  return box;
}

function renderApprovedCompanies(container, config, onChange) {
  clear(container);
  const companies = config.approved_companies || [];
  container.appendChild(el("div", { class: "card-heading card-heading-sm" }, [
    el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("building", 16)),
    el("div", {}, [
      el("h3", { text: "Approved companies" }),
      el("p", { class: "card-subtitle", text: companies.length ? "Only approved companies are scanned; adapters are used where available." : "Add companies you are authorized to target." }),
    ]),
  ]));
  const list = el("div", { class: "company-list" });
  for (const item of companies) {
    const copy = el("div", { class: "company-copy" }, [
      el("strong", { text: item.company }),
      el("span", { class: item.supported ? "company-adapter" : "company-adapter company-adapter-manual", text: item.supported ? `Scanner ready · ${item.adapter}` : "Manual portal search only" }),
    ]);
    if (item.supported) {
      if (item.last_checked_at) {
        const bits = [
          `Last check ${formatTimestamp(item.last_checked_at)}: ${scanStateLabel(item.last_scan_state || item.last_status)}`,
          item.last_success_at ? `last success ${formatTimestamp(item.last_success_at)}` : "no successful check yet",
        ];
        if (item.last_message && item.last_scan_state !== "success") bits.push(item.last_message);
        copy.appendChild(el("span", { class: "company-scan-meta", text: bits.join(" · ") }));
        if (item.last_error) copy.appendChild(el("span", { class: "company-scan-meta company-scan-error", text: `Last error: ${item.last_error}` }));
        const sources = item.last_sources && typeof item.last_sources === "object" ? Object.entries(item.last_sources) : [];
        if (sources.length > 1 || (sources.length && item.last_error)) {
          const sourceList = el("ul", { class: "evidence-list company-source-list" }, sources.map(([name, source]) => el("li", {
            text: `${name}: ${scanStateLabel(source.last_status)}${source.last_posting_count ? ` · ${source.last_posting_count} posting(s)` : ""}${source.last_success_at ? ` · last success ${formatTimestamp(source.last_success_at)}` : ""}${source.last_message ? ` · ${source.last_message}` : ""}`,
          })));
          copy.appendChild(el("details", { class: "company-source-details" }, [
            el("summary", { text: `Source checks (${sources.length})` }), sourceList,
          ]));
        }
      } else {
        copy.appendChild(el("span", { class: "company-scan-meta", text: "Not checked yet" }));
      }
    }
    const row = el("div", { class: "company-item" }, [
      el("span", { class: "company-avatar", attrs: { "aria-hidden": "true" }, text: String(item.company || "?").trim().slice(0, 1).toUpperCase() }),
      copy,
    ]);
    row.appendChild(button("Remove", "button button-quiet button-small", async () => {
      const confirmed = await confirmAction({
        title: "Remove approved company",
        message: `Remove ${item.company} from the approved company list?`,
        confirmLabel: "Remove company",
        tone: "danger",
      });
      if (!confirmed) return;
      try {
        await api("DELETE", "/api/companies", { name: item.company });
        showToast("Company removed from approved list.", "success");
        await onChange();
      } catch (error) {
        showToast(errorMessage(error), "error");
      }
    }, { icon: "trash", iconSize: 14 }));
    list.appendChild(row);
  }
  if (!companies.length) {
    list.appendChild(el("p", { class: "small muted", text: "No approved companies configured." }));
  }
  container.appendChild(list);
  const input = el("input", { type: "text", attrs: { placeholder: "Add a company name", "aria-label": "New approved company name" } });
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
  container.appendChild(el("div", { class: "company-add-row" }, [input, addButton]));
}

function renderPreferenceSummary(prefs) {
  const rows = [];
  const add = (label, value) => {
    if (!value) return;
    if (Array.isArray(value)) {
      if (value.length) rows.push([label, value.join(", ")]);
    } else {
      rows.push([label, String(value)]);
    }
  };
  add("Target titles", prefs.target_titles);
  add("Locations", prefs.locations);
  add("Work modes", prefs.work_modes);
  add(
    "Employment types",
    Array.isArray(prefs.employment_types)
      ? prefs.employment_types.map((item) => employmentTypeLabel(item))
      : prefs.employment_types
  );
  add(
    "Employment type preference",
    prefs.employment_type_preference
      ? employmentTypeLabel(prefs.employment_type_preference)
      : ""
  );
  add("Exclusions", prefs.exclusions);
  add("Hard exclusions", prefs.hard_exclusions);
  if (!rows.length) {
    return el("p", { class: "small muted", text: "No job preferences configured yet. Preferences are optional; edit them in Job Preferences. Discovery still applies approved companies, freshness rules, duplicates, and the strict title policy." });
  }
  const list = el("dl", { class: "preference-list" });
  rows.forEach(([label, value]) => {
    list.appendChild(el("div", { class: "preference-item" }, [
      el("dt", { text: label }),
      el("dd", { text: value }),
    ]));
  });
  return list;
}

function renderOmittedAndFiltered(target, report) {
  const omitted = report.omitted || [];
  const filtered = report.filtered || [];
  if (omitted.length) {
    const details = el("details", { class: "details-block disclosure-card" }, [
      el("summary", { text: `Omitted by active backend filters (${omitted.length})` }),
    ]);
    details.appendChild(el("ul", { class: "evidence-list" }, omitted.map((item) => el("li", {
      text: `${item.title || "?"} @ ${item.company || "?"} (${item.tier || "Incomplete"}): ${item.reason || "filtered"}`,
    }))));
    target.appendChild(details);
  }
  if (filtered.length) {
    const details = el("details", { class: "details-block disclosure-card" }, [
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
  const tierKey = item.tier || "Incomplete";
  const card = el("article", { class: `opportunity-card opp-tier-${String(tierKey).toLowerCase()}` });
  const score = item.match_score;
  const scoreWidth = typeof score === "number" ? Math.max(4, Math.min(100, score)) : 0;
  card.appendChild(el("div", { class: "opp-header" }, [
    el("div", { class: "opp-title-block" }, [
      el("div", { class: "opp-title-line" }, [
        el("h3", { text: item.title || "Untitled role" }),
        tierBadge(item.tier, null),
      ]),
      el("p", { class: "opp-company" }, [
        icon("building", 14),
        el("span", { text: `${item.company || "Unknown company"}${item.location ? " · " + item.location : ""}${item.work_mode && item.work_mode !== "unknown" ? " · " + item.work_mode : ""}` }),
      ]),
    ]),
    el("div", { class: "opp-score-block" }, [
      el("div", { class: "opp-score-value", text: score !== null && score !== undefined ? String(score) : "—" }),
      el("div", { class: "opp-score-label", text: "Match score" }),
      el("progress", { class: `score-progress score-progress-${String(tierKey).toLowerCase()}`, attrs: { max: "100", value: String(scoreWidth), "aria-label": "Match score" } }),
    ]),
  ]));
  const metaLine = el("div", { class: "opp-meta-line" }, [
    el("span", { class: "meta-item" }, [icon("calendar", 14), el("span", { text: item.posted ? `Posted ${item.posted}` : "Posting date unknown" })]),
    el("span", { class: "meta-item" }, [icon("file", 14), el("span", { text: `JD: ${item.analysis_completeness || "missing"}` })]),
    freshnessPill(item.freshness),
    statusBadge(item.status || "Unknown"),
    el("span", { class: "pill pill-neutral", text: item.workflow_state || "Discovered" }),
  ]);
  if (item.source) {
    metaLine.appendChild(el("span", { class: "meta-item opp-source", attrs: { title: "Discovery source" } }, [
      icon("search", 14), el("span", { text: String(item.source) }),
    ]));
  }
  card.appendChild(metaLine);
  if (item.ranking_reason) card.appendChild(el("p", { class: "small muted opp-ranking-note", text: item.ranking_reason }));
  if (item.hard_constraint) card.appendChild(inlineAlert("A hard constraint or explicit exclusion applies to this role.", "warning"));
  card.appendChild(el("div", { class: "evidence-grid opp-evidence-grid" }, [
    el("div", { class: "evidence-block evidence-positive" }, [el("h4", { text: "Strong matching evidence" }), listBlock((item.strong_matching_qualifications || []).slice(0, 4))]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Transferable evidence" }), listBlock((item.transferable_experience || []).slice(0, 3))]),
    el("div", { class: "evidence-block evidence-warning" }, [el("h4", { text: "Mandatory gaps" }), listBlock((item.mandatory_requirement_gaps || []).slice(0, 4))]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Needs confirmation" }), listBlock((item.items_requiring_confirmation || []).slice(0, 3))]),
  ]));
  if (item.analysis_completeness === "missing") {
    card.appendChild(el("p", { class: "small opp-incomplete-note", text: "No job description was retrieved for this posting. Attach or paste the complete JD to evaluate it; it stays Incomplete rather than being treated as Tier C." }));
  }
  const actions = el("div", { class: "opp-actions" }, [
    button("Open opportunity", "button", () => {
      state.opportunityKey = key;
      renderMain("find-jobs");
    }, { icon: "arrow-right" }),
  ]);
  if (item.url) actions.appendChild(linkButton("Original posting", item.url, { newTab: true, icon: "external" }));
  card.appendChild(actions);
  return card;
}

function renderTrackerUpdateForm(record, statuses, onDone) {
  const row = record.tracker;
  const wrapper = el("div", { class: "tracker-edit" });
  wrapper.appendChild(el("div", { class: "tracker-edit-header" }, [
    el("h4", { text: "Update Excel tracker" }),
    el("span", { class: "small muted", text: "Existing row is matched by job ID, URL, or title." }),
  ]));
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
  }, { icon: "check", iconSize: 14 });
  wrapper.appendChild(el("div", { class: "tracker-edit-controls" }, [
    el("div", { class: "field field-compact" }, [el("label", { text: "Status" }), statusSelect]),
    el("div", { class: "field field-compact tracker-note-field" }, [el("label", { text: "Note (optional)" }), noteInput]),
    save,
  ]));
  return wrapper;
}

function renderApplicationRecord(record, statuses, onRefresh) {
  const card = el("article", { class: "application-card" });
  const mainRow = el("div", { class: "app-row" });
  const primary = el("div", { class: "app-cell app-primary" }, [
    el("h3", { text: record.title || "Untitled role" }),
    el("p", { class: "opp-company", text: `${record.company || "Unknown company"}${record.location ? " · " + record.location : ""}` }),
    record.source === "tracker"
      ? el("span", { class: "small muted", text: "Tracker record only" })
      : record.source === "workflow+tracker"
        ? el("span", { class: "small muted", text: "Workflow + tracker" })
        : el("span", { class: "small muted", text: "Workflow record" }),
  ]);
  const matchCell = el("div", { class: "app-cell app-match" }, [
    record.tier ? tierBadge(record.tier, null) : el("span", { class: "small muted", text: "No match tier" }),
    record.match_score !== null && record.match_score !== undefined
      ? el("span", { class: "score-inline", text: `Score ${record.match_score}` })
      : null,
  ]);
  const stageCell = el("div", { class: "app-cell app-stage" }, [
    record.workflow_state ? el("span", { class: "pill pill-primary", text: `Stage: ${record.workflow_state}` }) : null,
    record.tracker && record.tracker.status ? el("span", { class: "pill pill-neutral", text: `Tracker: ${record.tracker.status}` }) : null,
    !record.workflow_state && !(record.tracker && record.tracker.status) ? el("span", { class: "small muted", text: "No stage recorded" }) : null,
  ]);
  const detailsCell = el("div", { class: "app-cell app-details" });
  if (record.resume) {
    detailsCell.appendChild(el("p", { class: "small", text: `Resume: ${record.resume.reviewed ? "approved" : record.resume.prepared ? "generated, awaiting approval" : "not prepared"}` }));
  }
  if (record.questions) {
    detailsCell.appendChild(el("p", { class: "small", text: `Questions: ${record.questions.count} tracked${record.questions.unresolved ? `, ${record.questions.unresolved} need explicit confirmation` : ""}${record.questions.reviewed ? " · marked reviewed" : ""}` }));
  }
  if (record.submission && record.submission.submitted) {
    detailsCell.appendChild(el("p", { class: "small approval-note", text: `Submitted ${formatTimestamp(record.submitted_at)}` }));
  }
  if (record.follow_up_note) detailsCell.appendChild(el("p", { class: "small muted", text: `Follow-up note: ${record.follow_up_note}` }));
  const updatedCell = el("div", { class: "app-cell app-updated" }, [
    el("p", { class: "small", text: record.updated_at ? `Updated ${formatTimestamp(record.updated_at)}` : "Updated date unknown" }),
    record.follow_up_at ? el("p", { class: "small muted", text: `Follow-up ${formatTimestamp(record.follow_up_at)}` }) : null,
  ]);
  const actionsCell = el("div", { class: "app-cell app-actions" });
  if (record.workflow_key) {
    actionsCell.appendChild(button("Open application workspace", "button button-secondary button-small", () => {
      state.opportunityKey = record.workflow_key;
      renderMain("find-jobs");
    }, { icon: "arrow-right", iconSize: 14 }));
  }
  mainRow.append(primary, matchCell, stageCell, detailsCell, updatedCell, actionsCell);
  card.appendChild(mainRow);
  const detailPanel = el("div", { class: "app-detail-panel" });
  if (record.tracker) detailPanel.appendChild(renderTrackerUpdateForm(record, statuses, onRefresh));
  if (record.history && record.history.length) {
    const details = el("details", { class: "details-block app-history" }, [el("summary", { text: `Workflow history (${record.history.length})` })]);
    details.appendChild(el("ul", { class: "history-list" }, record.history.map((event) => el("li", {
      text: `${formatTimestamp(event.at)} — ${event.stage}${event.note ? " (" + event.note + ")" : ""}`,
    }))));
    detailPanel.appendChild(details);
  }
  if (detailPanel.childNodes.length) card.appendChild(detailPanel);
  return card;
}

/* ---------------------------------------------------------------- opportunity workspace */

async function renderOpportunityWorkspacePage(content, key) {
  clear(content);
  content.appendChild(pageHeader(
    "Opportunity workspace",
    "Review match evidence, tailor your resume, resolve questions, and prepare a manual submission.",
    [button("Back to opportunities", "button button-secondary", () => {
      state.opportunityKey = null;
      renderMain("find-jobs");
    }, { icon: "arrow-left" })],
  ));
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
  if (isSubmissionLocked(detail)) {
    hints.push("Application submitted by you. Submitted records are locked; only follow-up notes and tracker sync remain available.");
    return hints;
  }
  if (detail.jd_completeness === "missing") {
    hints.push("Attach or paste the complete job description so the role can be evaluated.");
  } else if (match.analysis_completeness !== "complete") {
    hints.push("The job description analysis is partial; review extracted requirements or attach a more complete JD.");
  }
  if (!resume.prepared) hints.push("Create the tailoring brief and configuration, then generate tailored documents.");
  else if (!resume.reviewed) hints.push("Review the generated documents below and explicitly approve or reject the tailored resume.");
  if (!detail.questions_reviewed) hints.push("Review application questions and mark them reviewed once resolved.");
  const confirmations = detail.legal_confirmations || {};
  const pendingLegal = (match.constraint_evaluations || []).filter((item) => {
    const record = confirmations[item.category];
    return item.status === "needs_confirmation" && !(record && record.confirmed !== false);
  });
  if (pendingLegal.length) hints.push("Confirm any legal/eligibility constraints for this application; eligibility is never inferred.");
  if (resume.reviewed && detail.questions_reviewed && !submission.approved) {
    hints.push("Check submission readiness, then explicitly approve submission for manual submission.");
  }
  if (submission.approved && !submission.submitted) hints.push("Submit manually in your visible browser, then record the submission here.");
  if (submission.submitted) hints.push("Application submitted by you. Record follow-up notes as things progress.");
  return hints;
}

function renderStageRibbon(detail) {
  const reached = new Set((detail.history || []).map((event) => event.stage).filter(Boolean));
  const current = detail.workflow_state || "Discovered";
  reached.add(current);
  return el("ol", { class: "stage-ribbon", attrs: { "aria-label": "Application workflow stages" } },
    WORKFLOW_STAGE_ORDER.map((stage, index) => {
      const isCurrent = stage === current;
      const isDone = reached.has(stage) && !isCurrent;
      const cls = isCurrent ? "stage-step stage-current" : isDone ? "stage-step stage-done" : "stage-step";
      return el("li", { class: cls, attrs: isCurrent ? { "aria-current": "step" } : {} }, [
        el("span", { class: "stage-dot", text: isDone ? "✓" : String(index + 1) }),
        el("span", { class: "stage-label", text: stage }),
      ]);
    }));
}

function renderWorkspaceDetail(mount, detail, reload) {
  const base = `/api/opportunities/${encodeURIComponent(detail.workflow_key)}`;
  const job = detail.job || {};
  const match = detail.match || {};
  const resume = detail.resume || {};
  const submission = detail.submission || {};
  const score = match.match_score;
  const tierKey = String(match.tier || "Incomplete").toLowerCase();

  const headerCard = el("section", { class: "card workspace-header-card" });
  const headerTop = el("div", { class: "workspace-header-top" });
  const headerLeft = el("div", { class: "workspace-title-block" }, [
    el("div", { class: "workspace-title-line" }, [
      el("h2", { text: job.title || "Untitled role" }),
      tierBadge(match.tier, match.tier_label),
    ]),
    el("p", { class: "opp-company" }, [
      icon("building", 15),
      el("span", { text: `${job.company || "Unknown company"}${job.location ? " · " + job.location : ""}${job.work_mode && job.work_mode !== "unknown" ? " · " + job.work_mode : ""}` }),
    ]),
    el("div", { class: "meta-row" }, [
      el("span", { class: "pill pill-neutral", text: `Workflow: ${detail.workflow_state || "Discovered"}` }),
      el("span", { class: `pill ${detail.jd_completeness === "complete" ? "pill-ready" : detail.jd_completeness === "partial" ? "pill-review" : "pill-missing"}`, text: `JD: ${detail.jd_completeness || "missing"}` }),
      freshnessPill(detail.freshness),
      job.posted ? el("span", { class: "meta-item" }, [icon("calendar", 14), el("span", { text: `Posted ${job.posted}` })]) : null,
      job.source ? el("span", { text: `Source: ${job.source}` }) : null,
      job.job_id ? el("span", { text: `Job ID: ${job.job_id}` }) : null,
    ]),
  ]);
  const scoreBox = el("div", { class: "workspace-score-box" }, [
    el("div", { class: "workspace-score-row" }, [
      el("span", { class: "workspace-score-value", text: score !== null && score !== undefined ? String(score) : "—" }),
      el("div", {}, [
        el("div", { class: "workspace-score-label", text: "Match score" }),
        statusBadge(match.status || "Unknown"),
      ]),
    ]),
    el("progress", { class: `score-progress score-progress-${tierKey}`, attrs: { max: "100", value: String(typeof score === "number" ? Math.max(4, Math.min(100, score)) : 0), "aria-label": "Match score" } }),
  ]);
  headerTop.append(headerLeft, scoreBox);
  headerCard.appendChild(headerTop);
  const locked = isSubmissionLocked(detail);
  const headerActions = el("div", { class: "row workspace-actions" });
  if (detail.selected) headerActions.appendChild(el("span", { class: "small muted saved-note" }, [icon("check", 14), el("span", { text: "Saved to this job workspace." })]));
  else if (!locked) {
    headerActions.appendChild(button("Save to job workspace", "button button-secondary button-small", async () => {
      try {
        await api("POST", `${base}/select`, {});
        showToast("Opportunity saved to its job folder.", "success");
        reload();
      } catch (error) {
        showToast(errorMessage(error), "error");
      }
    }, { icon: "plus", iconSize: 14 }));
  }
  if (job.url) headerActions.appendChild(linkButton("Open original posting", job.url, { newTab: true, icon: "external" }));
  headerCard.appendChild(headerActions);
  if (match.hard_constraint) headerCard.appendChild(inlineAlert("A hard constraint or explicit exclusion applies. It is recorded honestly as Tier C and blocks submission.", "warning"));
  mount.appendChild(headerCard);

  const workflowCard = el("section", { class: "card" });
  workflowCard.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("clipboard", 18)),
      el("div", {}, [el("h2", { text: "Application workflow" })]),
    ]),
    el("span", { class: "pill pill-primary", text: detail.workflow_state || "Discovered" }),
  ]));
  workflowCard.appendChild(renderStageRibbon(detail));
  const hints = workspaceNextHints(detail);
  if (hints.length) {
    workflowCard.appendChild(el("div", { class: "next-actions-panel" }, [
      el("h3", { text: "Suggested next actions" }),
      el("ol", { class: "next-steps-list" }, hints.map((hint) => el("li", { text: hint }))),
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
  workflowCard.appendChild(el("p", { class: "small muted approval-reminder", text: "Human approval is required before any submission recording; Job Agent never submits an application automatically." }));
  mount.appendChild(workflowCard);

  // Job description section
  const jdCard = el("section", { class: "card" });
  const jdLabel = detail.jd_completeness === "complete" ? "Complete JD" : detail.jd_completeness === "partial" ? "Partial JD — analysis incomplete" : "JD missing — not evaluated";
  const jdPill = detail.jd_completeness === "complete" ? "pill-ready" : detail.jd_completeness === "partial" ? "pill-review" : "pill-missing";
  jdCard.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("file", 18)),
      el("div", {}, [el("h2", { text: "Job description" })]),
    ]),
    el("span", { class: `pill ${jdPill}`, text: jdLabel }),
  ]));
  if (detail.jd_completeness === "missing") {
    jdCard.appendChild(inlineAlert("No complete job description was retrieved. This opportunity stays Incomplete (not Tier C) until you attach or paste the JD.", "warning"));
  } else if (detail.jd_completeness === "partial") {
    jdCard.appendChild(inlineAlert("Only a partial or incomplete job description was analyzed. Review the extracted requirements; attaching a complete JD re-evaluates the role.", "warning"));
  }
  if (detail.jd_available && detail.jd_meta && detail.jd_meta.source) {
    const meta = detail.jd_meta;
    const parts = [`JD source: ${meta.source === "manual" ? "manually attached" : meta.source}`];
    if (meta.filename) parts.push(meta.filename);
    if (meta.updated_at) parts.push(`updated ${formatTimestamp(meta.updated_at)}`);
    if (meta.chars) parts.push(`${Number(meta.chars).toLocaleString()} characters`);
    if (meta.changed_after_submission) parts.push("updated after submission");
    jdCard.appendChild(el("p", { class: "small muted jd-meta-line", text: parts.join(" · ") }));
  }
  if (detail.resume && detail.resume.invalidated_reason) {
    jdCard.appendChild(inlineAlert(`Previous resume review was invalidated because ${detail.resume.invalidated_reason}. Regenerate the tailored documents and approve them again.`, "warning"));
  }
  const postSubmissionChanges = Array.isArray(detail.post_submission_changes) ? detail.post_submission_changes : [];
  if (postSubmissionChanges.length) {
    const latestChange = postSubmissionChanges[postSubmissionChanges.length - 1];
    jdCard.appendChild(inlineAlert(`Post-submission change detected on ${formatTimestamp(latestChange.detected_at)} (${(latestChange.changed_fields || []).join(", ") || "posting update"}). The submitted job/JD snapshot was preserved for history; review the incoming change separately.`, "warning"));
    if (latestChange.incoming_jd_text) {
      jdCard.appendChild(el("details", { class: "details-block jd-text" }, [
        el("summary", { text: `Incoming post-submission job description (${String(latestChange.incoming_jd_text || "").length.toLocaleString()} characters, review only)` }),
        el("pre", { text: latestChange.incoming_jd_text || "" }),
      ]));
    }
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
  if (locked) {
    jdCard.appendChild(inlineAlert("This application is already submitted; the submitted job description and snapshot are locked. New posting/JD changes are flagged for review without overwriting the snapshot.", "warning"));
  } else {
    const jdForm = el("details", { class: "details-block", attrs: detail.jd_available ? {} : { open: true } });
    jdForm.appendChild(el("summary", { text: detail.jd_available ? "Replace or attach a complete job description" : "Attach or paste a complete job description" }));
    jdForm.appendChild(el("div", { class: "field" }, [el("label", { text: "Paste job description" }), jdTextarea]));
    jdForm.appendChild(el("div", { class: "field" }, [el("label", { text: "Or attach a file (PDF, DOCX, TXT, MD)" }), jdFile]));
    jdForm.appendChild(el("div", { class: "row" }, [attachButton]));
    jdForm.appendChild(el("p", { class: "small muted", text: "The original source URL and metadata are preserved. A failed attach leaves the existing opportunity and job description unchanged." }));
    jdForm.appendChild(jdErrorMount);
    jdCard.appendChild(jdForm);
  }
  mount.appendChild(jdCard);

  // Match evidence section
  const matchCard = el("section", { class: "card" });
  matchCard.appendChild(el("div", { class: "card-heading" }, [
    el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("check", 18)),
    el("div", {}, [
      el("h2", { text: "Match analysis" }),
      el("p", { class: "card-subtitle", text: "Scores, tiers, and evidence classifications come only from the existing matching service using your confirmed profile and approved Answer Bank answers. Unconfirmed resume review data is never used. Missing evidence is not proof of lack." }),
    ]),
  ]));
  if (detail.profile && detail.profile.unconfirmed_resume_review) {
    matchCard.appendChild(inlineAlert("A resume extraction is waiting for confirmation; it is not included in matching evidence until you confirm it.", "warning"));
  }
  if (match.explanation) matchCard.appendChild(el("p", { class: "explanation explanation-panel", text: match.explanation }));
  const breakdown = match.score_breakdown || {};
  const scoreParts = [];
  if (breakdown.required_coverage !== null && breakdown.required_coverage !== undefined) scoreParts.push(`Required coverage ${Math.round(breakdown.required_coverage * 100)}%`);
  if (breakdown.preferred_coverage !== null && breakdown.preferred_coverage !== undefined) scoreParts.push(`Preferred coverage ${Math.round(breakdown.preferred_coverage * 100)}%`);
  if (breakdown.preference_penalty) scoreParts.push(`Preference penalty −${breakdown.preference_penalty}`);
  if (breakdown.final_score !== null && breakdown.final_score !== undefined) scoreParts.push(`Final score ${breakdown.final_score}`);
  if (scoreParts.length) matchCard.appendChild(el("p", { class: "score-summary", text: scoreParts.join(" · ") }));
  const evidenceBlock = (title, items, emptyText, variant) => el("div", { class: "evidence-block" + (variant ? " " + variant : "") }, [el("h4", { text: title }), listBlock(items, emptyText)]);
  matchCard.appendChild(el("div", { class: "evidence-grid match-evidence-grid" }, [
    evidenceBlock("Strong matching qualifications (direct evidence)", match.strong_matching_qualifications, "None identified.", "evidence-positive"),
    evidenceBlock("Transferable experience", match.transferable_experience),
    evidenceBlock("Partially matching qualifications", match.partially_matching_qualifications),
    evidenceBlock("Missing qualifications", match.missing_qualifications),
    evidenceBlock("Mandatory requirement gaps", match.mandatory_requirement_gaps, "None identified.", "evidence-warning"),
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
  const currentJdFingerprint = (detail.jd_meta && detail.jd_meta.fingerprint) || "";
  if (constraints.length) {
    matchCard.appendChild(el("h3", { text: "Legal, immigration, and eligibility constraints" }));
    matchCard.appendChild(el("p", { class: "small muted", text: "These statements are never inferred. A needs-confirmation item requires your explicit per-application confirmation; a hard block prevents submission." }));
    for (const item of constraints) {
      const confirmationRecord = legalConfirmations[item.category];
      const confirmed = confirmationRecord && confirmationRecord.confirmed === true && currentJdFingerprint && confirmationRecord.jd_fingerprint === currentJdFingerprint ? confirmationRecord : null;
      const staleConfirmation = Boolean(confirmationRecord && confirmationRecord.confirmed === true && !confirmed);
      const statusText = item.status === "hard_block" ? "Hard block" : item.status === "satisfied" ? "Satisfied by profile" : "Needs confirmation";
      const statusClass = item.status === "hard_block" ? "pill-invalid" : item.status === "satisfied" ? "pill-ready" : "pill-review";
      const row = el("div", { class: "constraint-row" }, [
        el("div", { class: "constraint-copy" }, [
          el("strong", { text: `${item.category || "constraint"} (${item.section || "required"})` }),
          el("p", { class: "small", text: item.requirement || "" }),
          el("p", { class: "small muted", text: item.reason || "" }),
          staleConfirmation ? el("p", { class: "small muted", text: "Previous confirmation was invalidated because the job description changed." }) : null,
        ]),
        el("div", { class: "row" }, [
          el("span", { class: `pill ${statusClass}`, text: statusText }),
          item.status === "needs_confirmation" && !confirmed && !locked ? button("Confirm for this application", "button button-secondary button-small", async () => {
            const allowed = await confirmAction({
              title: "Confirm eligibility for this application",
              message: `Confirm this legal/eligibility statement for this application only?\n\n${item.requirement || item.category}\n\nJob Agent records your explicit confirmation; it never infers eligibility.`,
              confirmLabel: "Confirm for this application",
            });
            if (!allowed) return;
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
  const locked = isSubmissionLocked(detail);
  const section = el("section", { class: "card" });
  const statusText = resume.reviewed ? "approved" : resume.prepared ? "needs_review" : resume.prepared === false ? "Missing" : "Missing";
  section.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("file", 18)),
      el("div", {}, [
        el("h2", { text: "Resume tailoring" }),
        el("p", { class: "card-subtitle", text: "Tailoring uses only verified evidence from your confirmed profile and approved answers. Your master resume is never overwritten; generated PDFs stay inside your profile folders." }),
      ]),
    ]),
    statusBadge(statusText),
  ]));
  if (locked) section.appendChild(inlineAlert("This application is already submitted; tailoring briefs, configuration, and resume approvals are read-only.", "warning"));
  if (resume.last_error) section.appendChild(inlineAlert(`Last generation error: ${resume.last_error}`, "error"));
  if (resume.rejected_at) {
    section.appendChild(el("p", { class: "small", text: `Generated version returned to editing on ${formatTimestamp(resume.rejected_at)}${resume.reject_note ? " — " + resume.reject_note : ""}.` }));
  }
  const errorMount = el("div");
  if (detail.jd_completeness === "missing") {
    section.appendChild(inlineAlert("Attach a complete job description before tailoring: a tailoring brief and match focus cannot be created without it.", "warning"));
  }
  if (!brief) {
    if (locked) {
      section.appendChild(el("p", { class: "small muted", text: "No tailoring brief is available for this submitted application." }));
      return section;
    }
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
  briefDetails.appendChild(el("div", { class: "evidence-grid brief-evidence-grid" }, [
    el("div", { class: "evidence-block" }, [el("h4", { text: "Emphasize (verified)" }), listBlock((recommendations.emphasize || []).map((item) => `${item.item} — ${item.basis}`), "No direct matches identified.")]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Transferable (label clearly)" }), listBlock((recommendations.transferable || []).map((item) => `${item.item} — ${item.basis}`), "No transferable evidence identified.")]),
    el("div", { class: "evidence-block" }, [el("h4", { text: "Do not add (no verified evidence)" }), listBlock((recommendations.do_not_add || []).map((item) => item.item), "No unsupported gaps identified.")]),
  ]));
  const evidenceRoles = Array.isArray(evidence.experience) ? evidence.experience : [];
  const nestedProjectCount = evidenceRoles.reduce(
    (total, role) => total + (Array.isArray(role.projects) ? role.projects.length : 0), 0);
  briefDetails.appendChild(el("p", {
    class: "small muted",
    text: `Verified evidence: ${(evidence.skills || []).length} skill(s), ${(evidence.titles || []).length} title(s), ${(evidence.employers || []).length} employer(s), ${evidenceRoles.length} experience role(s), ${nestedProjectCount} role project(s), ${(evidence.education || []).length} education item(s), ${(evidence.certifications || []).length} certification(s), ${(evidence.projects || []).length} standalone project(s).`,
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
    summary: "", skills: [], project_order: [], experience_project_order: [], cover_paras: [],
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
  const experienceProjectKeys = Array.isArray(tailoring.experience_project_keys) ? tailoring.experience_project_keys : [];
  const experienceProjectInput = el("input", { type: "text", value: Array.isArray(working.experience_project_order) ? working.experience_project_order.join(", ") : "", attrs: { placeholder: experienceProjectKeys.length ? experienceProjectKeys.join(", ") : "Comma-separated nested project names (optional)", "aria-label": "Experience project order" } });
  const coverParas = el("textarea", { value: Array.isArray(working.cover_paras) ? working.cover_paras.join("\n") : "", attrs: { placeholder: "One cover letter paragraph per line, using only verified experience", "aria-label": "Cover letter paragraphs" } });
  const coverCompany = el("input", { type: "text", value: working.cover_company || "", attrs: { placeholder: "Cover letter company", "aria-label": "Cover letter company" } });
  const coverAddr = el("input", { type: "text", value: working.cover_addr || "", attrs: { placeholder: "Cover letter address or location", "aria-label": "Cover letter address" } });
  formCard.appendChild(el("div", { class: "field" }, [el("label", { text: "Professional summary" }), summaryInput]));
  formCard.appendChild(el("div", { class: "field" }, [el("label", { text: "Skills groups" }), skillsMount]));
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Project order (optional)" }), projectInput,
    el("span", { class: "hint", text: projectKeys.length ? `Available legacy project keys: ${projectKeys.join(", ")}. This remains separate from confirmed-profile role projects.` : "No project keys were found in tailoring-base.json." }),
  ]));
  formCard.appendChild(el("div", { class: "field" }, [
    el("label", { text: "Experience project order (optional)" }), experienceProjectInput,
    el("span", { class: "hint", text: experienceProjectKeys.length ? `Available verified role projects: ${experienceProjectKeys.join(", ")}. Listing exact project names (case-insensitive) acts as a global allowlist that selects and orders them under their own employment role; role details always stay. Unknown names are rejected. Omitting uses JD-relevance ordering for all confirmed role projects.` : evidenceRoles.length ? "Confirmed profile employment roles are rendered as Professional Experience without nested project sub-blocks. Legacy tailoring-base experience HTML is used only when no confirmed employment records exist." : "No confirmed profile experience or nested role projects were found; legacy tailoring-base experience HTML is used when present." }),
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
      experience_project_order: experienceProjectInput.value.split(",").map((item) => item.trim()).filter(Boolean),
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
  if (!locked) {
    formCard.appendChild(el("div", { class: "row" }, [saveButton, generateButton]));
    section.appendChild(formCard);
    section.appendChild(errorMount);
  }

  // Generated documents and explicit approval
  const docsMount = el("div", { class: "sub-section" });
  docsMount.appendChild(el("h3", { text: "Generated documents" }));
  const docs = detail.documents || [];
  if (!docs.length) {
    docsMount.appendChild(el("p", { class: "small muted", text: resume.prepared ? "No generated PDF files are currently available on disk for this application." : "No tailored documents generated yet." }));
  } else {
    docsMount.appendChild(el("ul", { class: "doc-list" }, docs.map((doc) => el("li", { class: "doc-row doc-card" }, [
      el("span", { class: "doc-icon", attrs: { "aria-hidden": "true" } }, icon(doc.kind === "Cover letter" ? "message" : "file", 18)),
      el("span", { class: "doc-copy" }, [
        el("strong", { text: doc.name }),
        el("span", { class: "small muted", text: `${doc.kind}${doc.size_bytes ? " · " + Math.max(1, Math.round(doc.size_bytes / 1024)) + " KB" : ""}` }),
      ]),
      el("span", { class: "row doc-actions" }, [
        linkButton("Preview", doc.preview_url, { newTab: true, icon: "eye" }),
        linkButton("Download", doc.download_url, { download: doc.name, icon: "download" }),
      ]),
    ]))));
  }
  if (resume.prepared) {
    docsMount.appendChild(el("p", { class: "small", text: resume.reviewed ? `Approved for this application${resume.reviewed_at ? " on " + formatTimestamp(resume.reviewed_at) : ""}.` : "Waiting for your explicit review and approval. Approval is never automatic." }));
    if (!locked) {
      const approveButton = button(resume.reviewed ? "Approved" : "Approve tailored resume", "button button-small", async () => {
        if (resume.reviewed) return;
        const allowed = await confirmAction({
          title: "Approve tailored resume",
          message: `Approve the tailored resume for ${detail.job.title || "this role"} at ${detail.job.company || "this company"}?\n\nThis marks the generated documents reviewed for this application only. It does not submit an application and never changes your master resume.`,
          confirmLabel: "Approve resume",
        });
        if (!allowed) return;
        try {
          await api("POST", `${base}/tailoring/approve`, { approve: true });
          showToast("Tailored resume approved for this application.", "success");
          reload();
        } catch (error) {
          errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
        }
      }, { disabled: Boolean(resume.reviewed) });
      const rejectButton = button(resume.reviewed ? "Return to editing" : "Reject generated version", "button button-secondary button-small", async () => {
        const allowed = await confirmAction({
          title: "Reject generated version",
          message: "Reject this generated version and return to editing? Your brief and configuration are kept; generated files are not deleted automatically.",
          confirmLabel: "Reject version",
          tone: "danger",
        });
        if (!allowed) return;
        try {
          await api("POST", `${base}/tailoring/reject`, {});
          showToast("Generated version rejected; returned to editing.", "success");
          reload();
        } catch (error) {
          errorMount.appendChild(inlineAlert(errorMessage(error), "error"));
        }
      });
      docsMount.appendChild(el("div", { class: "row approval-actions" }, [approveButton, rejectButton]));
    }
  }
  section.appendChild(docsMount);
  return section;
}

function buildQuestionsSection(detail, base, reload) {
  const locked = isSubmissionLocked(detail);
  const section = el("section", { class: "card" });
  section.appendChild(el("div", { class: "row-between" }, [
    el("div", { class: "card-heading" }, [
      el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("message", 18)),
      el("div", {}, [
        el("h2", { text: "Application questions & Answer Bank" }),
        el("p", { class: "card-subtitle", text: "Answers entered here are saved for this application only in the job workspace and never automatically create or change global Answer Bank entries. Approved, sufficiently relevant Answer Bank answers are shown as read-only suggestions. Restricted questions require explicit per-application confirmation or approval and remain scoped to this application." }),
      ]),
    ]),
    statusBadge(detail.questions_reviewed ? "Ready" : "Needs review"),
  ]));
  if (locked) section.appendChild(inlineAlert("This application is already submitted; question confirmations and Answer Bank actions are locked.", "warning"));
  const messageMount = el("div");
  section.appendChild(messageMount);
  const questions = Array.isArray(detail.questions) ? detail.questions : [];
  if (!questions.length) {
    section.appendChild(el("p", { class: "small muted", text: locked ? "No application questions were tracked for this submitted application." : "No application questions are tracked yet. Add a question and check the Answer Bank." }));
  }
  for (const record of questions) {
    section.appendChild(renderQuestionRecord(record, detail, base, reload, messageMount, locked));
  }
  const reviewNotice = state.reviewSuggestion;
  if (reviewNotice
      && String(reviewNotice.workflowKey || "") === String(detail.workflow_key || "")) {
    const notice = el("div", {
      class: "sub-section answer-bank-review-notice",
      dataset: { reviewNotice: "true" },
    });
    notice.appendChild(el("h3", { text: "Answer Bank review result" }));
    notice.appendChild(el("p", {
      class: "small",
      text: `Existing application answer preserved for "${reviewNotice.question}": ${reviewNotice.existingAnswer || "(none)"} (${reviewNotice.existingStatus || "needs_review"}).`,
    }));
    if (reviewNotice.suggestion) {
      const suggestion = reviewNotice.suggestion;
      notice.appendChild(inlineAlert(
        `Read-only Answer Bank suggestion (not applied): ${suggestion.answer || ""} (${suggestion.status || "unknown"}${suggestion.score !== undefined ? ", relevance " + suggestion.score : ""}). Applying it requires explicit save/confirmation for this application.`,
        "info"
      ));
    } else {
      notice.appendChild(el("p", {
        class: "small muted",
        text: "No Answer Bank suggestion is available for this question.",
      }));
    }
    section.appendChild(notice);
  }
  if (locked) return section;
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
      const suggestion = result.suggestion || result.answer_bank_suggestion || null;
      if (result.application_answer_present) {
        state.reviewSuggestion = {
          workflowKey: detail.workflow_key || "",
          question: result.question || question,
          existingAnswer: result.proposed_answer || "",
          existingStatus: result.status || "",
          suggestion: (suggestion && suggestion.available) ? suggestion : null,
        };
        showToast(
          suggestion && suggestion.available
            ? "Existing application answer preserved; read-only Answer Bank suggestion shown separately."
            : "Existing application answer preserved; no Answer Bank suggestion available.",
          "success"
        );
      } else {
        state.reviewSuggestion = null;
        const notes = {
          approved: "Approved relevant answer found - review it and confirm for this application.",
          restricted: "Restricted/legal question: requires explicit per-application confirmation.",
          needs_confirmation: "Answer Bank candidate is not approved or has low relevance; provide or confirm an answer.",
          new_question: "No suitable Answer Bank answer; enter your answer.",
        };
        showToast(notes[result.status] || "Question saved for review.", "success");
      }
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
    const allowed = await confirmAction({
      title: "Mark application questions reviewed",
      message: "Confirm that you reviewed all application questions and resolved any needing explicit confirmation?",
      confirmLabel: "Mark reviewed",
    });
    if (!allowed) return;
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

function renderQuestionRecord(record, detail, base, reload, messageMount, locked) {
  const question = record.question || "";
  const restricted = Boolean(record.sensitive || record.status === "restricted");
  const currentJdFingerprint = (detail.jd_meta && detail.jd_meta.fingerprint) || "";
  const matchesCurrentJd = Boolean(currentJdFingerprint && record.jd_fingerprint === currentJdFingerprint);
  const confirmed = Boolean(record.confirmed_for_job || record.status === "confirmed_for_job") && matchesCurrentJd;
  const staleConfirmation = Boolean((record.confirmed_for_job || record.status === "confirmed_for_job") && !confirmed);
  const proposedAnswerText = typeof record.proposed_answer === "string" ? record.proposed_answer : "";
  const legacyAnswerText = typeof record.answer === "string" ? record.answer : "";
  const answerText = proposedAnswerText.trim() ? proposedAnswerText : legacyAnswerText;
  const card = el("article", { class: `answer-card question-card question-status-${record.status || "needs_review"}` });
  card.appendChild(el("div", { class: "row-between question-card-head" }, [
    el("div", { class: "answer-question", text: question }),
    statusBadge(record.status === "confirmed_for_job" ? "approved" : record.status || "needs_review"),
  ]));
  const source = record.source || {};
  let sourceText = "No Answer Bank match";
  if (source.type === "answer_bank") {
    const sourceLabel = source.source_type === "profile_backed" ? "Profile-backed fact" : "Answer Bank";
    sourceText = `${sourceLabel}: "${source.question || ""}" (${source.status || "unknown"}${source.score !== undefined ? ", relevance " + source.score : ""})`;
  } else if (source.type === "user") {
    sourceText = "Your answer (this application only)";
  } else if (source.type === "per_use_confirmation") {
    sourceText = "Explicit per-use confirmation for this application";
  }
  card.appendChild(el("p", { class: "small muted", text: sourceText }));
  if (record.reason) card.appendChild(el("p", { class: "small", text: record.reason }));
  if (restricted) {
    card.appendChild(el("p", { class: "small warning-text", text: "Legal/immigration/sponsorship question: restricted - requires explicit per-application confirmation or approval; an application-only answer is never automatically reused globally." }));
  }
  if (record.auto_reusable) {
    card.appendChild(el("p", { class: "small", text: "Approved global source suggestion: matched under the existing Answer Bank policy." }));
  } else if (record.requires_user_confirmation && !confirmed) {
    card.appendChild(el("p", { class: "small", text: "Requires your explicit confirmation before use." }));
  }
  if (staleConfirmation) {
    card.appendChild(el("p", { class: "small warning-text", text: "Previous confirmation is no longer valid for the current job description." }));
  }
  if (answerText && confirmed) card.appendChild(el("div", { class: "answer-value", text: answerText }));
  if (!confirmed && locked) {
    card.appendChild(el("p", { class: "small muted", text: "Question changes are locked after submission." }));
  } else if (!confirmed) {
    const textarea = el("textarea", { value: answerText, attrs: { placeholder: "Type your answer for this application…", "aria-label": `Answer for: ${question}` } });
    card.appendChild(textarea);
    const actionMount = el("div");
    async function call(path, payload, successMessage) {
      clear(actionMount);
      try {
        await api("POST", `${base}/questions/${path}`, payload);
        if (state.reviewSuggestion
            && state.reviewSuggestion.question === question
            && String(state.reviewSuggestion.workflowKey || "") === String(detail.workflow_key || "")) {
          state.reviewSuggestion = null;
        }
        showToast(successMessage, "success");
        reload();
      } catch (error) {
        actionMount.appendChild(inlineAlert(errorMessage(error), "error"));
      }
    }
    const buttons = [];
    buttons.push(button("Save answer for this application", "button button-secondary button-small", () => {
      const value = textarea.value.trim();
      if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
      call("answer", { question, answer: value }, restricted ? "Answer saved for this application only as restricted (requires per-use confirmation)." : "Answer saved for this application only as needs review. Confirm it for this application before use.");
    }));
    if (restricted) {
      buttons.push(button("Confirm for this application only", "button button-small", async () => {
        const value = textarea.value.trim();
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        const allowed = await confirmAction({
          title: "Confirm restricted answer",
          message: `Confirm this restricted/legal answer for this application only?\n\n${question}\n\n${value}\n\nThis confirmation applies only to this application; the answer is never automatically reused globally.`,
          confirmLabel: "Confirm for this application",
        });
        if (!allowed) return;
        call("confirm", { question, approve: true, answer: value }, "Answer confirmed for this application only (Answer Bank status remains restricted).");
      }));
    } else if (record.status === "needs_review") {
      buttons.push(button("Approve answer for this application", "button button-small", async () => {
        const value = textarea.value.trim() || answerText;
        const allowed = await confirmAction({
          title: "Approve answer for this application",
          message: `Approve this answer for this application only?\n\n${question}\n\n${value}\n\nThe global Answer Bank is not changed.`,
          confirmLabel: "Approve answer",
        });
        if (!allowed) return;
        call("approve", { question, approve: true }, "Answer approved for this application only.");
      }));
    } else if (record.status === "approved") {
      buttons.push(button("Use this approved answer for this application", "button button-small", () => {
        const value = textarea.value.trim() || answerText;
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        call("confirm", { question, approve: true, answer: value }, "Approved answer confirmed for this application.");
      }));
    } else {
      buttons.push(button("Confirm this answer for this application", "button button-small", async () => {
        const value = textarea.value.trim();
        if (!value) { clear(actionMount); actionMount.appendChild(inlineAlert("Enter an answer first.", "error")); return; }
        const allowed = await confirmAction({
          title: "Confirm answer for this application",
          message: `Confirm this answer for this application?\n\n${question}\n\n${value}`,
          confirmLabel: "Confirm answer",
        });
        if (!allowed) return;
        call("confirm", { question, approve: true, answer: value }, "Answer confirmed for this application.");
      }));
    }
    card.appendChild(el("div", { class: "row" }, buttons));
    card.appendChild(actionMount);
  } else {
    card.appendChild(el("p", { class: "small approval-note", text: record.status === "approved" ? "Approved for this application only." : "Confirmed for this application only." }));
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
  const locked = isSubmissionLocked(detail);
  section.appendChild(el("div", { class: "card-heading" }, [
    el("span", { class: "card-heading-icon", attrs: { "aria-hidden": "true" } }, icon("send", 18)),
    el("div", {}, [
      el("h2", { text: "Submission & human approval" }),
      el("p", { class: "card-subtitle", text: "Job Agent never submits an application automatically and never bypasses CAPTCHA or application safeguards. You submit manually in your visible browser, then record the submission here." }),
    ]),
  ]));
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
        const allowed = await confirmAction({
          title: "Retry tracker sync",
          message: "Retry syncing this recorded submission into the Excel tracker? Duplicate rows are avoided.",
          confirmLabel: "Retry sync",
        });
        if (!allowed) return;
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
    if (data.ready_for_submission && !data.human_approved && !locked) {
      card.appendChild(el("div", { class: "row" }, [
        button("Approve submission (I will submit manually)", "button", async () => {
          const allowed = await confirmAction({
            title: "Approve manual submission",
            message: `Approve submission for ${detail.job.title || "this role"} at ${detail.job.company || "this company"}?\n\nThis records your approval to proceed with manual submission only. Job Agent does not submit applications automatically.`,
            confirmLabel: "Approve submission",
          });
          if (!allowed) return;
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
    if (data.human_approved && !submission.submitted && !locked) {
      const instructions = el("div", { class: "sub-section" }, [
        el("p", { class: "small", text: "Next: open the application page in your visible browser, complete and submit the application yourself (including any CAPTCHA or portal steps). Job Agent never clicks final submit." }),
      ]);
      if (detail.job && detail.job.url) instructions.appendChild(linkButton("Open application page", detail.job.url, { newTab: true }));
      instructions.appendChild(el("div", { class: "field" }, [el("label", { text: "Submission note (optional)" }), noteInput]));
      instructions.appendChild(el("div", { class: "row" }, [
        button("I submitted this application myself — record it", "button", async () => {
          const today = new Date().toISOString().slice(0, 10);
          const message = `Record that you submitted ${detail.job.title || "this role"} at ${detail.job.company || "this company"} yourself?\n\nThis will:\n- mark the workflow stage as "Submitted by user"\n- record your confirmed submission date (${today})\n- add or update one row in the Excel tracker (duplicate rows are avoided)\n\nOnly continue if you actually submitted the application in your browser.`;
          const allowed = await confirmAction({
            title: "Record your submission",
            message,
            confirmLabel: "Record submission",
          });
          if (!allowed) return;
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
