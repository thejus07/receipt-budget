"use strict";

const state = {
  token: localStorage.getItem("rb_token") || "",
  isSignUp: false,
  profile: { currency: "USD", country_code: "US", keep_receipt_image: false },
  categories: [],
  currentMonth: new Date().toISOString().slice(0, 7),
  currentReceiptId: null,
  editingExpenseId: null,
  previewObjectUrl: null,
  confirmAction: null,
};

const prefersReducedMotion = () =>
  window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function vibrateShort() {
  if (navigator.vibrate) navigator.vibrate(12);
}

function animateMonthlyTotal(targetAmount, currency) {
  const el = $("monthly-total-sentence");
  const target = Number(targetAmount || 0);
  if (prefersReducedMotion() || target === 0) {
    el.textContent = `You spent ${formatMoney(target, currency)} this month.`;
    return;
  }
  const duration = 600;
  const start = performance.now();
  function frame(now) {
    const progress = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - progress, 3);
    const current = target * eased;
    el.textContent = `You spent ${formatMoney(current, currency)} this month.`;
    if (progress < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

const $ = (id) => document.getElementById(id);

function formatMoney(amount, currency = state.profile.currency || "USD") {
  const num = Number(amount || 0);
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(num);
  } catch {
    return `$${num.toFixed(2)}`;
  }
}

function formatDate(isoDate) {
  if (!isoDate) return "";
  const [y, m, d] = isoDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeZone: "UTC" }).format(dt);
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.hidden = false;
  setTimeout(() => {
    toast.hidden = true;
  }, 2800);
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) {
    headers.set("Authorization", `Bearer ${state.token}`);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...options, headers });
  if (resp.status === 401 && state.token) {
    signOut();
    throw new Error("Please sign in again.");
  }
  if (!resp.ok) {
    let msg = "Something went wrong. Please try again.";
    try {
      const err = await resp.json();
      if (err.detail) msg = err.detail;
    } catch {
      // keep friendly default
    }
    throw new Error(msg);
  }
  if (resp.status === 204) return null;
  const ct = resp.headers.get("content-type") || "";
  return ct.includes("application/json") ? resp.json() : resp.text();
}

function signOut() {
  state.token = "";
  localStorage.removeItem("rb_token");
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.hidden = panel.id !== `tab-${tabName}`;
  });
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  if (tabName === "home") loadSummary();
  if (tabName === "receipts") loadExpenses();
}

function openConfirmModal(bodyText, onConfirm) {
  $("confirm-body").textContent = bodyText;
  state.confirmAction = onConfirm;
  $("confirm-modal").hidden = false;
}

function closeConfirmModal() {
  $("confirm-modal").hidden = true;
  state.confirmAction = null;
}

async function bootstrapApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("month-picker").value = state.currentMonth;

  try {
    const [profile, categories] = await Promise.all([
      apiFetch("/api/profile"),
      apiFetch("/api/categories"),
    ]);
    state.profile = profile;
    state.categories = categories;
    populateCategorySelects();
    $("setting-currency").value = profile.currency || "USD";
    $("setting-keep-image").checked = Boolean(profile.keep_receipt_image);
    await Promise.all([loadSummary(), loadExpenses()]);
  } catch (err) {
    showToast(err.message);
  }
}

function populateCategorySelects() {
  const filterSel = $("category-filter");
  const revSel = $("rev-category");
  const editSel = $("edit-category");
  filterSel.innerHTML = '<option value="">All categories</option>';
  revSel.innerHTML = "";
  editSel.innerHTML = "";
  for (const cat of state.categories) {
    for (const sel of [filterSel, revSel, editSel]) {
      const opt = document.createElement("option");
      opt.value = cat.name;
      opt.textContent = cat.name;
      sel.appendChild(opt);
    }
  }
}

