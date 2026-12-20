import { api } from "../api.js";

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s ?? "";
  return div.innerHTML;
}

function prettyDate(iso) {
  return new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

// Stages a proposal's planned date can be changed in; mirrors the server. Linking moves the
// proposal's event date, which members can only edit while it is a draft or needs action.
const ADMIN_LINKABLE = ["draft", "needs_action", "in_review", "submitted"];
const MEMBER_LINKABLE = ["draft", "needs_action"];

// "Planned calendar date" card on a proposal's page: shows the linked date, explains and
// resolves a date mismatch, shows why a link was removed, and lets the CCA pick a date.
export function renderCalendarLink(slot, user, proposal, refresh) {
  const isMember = (user.committees || []).some((c) => c.id === proposal.committee_id);
  const canManage = user.role === "admin" || isMember;
  const canLink = canManage && (user.role === "admin" ? ADMIN_LINKABLE : MEMBER_LINKABLE).includes(proposal.status);
  const linked = proposal.calendar_event_id != null;

  if (!linked && !proposal.calendar_link_notice && !canLink) {
    slot.innerHTML = "";
    return;
  }

  slot.innerHTML = `
    <div class="card">
      <h3>Planned calendar date</h3>
      ${
        proposal.calendar_link_notice
          ? `<div class="cal-note"><strong>Heads up:</strong> ${escapeHtml(proposal.calendar_link_notice)}
               ${canManage ? `<div><button class="btn btn-secondary" style="width:auto; padding:6px 14px; margin-top:8px;" data-dismiss-notice>Dismiss</button></div>` : ""}
             </div>`
          : ""
      }
      ${
        linked
          ? `<p style="color:var(--text)">&#128197; <strong>${escapeHtml(proposal.calendar_event_title)}</strong> · ${prettyDate(proposal.calendar_event_date)}</p>`
          : `<p style="color:var(--text-muted)">Not linked to a planned date.</p>`
      }
      ${
        proposal.date_mismatch
          ? `<div class="blockout-warning">&#9888; ${escapeHtml(proposal.date_mismatch)}
               <div style="font-weight:400; margin-top:4px;">Fix it by using the calendar date, editing this proposal's date, or unlinking.</div>
               ${
                 canLink
                   ? `<div class="btn-row" style="margin-top:8px">
                        <button class="btn" style="width:auto; padding:6px 14px;" data-use-calendar-date>Use the calendar date</button>
                        <button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-unlink>Unlink</button>
                      </div>`
                   : `<div style="font-weight:400; margin-top:6px;">It's past the stage where you can change it. Ask an admin to fix the date.</div>`
               }
             </div>`
          : ""
      }
      ${
        canLink
          ? `<div class="btn-row">
               <button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-pick-date>${linked ? "Change planned date" : "Link to a planned date"}</button>
               ${linked && !proposal.date_mismatch ? `<button class="btn btn-secondary" style="width:auto; padding:6px 14px;" data-unlink>Unlink</button>` : ""}
             </div>`
          : ""
      }
      <div data-picker-slot></div>
      <div data-link-error></div>
    </div>`;

  const showError = (err) => {
    slot.querySelector("[data-link-error]").innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
  };
  const run = (selector, fn) =>
    slot.querySelectorAll(selector).forEach((btn) =>
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await fn();
          refresh();
        } catch (err) {
          btn.disabled = false;
          showError(err);
        }
      })
    );

  run("[data-dismiss-notice]", () => api.delete(`/api/proposals/${proposal.id}/calendar-link`));
  run("[data-unlink]", () => api.delete(`/api/proposals/${proposal.id}/calendar-link`));
  run("[data-use-calendar-date]", () =>
    api.post(`/api/proposals/${proposal.id}/calendar-link`, { calendar_event_id: proposal.calendar_event_id })
  );

  slot.querySelector("[data-pick-date]")?.addEventListener("click", async (e) => {
    const picker = slot.querySelector("[data-picker-slot]");
    if (picker.innerHTML) {
      picker.innerHTML = "";
      return;
    }
    e.target.disabled = true;
    try {
      const dates = await api.get(`/api/proposals/${proposal.id}/linkable-dates`);
      picker.innerHTML = dates.length
        ? `<p class="cal-modal-note">Approved dates of ${escapeHtml(proposal.committee_name)}. Linking sets this proposal's event date.</p>` +
          dates
            .map(
              (d) => `
          <div class="cal-blockout-row">
            <div>
              <div class="title">${d.is_blockout ? "&#9888; " : ""}${escapeHtml(d.title)}${d.is_blockout ? " (block-out)" : ""}</div>
              <div class="meta">${prettyDate(d.date)}</div>
              ${d.clash ? `<div class="blockout-warning" style="margin:6px 0 0">&#9888; ${escapeHtml(d.clash)}</div>` : ""}
            </div>
            <button class="btn" style="width:auto; padding:6px 14px;" data-pick="${d.id}" ${d.id === proposal.calendar_event_id ? "disabled" : ""}>${d.id === proposal.calendar_event_id ? "Linked" : "Link"}</button>
          </div>`
            )
            .join("")
        : `<p class="cal-modal-note">No upcoming approved dates for this CCA. Request one from the Calendar tab first.</p>`;
      picker.querySelectorAll("[data-pick]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            await api.post(`/api/proposals/${proposal.id}/calendar-link`, { calendar_event_id: Number(btn.dataset.pick) });
            refresh();
          } catch (err) {
            btn.disabled = false;
            showError(err);
          }
        })
      );
    } catch (err) {
      showError(err);
    } finally {
      e.target.disabled = false;
    }
  });
}
