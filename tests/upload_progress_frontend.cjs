/* Run the actual browser module with controlled time, DOM and HTTP chunks. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

let now = 0;
const timers = new Set();
function element() {
    const node = {children: [], isConnected: true, hidden: false, value: 0, textContent: "", attributes: {}};
    node.setAttribute = (key, value) => { node.attributes[key] = value; };
    node.append = (...children) => node.children.push(...children);
    node.appendChild = child => { node.children.push(child); return child; };
    node.classList = {add(value) { node.className += ` ${value}`; }};
    return node;
}
const settings = {intervalMs: 500, timeSeconds: 45, stages: {
    reading: {start: 5, ceiling: 19}, splitting: {start: 20, ceiling: 29},
    summarizing: {start: 30, ceiling: 79}, indexing: {start: 80, ceiling: 94},
    finalizing: {start: 95, ceiling: 99},
}};
const context = {
    window: {}, console, gettext: text => text, TextDecoder,
    performance: {now: () => now},
    setInterval: callback => { timers.add(callback); return callback; },
    clearInterval: callback => timers.delete(callback),
    document: {createElement: element, currentScript: {dataset: {settings: JSON.stringify(settings)}}},
};
vm.runInNewContext(fs.readFileSync("static/js/upload-progress.js", "utf8"), context);
const source = fs.readFileSync("static/js/chat.js", "utf8");
vm.runInNewContext(source.slice(source.indexOf("function parseSSEPart("), source.indexOf("async function sendMessage(")), context);
const ui = context.window.uploadTools;
const container = element();
const progress = ui.createProgress(container, "<file>.pdf");
assert.equal(progress.card.children[0].textContent, "<file>.pdf");
for (const [stage, limits] of Object.entries(settings.stages)) {
    ui.updateProgress(progress, {document_id: "one", stage, percent: limits.start});
    now += 1e9;
    for (const tick of timers) tick();
    assert(progress.percent >= limits.start && progress.percent <= limits.ceiling);
    assert.equal(timers.size, 1);
}
const previous = progress.percent;
ui.updateProgress(progress, {document_id: "another", stage: "reading", percent: 5});
ui.updateProgress(progress, {document_id: "one", stage: "summarizing", percent: 30});
assert.equal(progress.percent, previous);
ui.finishProgress(progress, "completed");
assert.equal(progress.bar.value, 100);
assert.equal(progress.percentLabel.textContent, "100%");
assert.equal(timers.size, 0);
ui.updateProgress(progress, {document_id: "one", stage: "reading", percent: 5});
assert.equal(progress.bar.value, 100);

for (const status of ["partial", "error", "interrupted"]) {
    const item = ui.createProgress(container, "file.pdf");
    ui.updateProgress(item, {document_id: status, stage: "summarizing", percent: 30});
    ui.finishProgress(item, status);
    assert(item.bar.value < 100);
    assert(item.bar.hidden && item.percentLabel.hidden);
    assert.equal(timers.size, 0);
}
const removed = ui.createProgress(container, "gone.pdf");
ui.updateProgress(removed, {document_id: "gone", stage: "reading", percent: 5});
removed.card.isConnected = false;
for (const tick of timers) tick();
assert.equal(timers.size, 0);
assert(removed.finished);

function response(chunks, type = "text/event-stream") {
    let index = 0;
    const reader = {
        async read() {
            const value = chunks[index++];
            if (value instanceof Error) throw value;
            return value === undefined ? {done: true} : {done: false, value};
        },
        async cancel() { reader.cancelled = true; },
        releaseLock() { reader.released = true; },
    };
    return {ok: true, headers: {get: () => type}, body: {getReader: () => reader}, reader};
}
const encode = value => new TextEncoder().encode(value);
const frame = value => `data: ${JSON.stringify(value)}\r\n\r\n`;

(async () => {
    const events = [];
    const text = ": keep-alive\r\n\r\n" + frame({upload_progress: {
        document_id: "one", stage: "reading", percent: 5,
    }}) + frame({upload_complete: {success: true, document_id: "one", source: "Tài liệu.pdf"}});
    // Every byte is a separate chunk, including UTF-8 characters and SSE delimiters.
    const streamed = response(Array.from(encode(text), value => Uint8Array.of(value)));
    const result = await ui.readResponse(streamed, event => events.push(event), context.parseSSEPart);
    assert.equal(result.source, "Tài liệu.pdf");
    assert.equal(events.length, 1);
    assert(streamed.reader.cancelled && streamed.reader.released);

    const partial = await ui.readResponse(response([encode(frame({upload_partial: {
        success: true, status: "partial", document_id: "one",
    }}))]), () => {}, context.parseSSEPart);
    assert.equal(partial.status, "partial");
    await assert.rejects(ui.readResponse(response([encode(frame({upload_error: {
        success: false, message: "publication failed",
    }}))]), () => {}, context.parseSSEPart), error => error.uploadStatus === "error" && error.message === "publication failed");
    for (const chunks of [[], [encode("data: {\"upload_complete\":" )], [new Error("network lost")]]) {
        const broken = response(chunks);
        await assert.rejects(ui.readResponse(broken, () => {}, context.parseSSEPart), error => error.uploadStatus === "interrupted");
        assert(broken.reader.released);
    }
    const legacy = response([], "application/json");
    legacy.json = async () => ({success: true, source: "old.txt"});
    assert.equal((await ui.readResponse(legacy, () => {}, context.parseSSEPart)).source, "old.txt");
    legacy.ok = false;
    legacy.json = async () => ({success: false, message: "access denied"});
    await assert.rejects(ui.readResponse(legacy, () => {}, context.parseSSEPart), error => error.uploadStatus === "error");

    // Exercise the actual sendMessage upload branch, including a failing post-upload hook.
    // A successful SSE terminal remains authoritative even if plugin setup fails later.
    let completedCard;
    let clearedAttachment = false;
    const notices = [];
    const realFinish = ui.finishProgress;
    ui.finishProgress = (card, status) => { realFinish(card, status); completedCard = card; };
    Object.assign(context, {
        uploadTools: ui, chatContainer: container, sendBtn: {disabled: false},
        messageInput: {value: ""}, pendingFile: {name: "file.pdf"}, threadId: "chat",
        activeProjectId: "", isTemporaryChat: true, isDictating: false, modelSelect: null,
        statusText: {textContent: ""}, isImageFile: () => false,
        FormData: class {append() {}},
        fetch: async (url, options) => {
            assert.equal(options.headers, undefined);
            return response([encode(frame({upload_complete: {
                success: true, document_id: "one", message: "Saved successfully",
            }}))]);
        },
        notionPanel: {version: () => 0, async afterUpload() {
            assert.equal(completedCard.bar.value, 100);
            throw new Error("Plugin setup failed");
        }},
        clearPendingAttachment() { clearedAttachment = true; },
        addMessage: (role, text) => notices.push(text),
    });
    vm.runInNewContext(source.slice(source.indexOf("async function sendMessage("),
        source.indexOf("// === KHỐI 19:")), context);
    await context.sendMessage();
    assert.equal(completedCard.bar.value, 100);
    assert.equal(timers.size, 0);
    assert.equal(notices[0], "Saved successfully\n\nPlugin setup failed");
    assert.equal(clearedAttachment, false);
    console.log("Upload stage bounds, cleanup, SSE fragmentation and terminal outcomes verified");
})().catch(error => { console.error(error); process.exitCode = 1; });