async function loadSummary() {
  const data = await apiFetch(`/api/summary?month=${encodeURIComponent(state.currentMonth)}`);
  animateMonthlyTotal(data.total_spent, data.currency);
  $("monthly-tip-text").textContent = data.tip || "";

  const barsEl = $("category-bars");
  barsEl.innerHTML = "";
  const items = data.by_category || [];
  $("home-empty").hidden = items.length > 0;

  const maxVal = Math.max(...items.map((i) => Number(i.total)), 1);
  items.forEach((item, idx) => {
    const pct = Math.max(8, Math.round((Number(item.total) / maxVal) * 100));
    const track = document.createElement("button");
    track.type = "button";
    track.className = "cat-bar-track";
    track.style.border = "none";
    track.style.width = "100%";
    track.style.cursor = "pointer";
    track.setAttribute("aria-label", `${item.category}: ${formatMoney(item.total, data.currency)}`);
    track.innerHTML = `
      <div class="cat-bar-fill" style="width: ${pct}%; animation-delay: ${idx * 40}ms"></div>
      <span class="cat-bar-label"></span>
      <span class="cat-bar-amount"></span>
    `;
    track.querySelector(".cat-bar-label").textContent = item.category;
    track.querySelector(".cat-bar-amount").textContent = formatMoney(item.total, data.currency);
    track.addEventListener("click", () => {
      showToast(`${item.category}: ${formatMoney(item.total, data.currency)}`);
    });
    barsEl.appendChild(track);
  });

  const trendEl = $("trend-bars");
  trendEl.innerHTML = "";
  const trend = data.trend || [];
  const maxTrend = Math.max(...trend.map((t) => Number(t.total)), 1);
  for (const point of trend) {
    const h = Math.max(6, Math.round((Number(point.total) / maxTrend) * 76));
    const col = document.createElement("div");
    col.className = "trend-col";
    col.innerHTML = `
      <div class="trend-bar" style="height: ${h}px" title="${formatMoney(point.total, data.currency)}"></div>
      <span class="trend-month">${point.month.slice(5)}</span>
    `;
    trendEl.appendChild(col);
  }
}

async function loadExpenses() {
  const cat = $("category-filter").value;
  const params = new URLSearchParams({ month: state.currentMonth });
  if (cat) params.set("category", cat);
  const rows = await apiFetch(`/api/expenses?${params.toString()}`);

  const listEl = $("receipts-list");
  listEl.innerHTML = "";
  $("receipts-empty").hidden = rows.length > 0;

  rows.forEach((exp, idx) => {
    const row = document.createElement("div");
    row.className = "receipt-row";
    row.style.animationDelay = `${Math.min(idx, 10) * 35}ms`;
    row.innerHTML = `
      <div class="receipt-meta" style="cursor:pointer;">
        <span class="receipt-vendor"></span>
        <span class="receipt-sub"></span>
      </div>
      <div class="receipt-right">
        <span class="receipt-amount"></span>
        <button type="button" class="btn btn-text" aria-label="Delete receipt">Delete</button>
      </div>
    `;
    row.querySelector(".receipt-vendor").textContent = exp.vendor;
    row.querySelector(".receipt-sub").textContent = `${formatDate(exp.purchase_date)} · ${exp.category}`;
    row.querySelector(".receipt-amount").textContent = formatMoney(exp.total_amount, exp.currency);

    row.querySelector(".receipt-meta").addEventListener("click", () => openEditSheet(exp));

    // Swipe left to highlight delete button
    let touchStartX = 0;
    row.addEventListener("touchstart", (e) => { touchStartX = e.touches[0].clientX; }, { passive: true });
    row.addEventListener("touchend", (e) => {
      const dx = e.changedTouches[0].clientX - touchStartX;
      if (dx < -50) row.style.transform = "translateX(-8px)";
      else row.style.transform = "";
    }, { passive: true });

    row.querySelector("button").addEventListener("click", () => {
      openConfirmModal(`Delete ${exp.vendor}?`, async () => {
        row.classList.add("removing");
        try {
          await apiFetch(`/api/expenses/${exp.id}`, { method: "DELETE" });
          vibrateShort();
          showToast("Receipt deleted.");
          await Promise.all([loadExpenses(), loadSummary()]);
        } catch (err) {
          row.classList.remove("removing");
          showToast(err.message);
        }
      });
    });
    listEl.appendChild(row);
  });
}

function openEditSheet(exp) {
  state.editingExpenseId = exp.id;
  $("edit-vendor").value = exp.vendor;
  $("edit-total").value = exp.total_amount;
  $("edit-category").value = exp.category;
  $("edit-sheet-backdrop").hidden = false;
}

function closeEditSheet() {
  $("edit-sheet-backdrop").hidden = true;
  state.editingExpenseId = null;
}

function setUploadStep(stepNum) {
  document.querySelectorAll(".steps-bar .step").forEach((el) => {
    el.classList.toggle("active", Number(el.dataset.step) <= stepNum);
  });
  $("upload-progress-fill").style.width = stepNum === 1 ? "33%" : stepNum === 2 ? "66%" : "100%";
}

function openUploadFlow() {
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.hidden = p.id !== "flow-upload";
  });
  state.currentReceiptId = null;
  setUploadStep(1);
  $("upload-step-1").hidden = false;
  $("upload-processing").hidden = true;
  $("upload-review").hidden = true;
}

