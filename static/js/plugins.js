/* Account connections are global; approval cards remain scoped to their sender/chat. */
const pluginsPanel = (() => {
    const dialog = document.getElementById("pluginsDialog");
    const connections = document.getElementById("pluginConnections");
    const drafts = document.getElementById("pluginDrafts");
    let generation = 0;
    const scope = () => JSON.stringify([currentUser?.id, activeProjectId, threadId]);
    const element = (tag, text, className = "") => {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        node.className = className;
        return node;
    };
    async function api(path, method = "GET", body) {
        const options = {method, cache: "no-store"};
        if (body !== undefined) {
            options.headers = {"Content-Type": "application/json"};
            options.body = JSON.stringify(body);
        }
        const response = await fetch("/api/plugins" + path, options);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || data.detail || gettext("Request failed."));
        return data;
    }
    function button(label, callback, primary = false) {
        const node = element("button", label, "plugin-button " + (primary ? "plugin-button-primary" : "plugin-button-secondary"));
        node.type = "button";
        node.onclick = callback;
        return node;
    }
    function error(message) {
        document.getElementById("pluginStatus").textContent = message;
    }
    function statusLabel(status) {
        const labels = {
            pending: gettext("Awaiting approval"), awaiting_google: gettext("Google approval required"),
            running: gettext("Processing"), completed: gettext("Completed"), cancelled: gettext("Cancelled"),
            error: gettext("Failed"), needs_review: gettext("Check the result"),
            connected: gettext("Connected"), disconnected: gettext("Disconnected"), reconnect: gettext("Reconnect required"),
        };
        return labels[status] || status;
    }
    function reset() {
        generation++;
        connections.replaceChildren();
        drafts.replaceChildren();
        if (dialog.open) dialog.close();
    }
    function continueChat(action) {
        if (dialog.open) dialog.close();
        window.dispatchEvent(new CustomEvent("plugin-resume", {detail: {
            actionId: action.id, threadId, projectId: activeProjectId, userId: currentUser?.id,
        }}));
    }
    function render(action) {
        const card = element("article", undefined, "plugin-preview");
        card.dataset.status = action.status;
        const header = element("header", undefined, "plugin-preview-header");
        header.append(element("h4", action.preview.title), element("span", action.plugin));
        card.append(header, element("p", statusLabel(action.status), "plugin-preview-status"));
        for (const field of action.preview.fields || []) {
            card.append(element("small", field.label), element("pre", field.value));
        }
        const footer = element("footer", undefined, "plugin-preview-footer");
        const ticket = scope();
        async function decide(body) {
            card.querySelectorAll("button").forEach(node => node.disabled = true);
            try {
                const result = await api(`/${action.plugin}/actions/${action.id}/decision`, "POST", body);
                if (ticket !== scope()) return;
                card.replaceWith(render(result));
                if (result.status === "completed" && result.tool === "list_calendars") {
                    await api(`/google_calendar/calendars?approval_id=${result.id}`);
                    if (ticket === scope()) await open();
                }
                if (result.can_resume) continueChat(result);
                if (result.status === "cancelled" && action.status === "awaiting_google") await refreshActions();
            } catch (exc) {
                if (ticket === scope()) {
                    error(exc.message);
                    card.querySelectorAll("button").forEach(node => node.disabled = false);
                }
            }
        }
        if (action.status === "pending") {
            footer.append(button(gettext("Confirm write"), () => decide({approve: true}), true),
                          button(gettext("Cancel"), () => decide({approve: false})));
        } else if (action.status === "awaiting_google") {
            card.append(element("p", action.approval.message));
            const choices = action.approval.schema.properties?.approval_choice || {};
            if (choices.title) card.append(element("p", choices.title));
            for (const [index, choice] of (choices.enum || []).entries()) {
                footer.append(button(choices.enumNames?.[index] || choice, () => decide({choice})));
            }
        }
        if (action.status === "completed" && action.result) {
            try {
                const url = new URL(action.result);
                if (url.protocol === "https:") {
                    const link = element("a", gettext("Open result"), "plugin-button plugin-button-secondary");
                    link.href = url.href;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    footer.append(link);
                }
            } catch { card.append(element("p", action.result)); }
        } else if (action.result) card.append(element("p", action.result));
        if (action.can_resume) footer.append(button(gettext("Continue chat"), () => continueChat(action)));
        if (footer.childElementCount) card.append(footer);
        return card;
    }
    function calendarSettings(card, settings, calendars) {
        card.querySelector(".calendar-settings")?.remove();
        const group = element("div", undefined, "calendar-settings");
        const read = element("select");
        read.multiple = true;
        read.setAttribute("aria-label", gettext("Calendars to read"));
        const write = element("select");
        write.setAttribute("aria-label", gettext("Default calendar for new events"));
        for (const calendar of calendars) {
            const label = calendar.summary || calendar.id;
            const option = new Option(label, calendar.id);
            option.selected = (settings.calendar_ids || []).includes(calendar.id);
            read.add(option);
            write.add(new Option(label, calendar.id));
        }
        if (settings.write_calendar_id) write.value = settings.write_calendar_id;
        const zone = element("input");
        zone.value = settings.time_zone || calendars[0]?.timeZone || Intl.DateTimeFormat().resolvedOptions().timeZone;
        zone.setAttribute("aria-label", gettext("Time zone"));
        const label = (text, input) => {
            const node = element("label", text);
            node.append(input);
            return node;
        };
        group.append(label(gettext("Calendars to read"), read), label(gettext("Default calendar for new events"), write),
                     label(gettext("Time zone"), zone), button(gettext("Save calendar settings"), async () => {
            const ticket = scope();
            try {
                await api("/google_calendar/settings", "PUT", {calendar_ids: Array.from(read.selectedOptions, option => option.value),
                    write_calendar_id: write.value, time_zone: zone.value.trim()});
                if (ticket === scope()) error(gettext("Calendar settings saved."));
            } catch (exc) { if (ticket === scope()) error(exc.message); }
        }, true));
        card.append(group);
    }
    function connectionCard(item) {
        const card = element("section", undefined, "plugin-connection");
        card.dataset.plugin = item.id;
        const header = element("div", undefined, "plugin-identity");
        const account = element("div", undefined, "plugin-account");
        account.append(element("h3", item.name), element("p", item.account || statusLabel(item.status)));
        const controls = element("div", undefined, "plugin-connection-actions");
        const connected = item.status === "connected";
        controls.append(button(connected ? gettext("Disconnect") : gettext("Connect"), async () => {
            const ticket = scope();
            try {
                if (connected) {
                    const result = await api(`/${item.id}/connection`, "DELETE");
                    if (ticket === scope()) {
                        await open();
                        if (!result.revoked) error(gettext("Disconnected locally. Review access in the provider's settings."));
                    }
                } else {
                    const result = await api(`/${item.id}/connect`, "POST");
                    const url = new URL(result.url);
                    if (url.origin !== item.authorize_origin) throw new Error(gettext("Invalid authorization address."));
                    if (ticket === scope()) location.assign(url.href);
                }
            } catch (exc) { if (ticket === scope()) error(exc.message); }
        }, !connected));
        controls.firstChild.disabled = !item.configured && !connected;
        header.append(account, controls);
        card.append(header);
        if (!item.configured) card.append(element("p", gettext("This integration is not configured on the server.")));
        if (item.id === "google_calendar" && connected) {
            card.append(button(gettext("Choose calendars"), async () => {
                const ticket = scope();
                try {
                    const result = await api("/google_calendar/calendars");
                    if (ticket !== scope()) return;
                    if (result.action_id) await refreshActions();
                    else calendarSettings(card, item.settings, result.calendars);
                } catch (exc) { if (ticket === scope()) error(exc.message); }
            }));
            if (item.settings.calendars?.length) calendarSettings(card, item.settings, item.settings.calendars);
        }
        return card;
    }
    async function refreshActions() {
        if (!currentUser) return;
        const ticket = scope(), sequence = generation;
        const result = await api("/actions?thread_id=" + encodeURIComponent(threadId || ""));
        if (ticket === scope() && sequence === generation) drafts.replaceChildren(...result.actions.map(render));
    }
    async function open() {
        if (!currentUser) { openAuthModal("signin"); return; }
        const ticket = scope(), sequence = ++generation;
        if (!dialog.open) dialog.showModal();
        error(gettext("Loading…"));
        document.getElementById("pluginSharing").hidden = !activeProjectId;
        try {
            const catalog = await api("");
            if (ticket !== scope() || sequence !== generation) return;
            connections.replaceChildren(...catalog.plugins.map(connectionCard));
            error("");
            await refreshActions();
        } catch (exc) { if (ticket === scope()) error(exc.message); }
    }
    return {open, reset, restore: reset, async callback() {
        const url = new URL(location.href);
        const result = url.searchParams.get("connection");
        if (!url.searchParams.has("plugin") && !url.searchParams.has("notion")) return;
        url.searchParams.delete("plugin"); url.searchParams.delete("connection"); url.searchParams.delete("notion");
        history.replaceState(null, "", url);
        await open();
        if (result === "failed") error(gettext("Connection cancelled or expired. Connect again."));
    }};
})();
