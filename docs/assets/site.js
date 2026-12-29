(function () {
  // Toast helper
  let toastTimer = null;
  function showToast(msg) {
    let el = document.getElementById("site-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "site-toast";
      el.className = "toast";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }
  window.wifeyToast = showToast;

  // Mobile nav toggle
  const menuBtn = document.getElementById("mobile-menu-btn");
  const navLinks = document.getElementById("site-nav-links");
  if (menuBtn && navLinks) {
    menuBtn.addEventListener("click", () => {
      const open = navLinks.classList.toggle("open");
      menuBtn.setAttribute("aria-expanded", String(open));
    });
  }

  // Copy buttons inside code blocks
  document.querySelectorAll("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const targetId = btn.getAttribute("data-copy");
      const target = document.getElementById(targetId);
      const text = target ? target.innerText : btn.getAttribute("data-copy-text") || "";
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        const old = btn.textContent;
        btn.textContent = "Copied!";
        showToast("Copied to clipboard.");
        setTimeout(() => (btn.textContent = old), 1400);
      } catch {
        showToast("Could not copy automatically — select text manually.");
      }
    });
  });

  // OS Tabs (install.html)
  document.querySelectorAll('[role="tablist"]').forEach((list) => {
    const tabs = Array.from(list.querySelectorAll('[role="tab"]'));
    function activate(tab) {
      tabs.forEach((t) => {
        const selected = t === tab;
        t.setAttribute("aria-selected", String(selected));
        const panel = document.getElementById(t.getAttribute("aria-controls"));
        if (panel) panel.hidden = !selected;
      });
    }
    tabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => activate(tab));
      tab.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight") activate(tabs[(idx + 1) % tabs.length]);
        if (e.key === "ArrowLeft") activate(tabs[(idx - 1 + tabs.length) % tabs.length]);
      });
    });
  });

  // Persistent Setup Checklist (install.html)
  const CHECK_KEY = "wifey_install_checklist_v1";
  const savedChecks = (() => {
    try { return JSON.parse(localStorage.getItem(CHECK_KEY) || "{}"); } catch { return {}; }
  })();
  document.querySelectorAll("[data-check-id]").forEach((cb) => {
    const id = cb.getAttribute("data-check-id");
    if (savedChecks[id]) cb.checked = true;
    cb.addEventListener("change", () => {
      savedChecks[id] = cb.checked;
      try { localStorage.setItem(CHECK_KEY, JSON.stringify(savedChecks)); } catch {}
    });
  });

  // FAQ Search & Category Filter (query.html)
  const faqSearch = document.getElementById("faq-search");
  const faqItems = Array.from(document.querySelectorAll(".faq-item"));
  const faqEmpty = document.getElementById("faq-empty");
  let activeCat = "all";

  function filterFaqs() {
    if (!faqItems.length) return;
    const q = (faqSearch ? faqSearch.value : "").toLowerCase().trim();
    let shown = 0;
    faqItems.forEach((item) => {
      const cat = item.getAttribute("data-cat") || "all";
      const txt = item.textContent.toLowerCase();
      const match = (activeCat === "all" || cat === activeCat) && (!q || txt.includes(q));
      item.style.display = match ? "" : "none";
      if (match) shown++;
    });
    if (faqEmpty) faqEmpty.style.display = shown === 0 ? "block" : "none";
  }

  if (faqSearch) faqSearch.addEventListener("input", filterFaqs);
  document.querySelectorAll("[data-faq-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCat = btn.getAttribute("data-faq-cat") || "all";
      document.querySelectorAll("[data-faq-cat]").forEach((b) => b.classList.toggle("active", b === btn));
      filterFaqs();
    });
  });

  // Query / Support Form (query.html)
  const queryForm = document.getElementById("wifey-query-form");
  const HISTORY_KEY = "wifey_saved_queries_v1";

  function renderQueryHistory() {
    const box = document.getElementById("saved-queries-list");
    if (!box) return;
    let items = [];
    try { items = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); } catch {}
    if (!items.length) {
      box.innerHTML = '<p style="margin:0;font-size:0.86rem;">No saved queries yet. Generated drafts will appear here for quick reference.</p>';
      return;
    }
    box.innerHTML = items.slice(0, 8).map((it) => `
      <div class="card" style="padding:12px 14px;">
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap;">
          <strong style="color:#fff;font-size:0.9rem;">${escapeHtml(it.subject)}</strong>
          <span class="badge badge-teal">${escapeHtml(it.category)}</span>
        </div>
        <div style="font-size:0.78rem;color:var(--text-muted);margin-top:4px;font-family:var(--font-mono);">
          ${escapeHtml(it.os)} • ${escapeHtml(it.board)} • ${escapeHtml(it.time)}
        </div>
      </div>
    `).join("");
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function buildQuerySummary(form) {
    const data = new FormData(form);
    const name = (data.get("name") || "Developer").toString().trim();
    const email = (data.get("email") || "N/A").toString().trim();
    const category = (data.get("category") || "General").toString();
    const os = (data.get("os") || "Not specified").toString();
    const board = (data.get("board") || "ESP32 Dev Module").toString();
    const subject = (data.get("subject") || "").toString().trim();
    const details = (data.get("details") || "").toString().trim();
    const logs = (data.get("logs") || "").toString().trim();

    const markdown = [
      `## AirLift Studio Support Query`,
      `- **Subject:** ${subject}`,
      `- **Category:** ${category}`,
      `- **From:** ${name} (${email})`,
      `- **OS:** ${os}`,
      `- **Board:** ${board}`,
      `- **Timestamp:** ${new Date().toISOString()}`,
      ``,
      `### Description`,
      details,
      logs ? `\n### Console / Serial Logs\n\`\`\`text\n${logs}\n\`\`\`` : "",
    ].filter(Boolean).join("\n");

    return { name, email, category, os, board, subject, details, logs, markdown };
  }

  if (queryForm) {
    renderQueryHistory();
    queryForm.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!queryForm.checkValidity()) {
        queryForm.reportValidity();
        return;
      }
      const q = buildQuerySummary(queryForm);
      const outputCard = document.getElementById("query-result-card");
      const outputPre = document.getElementById("query-markdown-output");
      const mailLink = document.getElementById("query-mailto-link");

      if (outputPre) outputPre.textContent = q.markdown;
      if (mailLink) {
        mailLink.href = `mailto:?subject=${encodeURIComponent("[AirLift Query] " + q.subject)}&body=${encodeURIComponent(q.markdown)}`;
      }
      if (outputCard) {
        outputCard.hidden = false;
        outputCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }

      let items = [];
      try { items = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); } catch {}
      items.unshift({
        subject: q.subject,
        category: q.category,
        os: q.os,
        board: q.board,
        time: new Date().toLocaleString(),
      });
      try { localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 12))); } catch {}
      renderQueryHistory();
      showToast("Support query formatted and saved locally.");
    });

    const clearHistoryBtn = document.getElementById("clear-query-history");
    if (clearHistoryBtn) {
      clearHistoryBtn.addEventListener("click", () => {
        try { localStorage.removeItem(HISTORY_KEY); } catch {}
        renderQueryHistory();
        showToast("Cleared saved query history.");
      });
    }
  }
})();