function showReviewForm(draft, errorMessage = "", localImageUrl = null) {
  setUploadStep(2);
  $("upload-step-1").hidden = true;
  $("upload-processing").hidden = true;
  $("upload-review").hidden = false;

  if (localImageUrl) {
    $("review-image-preview").src = localImageUrl;
    $("review-image-wrap").hidden = false;
  } else {
    $("review-image-wrap").hidden = true;
  }

  const errBanner = $("review-error-banner");
  if (errorMessage) {
    errBanner.textContent = errorMessage;
    errBanner.hidden = false;
  } else {
    errBanner.hidden = true;
  }

  $("review-duplicate-banner").hidden = !draft.is_duplicate;
  $("rev-vendor").value = draft.vendor || "";
  $("rev-date").value = draft.purchase_date || new Date().toISOString().slice(0, 10);
  $("rev-total").value = draft.total_amount ?? "";
  $("rev-category").value = draft.category || "Other";

  const lowSet = new Set(draft.low_confidence_fields || []);
  for (const fieldName of ["vendor", "purchase_date", "total_amount", "category"]) {
    const wrap = $(`field-${fieldName}`);
    const isLow = lowSet.has(fieldName);
    wrap.classList.toggle("low-confidence", isLow);
    wrap.querySelector(".field-note").hidden = !isLow;
  }
}

