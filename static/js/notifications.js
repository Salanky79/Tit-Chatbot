/* Pending Project invitations. Realtime events trigger reloads, never counters. */
class ProjectNotifications {
    constructor({onRespond, onUnauthorized}) {
        this.onRespond = onRespond;
        this.onUnauthorized = onUnauthorized;
        this.root = document.getElementById("projectNotifications");
        this.button = document.getElementById("notificationButton");
        this.badge = document.getElementById("notificationBadge");
        this.panel = document.getElementById("notificationPanel");
        this.list = document.getElementById("notificationList");
        this.status = document.getElementById("notificationStatus");
        this.retry = document.getElementById("notificationRetry");
        this.closeButton = document.getElementById("notificationClose");
        this.userId = "";
        this.version = 0;
        this.generation = 0;
        this.items = [];
        this.busy = new Set();
        this.errors = new Map();
        this.loading = false;
        this.error = "";
        this.button.addEventListener("click", () => this.toggle());
        this.closeButton.addEventListener("click", () => this.close(true));
        this.retry.addEventListener("click", () => this.load());
        document.addEventListener("pointerdown", event => {
            if (!this.root.contains(event.target)) this.close();
        });
        document.addEventListener("keydown", event => {
            if (event.key === "Escape" && !this.panel.hidden) {
                event.preventDefault();
                this.close(true);
            }
        });
    }

    setUser(userId) {
        userId = String(userId || "");
        if (this.userId === userId) return;
        this.userId = userId;
        this.generation++;
        this.version++;
        this.controller?.abort();
        this.items = [];
        this.busy.clear();
        this.errors.clear();
        this.error = "";
        this.loading = false;
        this.close();
        this.root.hidden = !userId;
        this.render();
    }

    async load() {
        const userId = this.userId;
        if (!userId) return;
        const version = ++this.version;
        this.controller?.abort();
        const controller = new AbortController();
        this.controller = controller;
        this.loading = true;
        this.error = "";
        this.render();
        try {
            const response = await fetch("/api/projects/invitations", {
                cache: "no-store", signal: controller.signal
            });
            const data = await response.json();
            if (this.userId !== userId || this.version !== version) return;
            if (response.status === 401) {
                this.setUser("");
                await this.onUnauthorized();
                return;
            }
            if (!response.ok || !data.success) throw new Error(data.error || gettext("Could not load invitations."));
            this.items = Array.from(new Map((data.invitations || []).map(item => [item._id, item])).values());
        } catch (error) {
            if (error.name !== "AbortError" && this.userId === userId && this.version === version) {
                this.error = error.message || gettext("Could not load invitations.");
            }
        } finally {
            if (this.userId === userId && this.version === version) {
                this.loading = false;
                this.render();
            }
        }
    }

    toggle() {
        if (!this.panel.hidden) { this.close(true); return; }
        this.panel.hidden = false;
        this.button.setAttribute("aria-expanded", "true");
        this.closeButton.focus();
        this.load();
    }

    close(restoreFocus = false) {
        this.panel.hidden = true;
        this.button.setAttribute("aria-expanded", "false");
        if (restoreFocus && !this.root.hidden) this.button.focus();
    }

    render() {
        clearTimeout(this.expiryTimer);
        const now = Date.now();
        this.items = this.items.filter(item => !item.expires_at || Date.parse(item.expires_at) > now);
        const count = this.items.length;
        this.badge.textContent = String(count);
        this.badge.hidden = count === 0;
        this.button.setAttribute("aria-label", gettext("Notifications: %(count)s pending invitations", {count}));
        this.status.textContent = this.error || (this.loading ? gettext("Loading invitations…") : (count ? "" : gettext("No pending invitations.")));
        this.retry.hidden = !this.error;
        this.panel.setAttribute("aria-busy", String(this.loading));
        this.list.replaceChildren();
        this.items.forEach(invitation => {
            const row = document.createElement("article");
            row.className = "notification-invitation";
            const title = document.createElement("h3");
            title.textContent = invitation.project?.name || gettext("Project invitation");
            const role = document.createElement("p");
            role.textContent = invitation.role === "editor" ? gettext("Can edit") : gettext("Chat only");
            const expiry = document.createElement("p");
            expiry.className = "notification-expiry";
            expiry.textContent = invitation.expires_at ? gettext("Expires: %(deadline)s", {
                deadline: new Date(invitation.expires_at).toLocaleString(document.documentElement.lang)
            }) : "";
            const actions = document.createElement("div");
            actions.className = "notification-actions";
            [true, false].forEach(accept => {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "project-tool-btn";
                button.textContent = accept ? gettext("Accept") : gettext("Decline");
                const generation = this.generation;
                button.disabled = this.busy.has(invitation._id);
                button.onclick = async () => {
                    if (this.generation !== generation || this.busy.has(invitation._id)) return;
                    this.busy.add(invitation._id);
                    this.errors.delete(invitation._id);
                    this.render();
                    try {
                        await this.onRespond(invitation._id, accept);
                    } catch (error) {
                        if (this.generation === generation) this.errors.set(invitation._id, error.message || gettext("Could not respond to the invitation. Please try again."));
                    } finally {
                        if (this.generation === generation) {
                            this.busy.delete(invitation._id);
                            this.render();
                        }
                    }
                };
                actions.appendChild(button);
            });
            row.append(title, role, expiry, actions);
            if (this.errors.has(invitation._id)) {
                const error = document.createElement("div");
                error.setAttribute("role", "status");
                error.textContent = this.errors.get(invitation._id);
                row.appendChild(error);
            }
            this.list.appendChild(row);
        });
        const deadlines = this.items.map(item => Date.parse(item.expires_at)).filter(Number.isFinite);
        if (deadlines.length) {
            // One deadline timer updates local UI; it never queries the DB.
            this.expiryTimer = setTimeout(() => this.render(), Math.min(2147483647, Math.max(1, Math.min(...deadlines) - now)));
        }
    }
}
