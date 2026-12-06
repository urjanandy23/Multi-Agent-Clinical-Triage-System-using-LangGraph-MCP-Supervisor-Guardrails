

// The conversation id lives for this browser tab only (sessionStorage)
// and is reused for every message until "New conversation" is clicked.
const THREAD_STORAGE_KEY = "clinical_thread_id";

// Older versions kept the id in localStorage; drop that copy.
localStorage.removeItem(THREAD_STORAGE_KEY);

let currentThreadId = sessionStorage.getItem(THREAD_STORAGE_KEY) || null;
let latestAnswerMarkdown = "";

const AGENT_LABELS = {
  hospital_agent: "Hospital Agent",
  drug_safety_agent: "Drug Safety Agent",
  medication_information_agent: "Medication Information Agent",
  icd_information_agent: "ICD Information Agent",
  health_information_agent: "Health Information Agent"
};

function setPrompt(text) {
  document.getElementById("userInput").value = text;
}

function setLoading(isLoading) {
  const sendBtn = document.getElementById("sendBtn");
  const btnText = document.getElementById("btnText");
  const btnLoader = document.getElementById("btnLoader");

  if (sendBtn) sendBtn.disabled = isLoading;

  if (btnText && btnLoader) {
    btnText.classList.toggle("hidden", isLoading);
    btnLoader.classList.toggle("hidden", !isLoading);
  }
}

function showError(message) {
  const errorBox = document.getElementById("errorBox");
  if (!errorBox) return;

  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
  errorBox.scrollIntoView({ behavior: "smooth", block: "center" });
}

function hideError() {
  const errorBox = document.getElementById("errorBox");
  if (!errorBox) return;

  errorBox.classList.add("hidden");
  errorBox.textContent = "";
}

// Answers can contain text from external sources, so rendered Markdown is
// always sanitised. Without DOMPurify, plain text only (fail closed).
function sanitizeHtml(html) {
  return DOMPurify.sanitize(html, { USE_PROFILES: { html: true } });
}

function renderMarkdown(element, markdown) {
  if (typeof marked !== "undefined" && typeof DOMPurify !== "undefined") {
    element.innerHTML = sanitizeHtml(marked.parse(markdown || ""));
  } else {
    element.innerText = markdown || "";
  }
}

function showWorkflow(data) {
  const section = document.getElementById("workflowSection");
  const reasoning = document.getElementById("supervisorReasoning");
  const chips = document.getElementById("agentChips");
  const guardrailBadge = document.getElementById("guardrailBadge");

    if (reasoning) {
    if (data.emergency_detected) {
      reasoning.textContent = "Potential emergency detected. Specialist routing bypassed.";
    } else if (
      data.workflow_status === "blocked" ||
      data.input_validation_status === "blocked" ||
      data.prompt_injection_detected ||
      data.harmful_request_detected
    ) {
      reasoning.textContent = "Request blocked by input guardrail.";
    } else {
      reasoning.textContent =
        data.supervisor_reasoning || "Clinical supervisor routing completed.";
    }
  }

  if (chips) {
    chips.innerHTML = "";

    (data.selected_agents || []).forEach((agent) => {
      const chip = document.createElement("span");
      chip.className = "agent-chip";
      chip.textContent = AGENT_LABELS[agent] || agent;
      chips.appendChild(chip);
    });
  }

  if (guardrailBadge) {
    const blocked =
      data.workflow_status === "blocked" ||
      data.input_validation_status === "blocked" ||
      data.prompt_injection_detected ||
      data.harmful_request_detected;

    if (data.emergency_detected) {
      guardrailBadge.textContent = "Emergency detected";
      guardrailBadge.classList.add("blocked");
    } else if (blocked) {
      guardrailBadge.textContent = "Guardrail blocked";
      guardrailBadge.classList.add("blocked");
    } else {
      guardrailBadge.textContent = "Guardrail checked";
      guardrailBadge.classList.remove("blocked");
    }
  }

  if (section) section.classList.remove("hidden");
}

// Convert specialist result strings into readable JavaScript objects.
function parseSpecialistResult(result) {
  if (!result) return null;

  if (typeof result === "object") {
    return result;
  }

  if (typeof result === "string") {
    try {
      return JSON.parse(result);
    } catch {
      return { message: result };
    }
  }

  return null;
}

// Display clinician review information without exposing raw JSON.


