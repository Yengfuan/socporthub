import { api } from "../api.js";

const DAY_LABELS = ["S", "M", "T", "W", "T", "F", "S"];

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s ?? "";
  return div.innerHTML;
}

const ICON_WARNING = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>`;
const ICON_CLOCK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`;
const ICON_CALENDAR_PLUS = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18M12 14v4M10 16h4"/></svg>`;

// A popup with a × button. Closes on ×, a click outside the panel, or Escape.
// Returns the body element for the caller to fill.
function openModal(title) {
  document.querySelector(".cal-modal")?.remove();
  const modal = document.createElement("div");
  modal.className = "cal-modal";
  modal.innerHTML = `
    <div class="cal-modal-backdrop" data-modal-close></div>
    <div class="cal-modal-panel" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="cal-modal-header">
        <h3>${escapeHtml(title)}</h3>
        <button type="button" class="cal-modal-close" data-modal-close aria-label="Close">&times;</button>
      </div>
      <div class="cal-modal-body"></div>
    </div>`;
  const close = () => {
    modal.remove();
    document.removeEventListener("keydown", onKey);
  };
  const onKey = (e) => {
    if (e.key === "Escape") close();
  };
  modal.querySelectorAll("[data-modal-close]").forEach((el) => el.addEventListener("click", close));
  document.addEventListener("keydown", onKey);
  document.body.appendChild(modal);
  modal.querySelector(".cal-modal-close").focus();
  return modal.querySelector(".cal-modal-body");
}

function toISODate(d) {
  return d.toISOString().slice(0, 10);
}

function gridRange(year, month) {
  // month is 0-indexed. Returns the Sunday-aligned start/end covering the full grid.
  const first = new Date(Date.UTC(year, month, 1));
  const last = new Date(Date.UTC(year, month + 1, 0));
  const start = new Date(first);
  start.setUTCDate(start.getUTCDate() - start.getUTCDay());
  const end = new Date(last);
  end.setUTCDate(end.getUTCDate() + (6 - end.getUTCDay()));
  return { start, end, first, last };
}

