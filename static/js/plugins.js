/* Account + thread scope is captured before every async UI operation. */
const notionPanel = (() => {
    const dialog = document.getElementById("pluginsDialog");
    const status = document.getElementById("notionStatus");
    const toggle = document.getElementById("useNotion");
    const connect = document.getElementById("connectNotion");
    const disconnect = document.getElementById("disconnectNotion");
    const drafts = document.getElementById("notionDrafts");
    const chip = document.getElementById("notionChip");
    let generation = 0;
    let selection = null;
    let workspaceVersion = null;
    let provisional = false;

    function scope() {
        return JSON.stringify([currentUser?.id, activeProjectId, threadId]);
    }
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
    function select(version, isNew = false) {
        selection = version ? {scope: scope(), version} : null;
        provisional = Boolean(version && isNew);
        toggle.checked = Boolean(version);
        chip.hidden = !version;
    }
    function reset() {
        generation++;
        select(null);
        workspaceVersion = null;
        drafts.replaceChildren();
        if (dialog.open) dialog.close();
    }
    function chatPath() {
        return "/notion/chats/" + encodeURIComponent(threadId);
    }
    async function restore() {
        reset();
        if (!currentUser || !threadId) return;
        const context = scope(), ticket = generation;
        try {
            const data = await api(chatPath());
            if (context === scope() && ticket === generation) select(data.enabled ? data.version : null);
        } catch { /* Chat remains available if the plugin is offline. */ }
    }
    function element(tag, text) {
        const node = document.createElement(tag);
        node.textContent = text;
        return node;
    }
    const states = {
        pending: gettext("Awaiting approval"),
        running: gettext("Submitted; check Notion before retrying"),
        completed: gettext("Saved"),
        cancelled: gettext("Cancelled"),
        needs_review: gettext("Check the destination in Notion before retrying")
    };
    function render(action) {
        const card = document.createElement("article");
        card.className = "notion-preview";
        const preview = action.preview;
        card.append(element("h4", action.tool === "notion-create-pages" ? gettext("Create page") : gettext("Append to page")));
        card.append(element("small", preview.workspace + " · " + preview.target));
        if (preview.title) card.append(element("strong", preview.title));
        card.append(element("pre", preview.content), element("p", states[action.status] || action.status));
        if (action.status === "completed" && action.result?.startsWith("https://www.notion.so/")) {
            const link = element("a", gettext("Open in Notion"));
            link.href = action.result;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            card.append(link);
        }
        if (action.status === "pending") {
            for (const [approve, label] of [[true, gettext("Confirm write")], [false, gettext("Cancel")]]) {
                const button = element("button", label);
                button.type = "button";
                button.className = "project-tool-btn";
                button.onclick = async () => {
                    const context = scope();
                    card.querySelectorAll("button").forEach(b => b.disabled = true);
                    try {
                        const result = await api("/notion/actions/" + action.id + "/decision", "POST", {approve});
                        if (context === scope()) card.replaceWith(render(result));
                    } catch (error) {
                        if (context === scope()) {
                            await open();
                            status.textContent = error.message;
                        }
                    }
                };
                card.append(button);
            }
        }
        return card;
    }
    async function open() {
        if (!currentUser) { openAuthModal("signin"); return; }
        const context = scope(), ticket = ++generation;
        if (!dialog.open) dialog.showModal();
        status.textContent = gettext("Loading…");
        drafts.replaceChildren();
        toggle.disabled = connect.disabled = disconnect.disabled = true;
        document.getElementById("notionSharing").hidden = !activeProjectId;
        try {
            const [catalog, chat] = await Promise.all([api(""), api(chatPath())]);
            if (context !== scope() || ticket !== generation) return;
            const item = catalog.plugins.find(p => p.id === "notion");
            const connected = item.status === "connected";
            workspaceVersion = item.version;
            const keepNew = chat.new_chat && provisional && selection?.scope === context && selection.version === item.version;
            select(connected && (chat.enabled || keepNew) ? item.version : null, keepNew);
            status.textContent = item.configured ? gettext("Connect your Notion workspace.") : gettext("Notion is not configured on this server.");
            if (connected) status.textContent = item.account;
            toggle.disabled = !connected;
            connect.disabled = !item.configured;
            connect.hidden = connected;
            disconnect.hidden = item.status === "disconnected";
            disconnect.disabled = false;
            drafts.replaceChildren(...chat.actions.map(render));
        } catch (error) {
            if (ticket === generation) status.textContent = error.message;
        }
    }
    toggle.onchange = async () => {
        const context = scope(), enabled = toggle.checked;
        toggle.disabled = true;
        try {
            const data = await api(chatPath(), "PUT", {enabled, version: workspaceVersion});
            if (context === scope()) select(enabled ? workspaceVersion : null, data.new_chat);
        } catch (error) {
            if (context === scope()) { select(null); status.textContent = error.message; }
        } finally {
            if (context === scope()) toggle.disabled = false;
        }
    };
    connect.onclick = async () => {
        connect.disabled = true;
        try {
            const data = await api("/notion/connect", "POST");
            const url = new URL(data.url);
            if (url.origin !== "https://mcp.notion.com") throw new Error(gettext("Invalid Notion address."));
            location.assign(url.href);
        } catch (error) { status.textContent = error.message; connect.disabled = false; }
    };
    disconnect.onclick = async () => {
        disconnect.disabled = true;
        try {
            const result = await api("/notion/connection", "DELETE");
            select(null);
            await open();
            if (!result.revoked) status.textContent = gettext("Disconnected in Tit. Review access in Notion settings.");
        } catch (error) { status.textContent = error.message; disconnect.disabled = false; }
    };
    return {
        open, restore, reset,
        version: () => selection?.scope === scope() ? selection.version : null,
        chatSaved(version, target) {
            if (threadId === target && selection?.scope === scope() && version === selection.version) {
                provisional = false;
            }
        },
        async afterUpload(version, target) {
            if (provisional && threadId === target && selection?.scope === scope() && version === selection.version) {
                await api(chatPath(), "PUT", {enabled: true, version});
                provisional = false;
            }
        },
        async callback() {
            const url = new URL(location.href);
            const outcome = url.searchParams.get("notion");
            if (!outcome) return;
            url.searchParams.delete("notion");
            history.replaceState(null, "", url);
            await open();
            if (outcome === "failed") status.textContent = gettext("Connection cancelled or expired. Connect again.");
        }
    };
})();