function showResult(answer, threadId, data = {}) {
  latestAnswerMarkdown = answer || "";

  const resultSection = document.getElementById("resultSection");
  const resultBox = document.getElementById("resultBox");
  const threadInfo = document.getElementById("threadInfo");
  const resultTitle = document.getElementById("resultTitle");

  if (resultBox) {
    renderMarkdown(resultBox, latestAnswerMarkdown);
  }

  if (threadInfo) {
    threadInfo.textContent = `Conversation ID: ${threadId || "Not available"}`;
  }

  if (resultTitle) {
    resultTitle.textContent = "Clinical Assessment and Information";
  }

  if (resultSection) {
    resultSection.classList.remove("hidden");
    resultSection.scrollIntoView({
      behavior: "smooth",
      block: "start"
    });
  }
}

// Urgency levels: text label (never colour alone) plus, for emergency
// and urgent, the recommended action shown above the answer.
const TRIAGE_LEVELS = {
  emergency: {
    label: "Emergency",
    action: "Contact emergency services now or go to the nearest emergency department."
  },
  urgent: {
    label: "Urgent",
    action: "Seek same-day care: contact a doctor or clinic today."
  },
  routine: { label: "Routine", action: "" },
  self_care: { label: "Self-care", action: "" },
  not_applicable: { label: "Not applicable", action: "" }
};

const TRIAGE_UNASSESSED = {
  label: "Not assessed",
  action: "Could not assess. If you are worried or symptoms worsen, seek care."
};

function showTriage(triage) {
  const panel = document.getElementById("triagePanel");
  const badge = document.getElementById("triageBadge");
  const action = document.getElementById("triageAction");
  const details = document.getElementById("triageDetails");
  if (!panel || !badge || !action || !details) return;

  // assessed === false: the LLM failed and no rule matched, so no level
  // is claimed at all.
  const unassessed = Boolean(triage) && triage.assessed === false;
  const level = unassessed ? TRIAGE_UNASSESSED : triage && TRIAGE_LEVELS[triage.urgency];

  if (!level) {
    panel.classList.add("hidden");
    return;
  }

  badge.className = `triage-badge level-${unassessed ? "unassessed" : triage.urgency}`;
  badge.textContent = `Urgency: ${level.label}`;

  action.textContent = level.action;
  action.classList.toggle("hidden", !level.action);
  panel.setAttribute("role", triage.urgency === "emergency" ? "alert" : "status");

  const parts = [];
  if (triage.red_flags && triage.red_flags.length) {
    parts.push(`Warning signs mentioned: ${triage.red_flags.join(", ")}.`);
  }
  if (triage.rationale) parts.push(triage.rationale);
  if (triage.urgency !== "not_applicable" && triage.confidence) {
    parts.push(`Confidence: ${triage.confidence}.`);
  }
  details.textContent = parts.join(" ");

  panel.classList.remove("hidden");
}

function updateConversationInfo() {
  const info = document.getElementById("conversationInfo");
  if (info) {
    info.textContent = `Conversation ID: ${currentThreadId || "new conversation"}`;
  }
}

function setThreadId(threadId) {
  currentThreadId = threadId || null;

  if (currentThreadId) {
    sessionStorage.setItem(THREAD_STORAGE_KEY, currentThreadId);
  } else {
    sessionStorage.removeItem(THREAD_STORAGE_KEY);
  }

  updateConversationInfo();
}

// action_id of the confirmation currently shown; sent back with
// Confirm/Cancel so a click only ever answers that exact request.
let pendingActionId = null;

function setConfirmButtonsDisabled(disabled) {
  ["confirmBtn", "cancelBtn"].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.disabled = disabled;
  });
}

function showConfirmation(data) {
  const section = document.getElementById("confirmSection");
  const summary = document.getElementById("confirmSummary");
  if (!section) return;

  const pending = data.awaiting_confirmation ? data.pending_confirmation : null;

  if (pending) {
    pendingActionId = pending.action_id || null;
    if (summary) summary.textContent = pending.summary || "";
    setConfirmButtonsDisabled(false);
    section.classList.remove("hidden");
  } else {
    pendingActionId = null;
    section.classList.add("hidden");
  }
}

