// Exercise the actual panel with a small DOM fixture and controlled HTTP responses.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
    constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ""; }
    append(...nodes) { for (const node of nodes) { node.parent = this; this.children.push(node); } }
    add(node) { this.append(node); }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    replaceWith(node) { const siblings = this.parent.children; siblings[siblings.indexOf(this)] = node; node.parent = this.parent; }
    remove() { this.parent.children = this.parent.children.filter(node => node !== this); }
    setAttribute() {}
    showModal() { this.open = true; }
    close() { this.open = false; }
    get firstChild() { return this.children[0]; }
    get childElementCount() { return this.children.length; }
    get selectedOptions() { return this.children.filter(node => node.selected); }
    querySelectorAll(selector) {
        return this.children.flatMap(node => {
            const matches = selector.startsWith(".") ? node.className.split(" ").includes(selector.slice(1))
                : selector.startsWith("[data-plugin=") ? node.dataset.plugin === selector.split('"')[1] : node.tag === selector;
            return [...(matches ? [node] : []), ...node.querySelectorAll(selector)];
        });
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}

function panelFixture(catalog = [], actions = []) {
    const nodes = Object.fromEntries(["pluginsDialog", "pluginConnections", "pluginDrafts", "pluginStatus", "pluginSharing"]
        .map(id => [id, new Element("div")]));
    const requests = [], events = [];
    const context = {
        currentUser: {id: "an"}, threadId: "shared", activeProjectId: "project", gettext: value => value,
        URL, Intl, history: {replaceState() {}}, location: {href: "https://tit.test/", assign() {}},
        document: {getElementById: id => nodes[id], createElement: tag => new Element(tag)},
        Option: function(label, value) { const node = new Element("option"); node.textContent = label; node.value = value; return node; },
        CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } },
        window: {dispatchEvent: event => events.push(event)}, openAuthModal() {},
        fetch: async (path, options) => {
            requests.push({path, ...options});
            return {ok: true, json: async () => path === "/api/plugins" ? {plugins: catalog} : {actions}};
        },
    };
    const source = fs.readFileSync("static/js/plugins.js", "utf8");
    const panel = vm.runInNewContext(`${source}\npluginsPanel`, context);
    const button = (node, label) => node.querySelectorAll("button").find(item => item.textContent === label);
    return {panel, context, nodes, requests, events, button};
}

function connection(id) {
    return {id, name: id, configured: true, status: "connected", account: `${id}@test`, settings: {}};
}

test("both connections appear without a per-chat enable request or switch", async () => {
    const {panel, nodes, requests} = panelFixture([connection("notion"), connection("google_calendar")]);
    await panel.open();
    assert.equal(nodes.pluginConnections.children.length, 2);
    assert.equal(nodes.pluginConnections.querySelectorAll("input").length, 0);
    assert.deepEqual(requests.map(item => item.path), ["/api/plugins", "/api/plugins/actions?thread_id=shared"]);
    assert.equal(nodes.pluginSharing.hidden, false);
});

test("a response for the previous user cannot populate the current user's panel", async () => {
    const {panel, context, nodes} = panelFixture();
    let resolve;
    context.fetch = () => new Promise(done => { resolve = done; });
    const opening = panel.open();
    context.currentUser = {id: "binh"};
    resolve({ok: true, json: async () => ({plugins: [connection("notion")]})});
    await opening;
    assert.equal(nodes.pluginConnections.childElementCount, 0);
    assert.equal(nodes.pluginDrafts.childElementCount, 0);
});

test("local confirmation sends only the decision for the existing action", async () => {
    const action = {id: "draft", plugin: "notion", status: "pending", preview: {title: "Notes", fields: []}};
    const {panel, context, nodes, button} = panelFixture([], [action]);
    await panel.open();
    let request;
    context.fetch = async (path, options) => {
        request = {path, body: JSON.parse(options.body)};
        return {ok: true, json: async () => ({...action, status: "completed"})};
    };
    await button(nodes.pluginDrafts, "Confirm write").onclick();
    assert.equal(request.path, "/api/plugins/notion/actions/draft/decision");
    assert.deepEqual(request.body, {approve: true});
    assert.equal(nodes.pluginDrafts.firstChild.dataset.status, "completed");
    assert.equal(button(nodes.pluginDrafts, "Confirm write"), undefined);
});

test("Google form uses provider labels and continues the original chat after approval", async () => {
    const action = {id: "read", plugin: "google_calendar", tool: "list_events", status: "awaiting_google",
        preview: {title: "Work", fields: []}, approval: {message: "Allow this calendar?", schema: {properties: {
            approval_choice: {title: "Choose access", enum: ["ALLOW_ONCE", "DENY_ONCE"], enumNames: ["Allow once", "Do not allow"]},
        }}}};
    const {panel, context, nodes, events, button} = panelFixture([], [action]);
    await panel.open();
    let body;
    context.fetch = async (path, options) => {
        body = JSON.parse(options.body);
        return {ok: true, json: async () => ({...action, status: "completed", can_resume: true})};
    };
    await button(nodes.pluginDrafts, "Allow once").onclick();
    assert.deepEqual(body, {choice: "ALLOW_ONCE"});
    assert.equal(events.length, 1);
    assert.equal(events[0].type, "plugin-resume");
    assert.equal(events[0].detail.actionId, "read");
    assert.equal(events[0].detail.userId, "an");
    assert.equal(events[0].detail.threadId, "shared");
    assert.equal(nodes.pluginsDialog.open, false);
});

test("calendar settings submit selected IDs and the explicit account time zone", async () => {
    const calendar = connection("google_calendar");
    calendar.settings = {calendar_ids: ["work"], write_calendar_id: "work", time_zone: "Asia/Ho_Chi_Minh",
        calendars: [{id: "work", summary: "Work"}, {id: "personal", summary: "Personal"}]};
    const {panel, context, nodes, button} = panelFixture([calendar]);
    await panel.open();
    let request;
    context.fetch = async (path, options) => {
        request = {path, method: options.method, body: JSON.parse(options.body)};
        return {ok: true, json: async () => ({})};
    };
    await button(nodes.pluginConnections, "Save calendar settings").onclick();
    assert.equal(request.path, "/api/plugins/google_calendar/settings");
    assert.equal(request.method, "PUT");
    assert.deepEqual(request.body, {calendar_ids: ["work"], write_calendar_id: "work", time_zone: "Asia/Ho_Chi_Minh"});
});