export async function renderCalendar(root, user, state = {}) {
  const today = new Date();
  const year = state.year ?? today.getUTCFullYear();
  const month = state.month ?? today.getUTCMonth();
  const committeeId = state.committeeId ?? null;
  const selectedDate = state.selectedDate ?? null;
  const addingEvent = state.addingEvent ?? false;
  const isAdmin = user.role === "admin";

  root.innerHTML = `<div class="loading">Loading…</div>`;

  const [committees, events, feed, pending] = await Promise.all([
    api.get("/api/committees"),
    fetchEvents(year, month, committeeId),
    api.get("/api/calendar/feed-url").catch(() => null),
    isAdmin ? api.get("/api/calendar/pending").catch(() => []) : [],
  ]);

  const { start, end, first, last } = gridRange(year, month);
  const eventsByDate = groupByDate(events, (e) => e.date);

  const monthLabel = first.toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });

  const cells = [];
  for (let d = new Date(start); d <= end; d.setUTCDate(d.getUTCDate() + 1)) {
    const iso = toISODate(d);
    const inMonth = d >= first && d <= last;
    const isToday = iso === toISODate(today);
    const dayEvents = eventsByDate.get(iso) || [];
    // Only approved block-outs hold a date; a requested one shows as a hollow dot like any other request.
    const isLiveBlockout = (e) => e.is_blockout && e.status === "approved";
    const hasBlockout = dayEvents.some(isLiveBlockout);
    const dotEvents = dayEvents.filter((e) => !isLiveBlockout(e));

    cells.push(`
      <div class="cal-cell ${inMonth ? "" : "cal-cell-outside"} ${isToday ? "cal-cell-today" : ""} ${
      selectedDate === iso ? "cal-cell-selected" : ""
    }" data-date="${iso}">
        <div class="cal-daynum">${d.getUTCDate()}</div>
        <div class="cal-dots">
          ${hasBlockout ? `<span class="cal-blockout" title="Block-out date" aria-label="Block-out date">&#9888;</span>` : ""}
          ${dotEvents
            .slice(0, 3)
            .map((e) => {
              const color = e.committee_color || "var(--text-muted)";
              return e.status === "approved"
                ? `<span class="cal-dot" style="background:${color}"></span>`
                : `<span class="cal-dot cal-dot-request" style="border-color:${color}" title="Waiting for approval"></span>`;
            })
            .join("")}
        </div>
      </div>
    `);
  }

  root.innerHTML = `
    <h1>Calendar</h1>
    <div class="cal-toolbar">
      <button type="button" class="cal-action-btn" id="cal-blockouts">${ICON_WARNING}<span>Block-out dates</span></button>
      ${
        isAdmin
          ? `<button type="button" class="cal-action-btn" id="cal-pending">${ICON_CLOCK}<span>Awaiting approval${
              pending.length ? ` (${pending.length})` : ""
            }</span></button>`
          : ""
      }
      ${
        feed
          ? `<button type="button" class="cal-action-btn" id="cal-subscribe" title="Subscribe from your phone's calendar app">${ICON_CALENDAR_PLUS}<span>Subscribe</span></button>`
          : ""
      }
    </div>

    <div class="chip-row">
      <div class="chip ${!committeeId ? "active" : ""}" data-committee="">All</div>
      ${committees
        .map(
          (c) =>
            `<div class="chip ${committeeId == c.id ? "active" : ""}" data-committee="${c.id}">${escapeHtml(c.name)}</div>`
        )
        .join("")}
    </div>

    <div class="cal-nav">
      <button type="button" class="cal-nav-btn" id="cal-prev" aria-label="Previous month">&larr; Prev</button>
      <h2>${monthLabel}</h2>
      <button type="button" class="cal-nav-btn" id="cal-next" aria-label="Next month">Next &rarr;</button>
    </div>

    <div class="cal-grid cal-grid-header">
      ${DAY_LABELS.map((l) => `<div class="cal-headcell">${l}</div>`).join("")}
    </div>
    <div class="cal-grid">${cells.join("")}</div>

    <div id="cal-day-panel" style="margin-top:16px"></div>

    <div class="fab">
      <a class="btn" id="cal-add-event">${addingEvent ? "Cancel" : isAdmin ? "+ Add Event" : "+ Request a date"}</a>
    </div>
  `;

  root.querySelector("#cal-prev").addEventListener("click", () => {
    const prev = new Date(Date.UTC(year, month - 1, 1));
    renderCalendar(root, user, { year: prev.getUTCFullYear(), month: prev.getUTCMonth(), committeeId });
  });
  root.querySelector("#cal-next").addEventListener("click", () => {
    const next = new Date(Date.UTC(year, month + 1, 1));
    renderCalendar(root, user, { year: next.getUTCFullYear(), month: next.getUTCMonth(), committeeId });
  });
  root.querySelectorAll("[data-committee]").forEach((chip) => {
    chip.addEventListener("click", () => {
      renderCalendar(root, user, { year, month, committeeId: chip.dataset.committee || null, selectedDate });
    });
  });
  root.querySelectorAll(".cal-cell").forEach((cell) => {
    cell.addEventListener("click", () => {
      // Selecting a day always shows that day's view, closing any open add-event form.
      renderCalendar(root, user, { year, month, committeeId, selectedDate: cell.dataset.date });
    });
  });
  root.querySelector("#cal-subscribe")?.addEventListener("click", () => {
    renderSubscribePanel(openModal("Subscribe from your calendar app"), feed.url);
  });
  root.querySelector("#cal-blockouts").addEventListener("click", () => {
    renderBlockoutPanel(openModal("Block-out dates"));
  });
  root.querySelector("#cal-pending")?.addEventListener("click", () => {
    renderPendingPanel(openModal("Awaiting approval"), pending, (target) => {
      const d = new Date(target.date + "T00:00:00Z");
      renderCalendar(root, user, { year: d.getUTCFullYear(), month: d.getUTCMonth(), committeeId, selectedDate: target.date });
    }, () => renderCalendar(root, user, { year, month, committeeId, selectedDate }));
  });
  root.querySelector("#cal-add-event")?.addEventListener("click", () => {
    renderCalendar(root, user, { year, month, committeeId, selectedDate, addingEvent: !addingEvent });
  });

  if (addingEvent) {
    renderEventForm(root.querySelector("#cal-day-panel"), user, committees, selectedDate, () =>
      renderCalendar(root, user, { year, month, committeeId, selectedDate, addingEvent: false })
    );
  } else if (selectedDate) {
    renderDayPanel(
      root.querySelector("#cal-day-panel"),
      selectedDate,
      eventsByDate.get(selectedDate) || [],
      user,
      () => renderCalendar(root, user, { year, month, committeeId, selectedDate })
    );
  }
}

async function fetchEvents(year, month, committeeId) {
  const { start, end } = gridRange(year, month);
  const query = new URLSearchParams({ start: toISODate(start), end: toISODate(end) });
  if (committeeId) query.set("committee_id", committeeId);
  return api.get(`/api/calendar?${query}`);
}

function renderSubscribePanel(panel, url) {
  panel.innerHTML = `
    <p class="cal-modal-note">Add this URL as a subscribed calendar in Google Calendar, Apple Calendar, or Outlook.
    New events show up automatically, though it may take a few hours to refresh.</p>
    <input type="text" class="cal-url-input" readonly value="${escapeHtml(url)}" onclick="this.select()" />
    <button class="btn" id="cal-copy-url">Copy link</button>
  `;
  panel.querySelector("#cal-copy-url").addEventListener("click", async (e) => {
    try {
      await navigator.clipboard.writeText(url);
      e.target.textContent = "Copied!";
      setTimeout(() => (e.target.textContent = "Copy link"), 1500);
    } catch {
      /* clipboard API unavailable; the input above is selectable as a fallback */
    }
  });
}

async function renderBlockoutPanel(panel) {
  panel.innerHTML = `<div class="loading">Loading…</div>`;
  let blockouts;
  try {
    blockouts = await api.get("/api/calendar/blockouts");
  } catch (err) {
    panel.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    return;
  }
  panel.innerHTML = `
    <p class="cal-modal-note">No other CCA should hold an event on these dates. A proposal on one of them is flagged for review.</p>
    ${
      blockouts.length
        ? blockouts
            .map((b) => {
              const when = new Date(b.date + "T00:00:00").toLocaleDateString(undefined, {
                weekday: "short",
                day: "numeric",
                month: "short",
                year: "numeric",
              });
              return `
        <div class="cal-blockout-row">
          <div>
            <div class="title">${escapeHtml(b.title)}</div>
            <div class="meta">${when}</div>
          </div>
          <span class="badge" style="background:${b.committee_color}20; color:${b.committee_color}">${escapeHtml(b.committee_name)}</span>
        </div>`;
            })
            .join("")
        : `<p class="cal-modal-note">No upcoming block-out dates.</p>`
    }
  `;
}

function groupByDate(items, keyFn) {
  const map = new Map();
  for (const item of items) {
    const key = keyFn(item);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(item);
  }
  return map;
}

const STATUS_BADGE = {
  pending: { label: "Pending", bg: "var(--amber-bg)", fg: "var(--amber-text)" },
  sent_back: { label: "Sent back", bg: "var(--red-bg)", fg: "var(--red-text)" },
};

function statusBadge(e) {
  const s = STATUS_BADGE[e.status];
  return s ? `<span class="badge" style="background:${s.bg}; color:${s.fg}">${s.label}</span>` : "";
}

// Asks for the optional note, then sends the date back. Cancel on the prompt aborts.
async function sendBack(id) {
  const note = prompt("Note for the CCA (optional)", "");
  if (note === null) return false;
  await api.post(`/api/calendar/${id}/send-back`, { note: note.trim() || null });
  return true;
}

function renderPendingPanel(panel, pending, jumpTo, refresh) {
  if (!pending.length) {
    panel.innerHTML = `<p class="cal-modal-note">Nothing is waiting for approval.</p>`;
    return;
  }
  panel.innerHTML = `
    <p class="cal-modal-note">Dates your CCAs requested. Only they and admins can see these until you approve.</p>
    ${pending
      .map(
        (e) => `
      <div class="cal-blockout-row" data-pending-id="${e.id}" style="flex-wrap:wrap">
        <div>
          <div class="title">${e.is_blockout ? "&#9888; " : ""}${escapeHtml(e.title)}${e.is_blockout ? " (block-out)" : ""}</div>
          <div class="meta">${e.date} · ${escapeHtml(e.committee_name)}</div>
        </div>
        <div class="btn-row">
          <button class="btn" style="width:auto; padding:6px 14px;" data-approve="${e.id}">Approve</button>
          <button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-view="${e.id}">View / edit</button>
          <button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-send-back="${e.id}">Send back</button>
        </div>
      </div>`
      )
      .join("")}
  `;
  const close = () => {
    document.querySelector(".cal-modal")?.remove();
    refresh();
  };
  panel.querySelectorAll("[data-approve]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await api.post(`/api/calendar/${btn.dataset.approve}/approve`, {});
      close();
    })
  );
  panel.querySelectorAll("[data-send-back]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      if (await sendBack(btn.dataset.sendBack)) close();
      else btn.disabled = false;
    })
  );
  panel.querySelectorAll("[data-view]").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelector(".cal-modal")?.remove();
      jumpTo(pending.find((e) => e.id === Number(btn.dataset.view)));
    })
  );
}

function renderDayPanel(panel, dateStr, events, user, refresh) {
  const isAdmin = user.role === "admin";

  panel.innerHTML = `
    <h3>${dateStr}</h3>
    ${
      events.length
        ? events
            .map((e) => {
              // A member may act on a request until it is approved; an approved date is the admin's.
              const canResubmit = !isAdmin && e.status === "sent_back";
              const canDelete = isAdmin || e.status !== "approved";
              return `
        <div class="card" data-event-id="${e.id}">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <div class="title">${e.is_blockout ? "&#9888; " : ""}${escapeHtml(e.title)}${e.is_blockout ? " (block-out)" : ""}</div>
            <div style="display:flex; gap:6px; flex-wrap:wrap; justify-content:flex-end;">
              ${statusBadge(e)}
              <span class="badge" style="background:${e.committee_color}20; color:${e.committee_color}">${escapeHtml(e.committee_name)}</span>
            </div>
          </div>
          ${e.description ? `<p>${escapeHtml(e.description)}</p>` : ""}
          ${
            e.changes?.length
              ? `<div class="cal-notice">
                   <strong>An admin edited this request</strong>
                   ${e.changes
                     .map(
                       (c) =>
                         `<div>${escapeHtml(c.field)}: <s>${escapeHtml(c.before)}</s> &rarr; <strong>${escapeHtml(c.after)}</strong></div>`
                     )
                     .join("")}
                   <button class="btn btn-secondary" style="width:auto; padding:6px 14px; margin-top:8px;" data-dismiss="${e.id}">Got it</button>
                 </div>`
              : ""
          }
          ${e.status === "sent_back" && e.review_note ? `<div class="cal-note"><strong>Sent back:</strong> ${escapeHtml(e.review_note)}</div>` : ""}
          ${e.status === "approved" && (isAdmin || isMemberOf(user, e.committee_id)) ? `<div data-linked-slot="${e.id}"></div>` : ""}
          <div class="btn-row" style="margin-top:8px">
            ${isAdmin && e.status !== "approved" ? `<button class="btn" style="width:auto; padding:6px 14px;" data-approve-event="${e.id}">Approve</button>` : ""}
            ${isAdmin || canResubmit ? `<button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-edit-event="${e.id}">${canResubmit ? "Edit and resubmit" : "Edit"}</button>` : ""}
            ${isAdmin && e.status !== "sent_back" ? `<button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-send-back="${e.id}">Send back</button>` : ""}
            ${canDelete ? `<button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-delete-event="${e.id}">${isAdmin ? "Delete" : "Delete request"}</button>` : ""}
          </div>
          <div class="edit-slot" data-edit-slot-for="${e.id}"></div>
        </div>`;
            })
            .join("")
        : `<p>Nothing scheduled this day.</p>`
    }
  `;

  panel.querySelectorAll("[data-linked-slot]").forEach((slot) => {
    const event = events.find((e) => e.id === Number(slot.dataset.linkedSlot));
    renderLinkedProposals(slot, event, user, refresh);
  });

  const act = (selector, fn) =>
    panel.querySelectorAll(selector).forEach((btn) =>
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await fn(btn);
        } catch (err) {
          btn.disabled = false;
          alert(err.message);
        }
      })
    );

  act("[data-dismiss]", async (btn) => {
    await api.post(`/api/calendar/${btn.dataset.dismiss}/dismiss-changes`, {});
    refresh();
  });
  act("[data-approve-event]", async (btn) => {
    await api.post(`/api/calendar/${btn.dataset.approveEvent}/approve`, {});
    refresh();
  });
  act("[data-send-back]", async (btn) => {
    if (await sendBack(btn.dataset.sendBack)) refresh();
    else btn.disabled = false;
  });
  act("[data-delete-event]", async (btn) => {
    if (!confirm(isAdmin ? "Delete this event? This can't be undone." : "Delete this request?")) {
      btn.disabled = false;
      return;
    }
    await api.delete(`/api/calendar/${btn.dataset.deleteEvent}`);
    refresh();
  });
  panel.querySelectorAll("[data-edit-event]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const event = events.find((e) => e.id === Number(btn.dataset.editEvent));
      renderEventEditForm(panel.querySelector(`[data-edit-slot-for="${event.id}"]`), event, !isAdmin, refresh);
    });
  });
}

function isMemberOf(user, committeeId) {
  return (user.committees || []).some((c) => c.id === committeeId);
}

// On an approved date: the one proposal planned on it (if any), with Unlink, or a picker
// to link one. For admins, "nothing planned" also tells them deleting the date orphans nothing.
function renderLinkedProposals(slot, event, user, refresh) {
  const isAdmin = user.role === "admin";
  const linked = event.linked_proposal;
  slot.innerHTML = `
    <div class="cal-linked">
      <div style="font-size:13px; color:var(--text-muted);">
        ${
          linked
            ? `<strong style="color:var(--text)">Planned proposal:</strong> ${escapeHtml(linked.title)}`
            : isAdmin
              ? "No proposal planned on this date."
              : "No proposal linked yet."
        }
      </div>
      ${
        // Members can only unlink while the proposal is still editable (the server enforces it too).
        linked && !isAdmin && !["draft", "needs_action"].includes(linked.status)
          ? ""
          : `<button class="btn btn-secondary" style="width:auto; padding:6px 14px; margin-top:6px;" data-link-proposal>${
              linked ? "Unlink" : "Link a proposal"
            }</button>`
      }
      <div data-link-picker></div>
    </div>`;
  const button = slot.querySelector("[data-link-proposal]");
  if (!button) return;
  if (linked) {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await api.delete(`/api/proposals/${linked.id}/calendar-link`);
        refresh();
      } catch (err) {
        button.disabled = false;
        slot.querySelector("[data-link-picker]").innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
      }
    });
    return;
  }
  button.addEventListener("click", async (e) => {
    const picker = slot.querySelector("[data-link-picker]");
    if (picker.innerHTML) {
      picker.innerHTML = "";
      return;
    }
    e.target.disabled = true;
    try {
      const proposals = await api.get(`/api/calendar/${event.id}/linkable-proposals`);
      picker.innerHTML = proposals.length
        ? proposals
            .map(
              (p) => `
          <div class="cal-blockout-row">
            <div>
              <div class="title">${escapeHtml(p.title)}</div>
              <div class="meta">${p.event_date ? `Currently ${p.event_date}` : "No date yet"} · ${p.status.replaceAll("_", " ")}</div>
            </div>
            <button class="btn" style="width:auto; padding:6px 14px;" data-pick-proposal="${p.id}">Link</button>
          </div>`
            )
            .join("")
        : `<p class="cal-modal-note">No open proposals from this CCA to link.</p>`;
      picker.querySelectorAll("[data-pick-proposal]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            await api.post(`/api/proposals/${btn.dataset.pickProposal}/calendar-link`, { calendar_event_id: event.id });
            refresh();
          } catch (err) {
            btn.disabled = false;
            picker.insertAdjacentHTML("beforeend", `<div class="error-banner">${escapeHtml(err.message)}</div>`);
          }
        })
      );
    } finally {
      e.target.disabled = false;
    }
  });
}

// `resubmit` is true when a member is fixing a date an admin sent back: saving also resubmits it.
function renderEventEditForm(slot, event, resubmit, refresh) {
  slot.innerHTML = `
    <form class="edit-event-form" style="margin-top:12px">
      <div class="field">
        <label>Title</label>
        <input type="text" name="title" value="${escapeHtml(event.title)}" required />
      </div>
      <div class="field">
        <label>Description</label>
        <textarea name="description">${escapeHtml(event.description)}</textarea>
      </div>
      <div class="field">
        <label>Date</label>
        <input type="date" name="date" value="${event.date}" required />
      </div>
      <label class="field" style="display:flex; gap:8px; align-items:center;">
        <input type="checkbox" name="is_blockout" ${event.is_blockout ? "checked" : ""} style="width:auto" />
        Block-out date (other CCAs shouldn't hold events on it)
      </label>
      <div id="edit-event-error"></div>
      <button type="submit" class="btn">${resubmit ? "Save and resubmit" : "Save Changes"}</button>
    </form>
  `;

  slot.querySelector(".edit-event-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errorEl = slot.querySelector("#edit-event-error");
    try {
      await api.patch(`/api/calendar/${event.id}`, {
        title: e.target.title.value.trim(),
        description: e.target.description.value.trim() || null,
        event_date: e.target.date.value,
        is_blockout: e.target.is_blockout.checked,
      });
      if (resubmit) await api.post(`/api/calendar/${event.id}/resubmit`, {});
      refresh();
    } catch (err) {
      errorEl.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    }
  });
}

function renderEventForm(panel, user, committees, selectedDate, onSaved) {
  const isAdmin = user.role === "admin";
  panel.innerHTML = `
    <form id="event-form" class="card">
      <h3>${isAdmin ? "New Event" : "Request a date"}</h3>
      ${
        isAdmin
          ? ""
          : `<p class="cal-modal-note">An admin approves it before it shows for everyone. Until then only your CCA and admins see it.</p>`
      }
      <div class="field">
        <label for="ev-title">Title</label>
        <input type="text" id="ev-title" required />
      </div>
      <div class="field">
        <label for="ev-description">Description</label>
        <textarea id="ev-description"></textarea>
      </div>
      <div class="field">
        <label for="ev-date">Date</label>
        <input type="date" id="ev-date" value="${selectedDate || ""}" required />
      </div>
      ${
        isAdmin
          ? `<div class="field">
               <label for="ev-committee">Committee</label>
               <select id="ev-committee" required>
                 ${committees.map((c) => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join("")}
               </select>
             </div>`
          : ""
      }
      <label class="field" style="display:flex; gap:8px; align-items:center;">
        <input type="checkbox" id="ev-blockout" style="width:auto" />
        Block-out date (other CCAs shouldn't hold events on it)
      </label>
      <div id="event-error"></div>
      <button type="submit" class="btn">${isAdmin ? "Add Event" : "Submit for approval"}</button>
    </form>
  `;

  panel.querySelector("#event-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errorEl = panel.querySelector("#event-error");
    try {
      await api.post("/api/calendar", {
        title: panel.querySelector("#ev-title").value.trim(),
        description: panel.querySelector("#ev-description").value.trim() || null,
        event_date: panel.querySelector("#ev-date").value,
        committee_id: isAdmin ? Number(panel.querySelector("#ev-committee").value) : null,
        is_blockout: panel.querySelector("#ev-blockout").checked,
      });
      onSaved();
    } catch (err) {
      errorEl.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    }
  });
}