// Returns true when the request succeeded.
async function postClinical(message, confirm = null, actionId = null) {
  hideError();
  setLoading(true);

  try {
    const body = {
      message: message,
      thread_id: currentThreadId
    };

    if (confirm !== null) {
      body.confirm = confirm;
      body.action_id = actionId;
    }

    const response = await fetch("/api/clinical", {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(body)
    });

    const data = await response.json();

    if (!response.ok || !data.success) {
      throw new Error(data.error || "The clinical request could not be processed.");
    }

    setThreadId(data.thread_id);

    showWorkflow(data);
    showResult(data.answer, data.thread_id, data);
    showTriage(data.triage);
    showConfirmation(data);
    return true;

  } catch (error) {
    showError(error.message || "Something went wrong.");
    return false;
  } finally {
    setLoading(false);
  }
}

async function sendMessage() {
  const input = document.getElementById("userInput");
  const message = input.value.trim();

  if (!message) {
    showError("Please enter your clinical question first.");
    return;
  }

  await postClinical(message);
}

async function confirmPendingAction(confirmed) {
  // One click only: the buttons stay disabled unless the request fails.
  setConfirmButtonsDisabled(true);

  const ok = await postClinical(
    confirmed ? "I confirm" : "Cancel",
    confirmed,
    pendingActionId
  );

  if (!ok) setConfirmButtonsDisabled(false);
}

function newConversation() {
  setThreadId(null);
  latestAnswerMarkdown = "";
  hideError();

  const input = document.getElementById("userInput");
  if (input) input.value = "";

  const resultBox = document.getElementById("resultBox");
  if (resultBox) resultBox.innerHTML = "";

  ["resultSection", "workflowSection", "confirmSection"].forEach((id) => {
    const element = document.getElementById(id);
    if (element) element.classList.add("hidden");
  });
}

// Handlers are attached here, not with inline onclick attributes, so the
// Content-Security-Policy can forbid inline script.
function bindControls() {
  const on = (selector, handler) => {
    const element = document.querySelector(selector);
    if (element) element.addEventListener("click", handler);
  };

  on("#sendBtn", sendMessage);
  on("#newConversationBtn", newConversation);
  on("#confirmBtn", () => confirmPendingAction(true));
  on("#cancelBtn", () => confirmPendingAction(false));
  on(".copy-btn", copyResult);
  on(".download-btn", downloadPDF);

  document.querySelectorAll("button[data-prompt]").forEach((button) => {
    button.addEventListener("click", () => setPrompt(button.dataset.prompt));
  });
}

document.addEventListener("DOMContentLoaded", () => {
  updateConversationInfo();
  bindControls();
});


function copyResult() {
  const resultBox = document.getElementById("resultBox");
  if (!resultBox) return;

  const text = resultBox.innerText;

  if (!text) return;

  navigator.clipboard.writeText(text)
    .then(() => {
      const copyBtn = document.querySelector(".copy-btn");

      if (copyBtn) {
        const oldText = copyBtn.textContent;
        copyBtn.textContent = "Copied!";

        setTimeout(() => {
          copyBtn.textContent = oldText;
        }, 1400);
      }
    })
    .catch(() => {
      showError("Could not copy the result.");
    });
}

function downloadPDF() {
  const pdfContent = document.getElementById("pdfContent");

  if (!latestAnswerMarkdown || !pdfContent) {
    showError("No clinical result available to download.");
    return;
  }

  if (typeof html2pdf === "undefined") {
    showError("PDF generation library is unavailable.");
    return;
  }

  const downloadBtn = document.querySelector(".download-btn");
  const oldText = downloadBtn ? downloadBtn.textContent : "";

  if (downloadBtn) {
    downloadBtn.textContent = "Preparing PDF...";
    downloadBtn.disabled = true;
  }

  const options = {
    margin: 0.5,
    filename: "clinical-assessment.pdf",
    image: {
      type: "jpeg",
      quality: 0.98
    },
    html2canvas: {
      scale: 2,
      useCORS: true,
      backgroundColor: "#ffffff"
    },
    jsPDF: {
      unit: "in",
      format: "a4",
      orientation: "portrait"
    },
    pagebreak: {
      mode: ["avoid-all", "css", "legacy"]
    }
  };

  html2pdf()
    .set(options)
    .from(pdfContent)
    .save()
    .then(() => {
      if (downloadBtn) {
        downloadBtn.textContent = oldText;
        downloadBtn.disabled = false;
      }
    })
    .catch(() => {
      if (downloadBtn) {
        downloadBtn.textContent = oldText;
        downloadBtn.disabled = false;
      }

      showError("Could not download the clinical assessment.");
    });
}

document.addEventListener("keydown", function(event) {
  if (event.ctrlKey && event.key === "Enter") {
    sendMessage();
  }
});