async function handleFileSelected(file) {
  if (!file) return;
  if (state.previewObjectUrl) URL.revokeObjectURL(state.previewObjectUrl);
  state.previewObjectUrl = file.type.startsWith("image/") ? URL.createObjectURL(file) : null;

  $("upload-step-1").hidden = true;
  $("upload-processing").hidden = false;
  setUploadStep(2);

  const formData = new FormData();
  formData.append("file", file);

  try {
    const receipt = await apiFetch("/api/receipts", { method: "POST", body: formData });
    state.currentReceiptId = receipt.id;
    if (receipt.status === "ready" && receipt.draft) {
      showReviewForm(receipt.draft, "", state.previewObjectUrl);
    } else {
      showReviewForm(
        { vendor: "", purchase_date: new Date().toISOString().slice(0, 10), total_amount: "", category: "Other" },
        receipt.error_message || "We couldn't read this photo. Try again with better light, or type the details in yourself.",
        state.previewObjectUrl,
      );
    }
  } catch (err) {
    showReviewForm(
      { vendor: "", purchase_date: new Date().toISOString().slice(0, 10), total_amount: "", category: "Other" },
      err.message,
      state.previewObjectUrl,
    );
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("auth-toggle-btn").addEventListener("click", () => {
    state.isSignUp = !state.isSignUp;
    $("auth-submit-btn").textContent = state.isSignUp ? "Create account" : "Sign in";
    $("auth-toggle-btn").textContent = state.isSignUp
      ? "Already have an account? Sign in"
      : "New here? Create an account";
    $("auth-error").hidden = true;
  });

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("auth-error").hidden = true;
    const email = $("auth-email").value.trim();
    const password = $("auth-password").value;
    try {
      const endpoint = state.isSignUp ? "/api/auth/signup" : "/api/auth/login";
      const res = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      state.token = res.access_token;
      localStorage.setItem("rb_token", state.token);
      await bootstrapApp();
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("month-picker").addEventListener("change", async (e) => {
    state.currentMonth = e.target.value;
    await Promise.all([loadSummary(), loadExpenses()]);
  });

  $("category-filter").addEventListener("change", loadExpenses);
  $("add-receipt-btn").addEventListener("click", openUploadFlow);
  $("choose-photo-btn").addEventListener("click", () => $("receipt-file-input").click());
  $("receipt-file-input").addEventListener("change", (e) => handleFileSelected(e.target.files[0]));
  $("manual-entry-btn").addEventListener("click", () => {
    state.currentReceiptId = null;
    showReviewForm({
      vendor: "",
      purchase_date: new Date().toISOString().slice(0, 10),
      total_amount: "",
      category: "Other",
      low_confidence_fields: [],
    });
  });

  $("cancel-upload-btn").addEventListener("click", () => switchTab("home"));
  $("review-cancel-btn").addEventListener("click", () => switchTab("home"));

  $("review-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    setUploadStep(3);
    const payload = {
      vendor: $("rev-vendor").value.trim(),
      purchase_date: $("rev-date").value,
      currency: state.profile.currency || "USD",
      total_amount: Number($("rev-total").value),
      category: $("rev-category").value,
      needs_review: false,
      items: [],
    };
    try {
      if (state.currentReceiptId) {
        await apiFetch(`/api/receipts/${state.currentReceiptId}/confirm`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
      } else {
        await apiFetch("/api/expenses", { method: "POST", body: JSON.stringify(payload) });
      }
      vibrateShort();
      showToast("Saved!");
      switchTab("home");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("save-settings-btn").addEventListener("click", async () => {
    const updated = await apiFetch("/api/profile", {
      method: "PATCH",
      body: JSON.stringify({
        currency: $("setting-currency").value,
        keep_receipt_image: $("setting-keep-image").checked,
      }),
    });
    state.profile = updated;
    showToast("Preferences saved.");
    await loadSummary();
  });

  async function submitQuestion(q) {
    if (!q.trim()) return;
    $("ask-answer").hidden = false;
    $("ask-answer-text").textContent = "Thinking...";
    $("ask-matches").innerHTML = "";
    try {
      const res = await apiFetch("/api/ask", {
        method: "POST",
        body: JSON.stringify({ question: q }),
      });
      $("ask-answer-text").textContent = res.answer;
      for (const exp of res.expenses || []) {
        const row = document.createElement("div");
        row.className = "receipt-row";
        row.innerHTML = `
          <div class="receipt-meta">
            <span class="receipt-vendor"></span>
            <span class="receipt-sub"></span>
          </div>
          <span class="receipt-amount"></span>
        `;
        row.querySelector(".receipt-vendor").textContent = exp.vendor;
        row.querySelector(".receipt-sub").textContent = `${formatDate(exp.purchase_date)} · ${exp.category}`;
        row.querySelector(".receipt-amount").textContent = formatMoney(exp.total_amount, exp.currency);
        $("ask-matches").appendChild(row);
      }
    } catch (err) {
      $("ask-answer-text").textContent = err.message;
    }
  }

  $("ask-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitQuestion($("ask-input").value);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("ask-input").value = chip.dataset.question || "";
      submitQuestion($("ask-input").value);
    });
  });

  $("signout-btn").addEventListener("click", signOut);
  $("privacy-link-btn").addEventListener("click", () => {
    window.location.href = "/privacy.html";
  });
  $("export-csv-btn").addEventListener("click", async () => {
    try {
      const csvText = await apiFetch("/api/export.csv");
      const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "receipt-budget-expenses.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Export downloaded.");
    } catch (err) {
      showToast(err.message);
    }
  });
  $("delete-account-btn").addEventListener("click", () => {
    openConfirmModal(
      "This permanently deletes your account, all saved expenses, and any kept receipt photos.",
      async () => {
        await apiFetch("/api/account", { method: "DELETE" });
        showToast("Account deleted.");
        signOut();
      },
    );
  });
  $("confirm-no-btn").addEventListener("click", closeConfirmModal);
  $("confirm-yes-btn").addEventListener("click", async () => {
    const fn = state.confirmAction;
    closeConfirmModal();
    if (fn) await fn();
  });

  $("edit-sheet-cancel").addEventListener("click", closeEditSheet);
  $("edit-sheet-backdrop").addEventListener("click", (e) => {
    if (e.target === $("edit-sheet-backdrop")) closeEditSheet();
  });
  let sheetStartY = 0;
  $("edit-sheet").addEventListener("touchstart", (e) => { sheetStartY = e.touches[0].clientY; }, { passive: true });
  $("edit-sheet").addEventListener("touchend", (e) => {
    if (e.changedTouches[0].clientY - sheetStartY > 70) closeEditSheet();
  }, { passive: true });

  $("edit-sheet-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.editingExpenseId) return;
    try {
      await apiFetch(`/api/expenses/${state.editingExpenseId}`, {
        method: "PATCH",
        body: JSON.stringify({
          vendor: $("edit-vendor").value.trim(),
          total_amount: Number($("edit-total").value),
          category: $("edit-category").value,
        }),
      });
      vibrateShort();
      closeEditSheet();
      showToast("Updated!");
      await Promise.all([loadExpenses(), loadSummary()]);
    } catch (err) {
      showToast(err.message);
    }
  });

  // Keyboard-safe Ask input
  $("ask-input").addEventListener("focus", () => {
    setTimeout(() => $("ask-input").scrollIntoView({ behavior: "smooth", block: "nearest" }), 250);
  });

  // Pull-to-refresh on mobile
  let pullStartY = 0;
  window.addEventListener("touchstart", (e) => {
    if (window.scrollY === 0) pullStartY = e.touches[0].clientY;
  }, { passive: true });
  window.addEventListener("touchend", async (e) => {
    if (window.scrollY === 0 && pullStartY && e.changedTouches[0].clientY - pullStartY > 90) {
      $("pull-indicator").hidden = false;
      try {
        await Promise.all([loadSummary(), loadExpenses()]);
      } finally {
        $("pull-indicator").hidden = true;
      }
    }
    pullStartY = 0;
  }, { passive: true });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  if (state.token) {
    bootstrapApp();
  } else {
    $("auth-view").hidden = false;
  }
});
