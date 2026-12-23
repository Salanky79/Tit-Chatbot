// Exercise the actual frontend reader with network chunks, without a browser dependency.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("static/js/chat.js", "utf8");
const readerSource = source.slice(source.indexOf("    function parseSSEPart("),
    source.indexOf("    async function sendMessage("));
const readUploadStream = vm.runInNewContext(`${readerSource}\nreadUploadStream`, {
    TextDecoder, gettext: text => text, console
});
const progressSource = source.slice(source.indexOf("    function updateUploadProgress("),
    source.indexOf("    // === KHỐI 09:"));

function progressRuntime() {
    let now = 0;
    let nextId = 0;
    const timers = new Map();
    const settings = {intervalMs: 500, timeSeconds: 45, stagePercent: {
        saving: 0, extracting: 10, chunking: 25, summarizing: 30, indexing: 75, registering: 95, publishing: 98
    }};
    const context = {
        gettext: text => text, uploadProgressSettings: settings, statusText: {},
        performance: {now: () => now},
        setInterval(callback, interval) {
            assert.equal(interval, settings.intervalMs);
            const id = ++nextId;
            timers.set(id, callback);
            return id;
        },
        clearInterval: id => timers.delete(id)
    };
    const functions = vm.runInNewContext(`${progressSource}\n({updateUploadProgress, finishUploadProgress})`, context);
    return {...functions, settings, timers, statusText: context.statusText, clearInterval: context.clearInterval,
        advance(seconds) {
            now += seconds * 1000;
            for (const callback of [...timers.values()]) callback();
        }};
}

function progressElement() {
    return {wrapper: {classList: {add() {}}}, icon: {}, text: {setAttribute() {}}};
}

function responseFor(text, size = 3) {
    const bytes = new TextEncoder().encode(text);
    return new Response(new ReadableStream({
        start(controller) {
            for (let offset = 0; offset < bytes.length; offset += size) {
                controller.enqueue(bytes.slice(offset, offset + size));
            }
            controller.close();
        }
    }));
}

test("reads split frames, heartbeat, UTF-8 and a final frame without trailing newline", async () => {
    const stages = [];
    const response = responseFor('data: {"stage":"saving","percent":0}\r\n\r\n: keep-alive\n\n'
        + 'data: {"stage":"summarizing","percent":30}\n\n'
        + 'data: {"result":{"success":true,"status":"completed","percent":100,"message":"Đã tải tài liệu"}}', 1);
    const result = await readUploadStream(response, (stage, percent) => stages.push([stage, percent]));
    assert.deepEqual(stages, [["saving", 0], ["summarizing", 30]]);
    assert.equal(result.status, "completed");
    assert.equal(result.percent, 100);
    assert.equal(result.message, "Đã tải tài liệu");
});

test("preserves partial so the caller does not send a chat request", async () => {
    const result = await readUploadStream(responseFor(
        'data: {"result":{"success":true,"status":"partial","message":"Saved draft"}}\n\n'), () => {});
    assert.equal(result.status, "partial");
});

test("rejects EOF without a terminal result", async () => {
    await assert.rejects(readUploadStream(responseFor('data: {"stage":"saving"}\n\n'), () => {}),
        /result could not be confirmed/);
});

test("rejects an error terminal event", async () => {
    await assert.rejects(readUploadStream(responseFor(
        'data: {"result":{"success":false,"status":"error","message":"publish failed"}}\n\n'), () => {}),
    /publish failed/);
});

test("reads JSON permission errors before streaming starts", async () => {
    await assert.rejects(readUploadStream(Response.json({success: false, message: "Permission denied"},
        {status: 403}), () => {}), /Permission denied/);
});

test("a broken connection does not confirm an upload", async () => {
    const response = new Response(new ReadableStream({
        start(controller) { controller.error(new Error("connection reset")); }
    }));
    await assert.rejects(readUploadStream(response, () => {}), /result could not be confirmed/);
});

test("only completed reaches 100%; partial and error keep the estimate and stop the timer", () => {
    for (const status of ["completed", "partial", "error"]) {
        const runtime = progressRuntime();
        const progress = progressElement();
        runtime.updateUploadProgress(progress, "Indexing", 75, () => true);
        runtime.advance(45);
        const estimate = progress.percent;
        runtime.finishUploadProgress(progress, status, status === "completed" ? 100 : undefined);
        assert.equal(progress.icon.textContent === "✓", status === "completed");
        assert.notEqual(progress.icon.className, "tool-spinner");
        assert.equal(progress.percent, status === "completed" ? 100 : estimate);
        assert.ok(progress.text.textContent.endsWith(`${Math.floor(progress.percent)}%`));
        assert.equal(progress.text.textContent.includes("≈"), status !== "completed");
        assert.equal(runtime.timers.size, 0);
        runtime.advance(45);
        assert.equal(progress.percent, status === "completed" ? 100 : estimate);
    }
});

test("estimate advances without SSE updates and stays below the next configured milestone", () => {
    const runtime = progressRuntime();
    const progress = progressElement();
    runtime.updateUploadProgress(progress, "Summarizing", 30, () => true);
    runtime.advance(45);
    assert.ok(progress.percent > 30 && progress.percent < 75);
    assert.match(progress.text.textContent, /Summarizing — ≈ \d+%/);
    assert.equal(runtime.statusText.textContent, progress.text.textContent);
    runtime.advance(1e6);
    assert.equal(progress.percent, 74);
    runtime.updateUploadProgress(progress, "Indexing", 75, () => true);
    assert.equal(progress.percent, 75);
    assert.equal(runtime.timers.size, 1);
    runtime.advance(1e6);
    assert.equal(progress.percent, 94);
    runtime.updateUploadProgress(progress, "Publishing", 98, () => true);
    runtime.advance(1e6);
    assert.equal(progress.percent, 99);
});

test("estimate uses configured timing and bounds and never moves backward", () => {
    const runtime = progressRuntime();
    runtime.settings.timeSeconds = 10;
    runtime.settings.stagePercent.indexing = 65;
    const progress = progressElement();
    runtime.updateUploadProgress(progress, "Summarizing", 30, () => true);
    runtime.advance(10);
    assert.ok(Math.abs(progress.percent - (30 + 34 * (1 - Math.exp(-1)))) < 0.001);
    const estimate = progress.percent;
    runtime.updateUploadProgress(progress, "Summarizing", 30, () => true);
    assert.equal(progress.percent, estimate);
    runtime.advance(1e6);
    assert.equal(progress.percent, 64);
});

test("changing chat stops the timer before it writes to the new context", () => {
    const runtime = progressRuntime();
    const progress = progressElement();
    let current = true;
    runtime.updateUploadProgress(progress, "Summarizing", 30, () => current);
    runtime.advance(10);
    const percent = progress.percent;
    current = false;
    runtime.statusText.textContent = "New chat";
    runtime.advance(10);
    assert.equal(runtime.timers.size, 0);
    assert.equal(progress.percent, percent);
    assert.equal(runtime.statusText.textContent, "New chat");
});

function senderContext() {
    const messages = [];
    const progress = progressElement();
    const runtime = progressRuntime();
    const context = {
        sendBtn: {disabled: false}, messageInput: {value: "Summarize this file", style: {}, focus() {}},
        pendingFiles: [{file: {name: "report.txt", type: "text/plain"}, result: null}], threadId: "source-chat", activeProjectId: "project",
        currentUser: {id: "an"}, pluginsPanel: {open() {}},
        isDictating: false, isTemporaryChat: true, modelSelect: null, statusText: runtime.statusText,
        FormData: class { constructor() { this.items = {}; } append(key, value) { this.items[key] = value; } },
        gettext: text => text, readUploadStream, TextDecoder, parseSSEPart: vm.runInNewContext(`${readerSource}\nparseSSEPart`, {console}),
        navigator: {language: "en"}, localStorage: {removeItem() {}}, noticeText: null,
        console: {error: (...args) => assert.fail(args.map(String).join(" "))},
        addToolProgress: () => progress, updateUploadProgress: runtime.updateUploadProgress,
        finishUploadProgress: runtime.finishUploadProgress, clearInterval: runtime.clearInterval,
        clearPendingAttachment() { context.pendingFiles = []; },
        showPendingAttachments() {},
        isImageFile: file => /\.(png|jpg|jpeg|webp)$/i.test(file.name),
        addMessage: (...args) => { messages.push(args); return {dataset: {raw: ""}}; }
    };
    const sendSource = source.slice(source.indexOf("    async function sendMessage("),
        source.indexOf("    // === KHỐI 19:"));
    const send = vm.runInNewContext(`${sendSource}\nsendMessage`, context);
    return {context, send, messages, progress, runtime};
}

test("partial keeps the typed question, stage percent and does not start chat", async () => {
    const {context, send, messages, progress, runtime} = senderContext();
    const paths = [];
    context.fetch = async path => {
        paths.push(path);
        return responseFor('data: {"stage":"indexing","percent":75}\n\n'
            + 'data: {"result":{"success":true,"status":"partial","message":"Saved draft"}}\n\n');
    };
    await send();
    assert.deepEqual(paths, ["/api/upload"]);
    assert.equal(context.messageInput.value, "Summarize this file");
    assert.equal(messages[1][1], "Saved draft");
    assert.equal(context.sendBtn.disabled, false);
    assert.equal(progress.text.textContent, "Upload paused. — ≈ 75%");
    assert.equal(runtime.timers.size, 0);
});

function uploadResult(file, status = "completed") {
    return {success: true, status, source: `stored_${file.name}`, document_id: file.name,
        percent: status === "completed" ? 100 : undefined, message: status};
}

test("mixed attachments upload sequentially, then send one chat with every ID", async () => {
    const {context, send, messages} = senderContext();
    context.pendingFiles = ["report.pdf", "photo.png", "table.csv"].map(name => ({file: {name}, result: null}));
    let inFlight = 0;
    const paths = [];
    const uploaded = [];
    let chatBody;
    context.fetch = async (path, options) => {
        paths.push(path);
        if (path === "/api/upload") {
            assert.equal(inFlight++, 0);
            const file = options.body.items.file;
            uploaded.push(file.name);
            await Promise.resolve();
            inFlight--;
            return responseFor(`data: ${JSON.stringify({result: uploadResult(file)})}\n\n`);
        }
        chatBody = JSON.parse(options.body);
        assert.equal(uploaded.length, 3);
        return responseFor('data: {"done":true}\n\n');
    };
    await send();
    assert.deepEqual(paths, ["/api/upload", "/api/upload", "/api/upload", "/api/chat/stream"]);
    assert.deepEqual(chatBody.attachments.map(item => item.document_id), uploaded);
    assert.equal(chatBody.attachment_document_id, null);
    assert.match(chatBody.message, /Attached image: stored_photo.png/);
    assert.equal(messages.filter(([role]) => role === "user").length, 1);
    assert.equal(context.pendingFiles.length, 0);
});

test("continuing an approved read preserves the typed message and pending files", async () => {
    const {context, send, messages} = senderContext();
    const pending = context.pendingFiles;
    let request;
    context.fetch = async (path, options) => {
        request = {path, body: options.body};
        return responseFor('data: {"done":true}\n\n');
    };
    await send("approved-read");
    assert.equal(request.path, "/api/chat/plugin-actions/approved-read/resume");
    assert.equal(request.body, undefined);
    assert.equal(context.messageInput.value, "Summarize this file");
    assert.equal(context.pendingFiles, pending);
    assert.equal(messages.filter(([role]) => role === "user").length, 0);
});

for (const status of ["partial", "error"]) {
    test(`second upload ${status} stops the batch and preserves completed uploads for the next send`, async () => {
        const {context, send} = senderContext();
        context.pendingFiles = ["first.pdf", "second.pdf", "third.png"].map(name => ({file: {name}, result: null}));
        const entries = context.pendingFiles;
        const uploads = [];
        context.fetch = async (path, options) => {
            assert.equal(path, "/api/upload");
            const file = options.body.items.file;
            uploads.push(file.name);
            const result = uploadResult(file, file.name === "second.pdf" ? status : "completed");
            if (status === "error" && file.name === "second.pdf") result.success = false;
            return responseFor(`data: ${JSON.stringify({result})}\n\n`);
        };
        await send();
        assert.deepEqual(uploads, ["first.pdf", "second.pdf"]);
        assert.equal(entries[0].result.status, "completed");
        assert.equal(entries[2].result, null);
        assert.equal(context.messageInput.value, "Summarize this file");
        await send();
        assert.equal(uploads.length, 2); // Never silently retry partial, failed or uncertain uploads.
        context.pendingFiles = [entries[0], entries[2]]; // User removes the failed/partial file.
        context.fetch = async (path, options) => {
            if (path === "/api/upload") {
                uploads.push(options.body.items.file.name);
                return responseFor(`data: ${JSON.stringify({result: uploadResult(options.body.items.file)})}\n\n`);
            }
            assert.deepEqual(JSON.parse(options.body).attachments.map(item => item.document_id), ["first.pdf", "third.png"]);
            return responseFor('data: {"done":true}\n\n');
        };
        await send();
        assert.deepEqual(uploads, ["first.pdf", "second.pdf", "third.png"]);
    });
}

test("switching chat after the first upload prevents starting the remaining uploads", async () => {
    const {context, send} = senderContext();
    context.pendingFiles.push({file: {name: "second.pdf"}, result: null});
    let calls = 0;
    context.fetch = async () => {
        calls++;
        context.threadId = "new-chat";
        return responseFor(`data: ${JSON.stringify({result: uploadResult({name: "first.pdf"})})}\n\n`);
    };
    await send();
    assert.equal(calls, 1);
    assert.equal(context.pendingFiles[1].result, null);
});

test("picker appends mixed files, removes one chip, and clears on context reset", async () => {
    function element() {
        return {children: [], hidden: true, innerHTML: "", append(...children) { this.children.push(...children); }};
    }
    const picker = {files: [], value: ""};
    const preview = element();
    Object.defineProperty(preview, "innerHTML", {set() { this.children = []; }});
    const row = element();
    const context = {pendingFiles: [], sendBtn: {disabled: false},
        document: {getElementById: id => ({fileInput: picker, attachmentPreview: preview, attachmentRow: row})[id], createElement: element},
        gettext: text => text};
    const previewSource = source.slice(source.indexOf("    function clearPendingAttachment("), source.indexOf("    // === KHỐI 06:"));
    const pickerSource = source.slice(source.indexOf("    async function uploadFile("), source.indexOf("    async function newChat("));
    const functions = vm.runInNewContext(`${previewSource}\n${pickerSource}\n({uploadFile, clearPendingAttachment})`, context);
    picker.files = [{name: "a.pdf", type: "application/pdf"}, {name: "b.png", type: "image/png"}];
    await functions.uploadFile();
    picker.files = [{name: "c.csv", type: "text/csv"}];
    await functions.uploadFile();
    assert.equal(context.pendingFiles.length, 3);
    assert.equal(preview.children.length, 3);
    preview.children[1].children[2].onclick();
    assert.equal(context.pendingFiles.map(item => item.file.name).join(","), "a.pdf,c.csv");
    assert.equal(preview.children.length, 2);
    functions.clearPendingAttachment();
    assert.equal(context.pendingFiles.length, 0);
    assert.equal(row.hidden, true);
    assert.equal(preview.children.length, 0);
});

test("stage percent is displayed as received and completion shows 100%", async () => {
    const {context, send, progress} = senderContext();
    context.messageInput.value = "";
    let displayedStage;
    const update = context.updateUploadProgress;
    context.updateUploadProgress = (...args) => {
        update(...args);
        displayedStage = progress.text.textContent;
    };
    context.fetch = async () => responseFor('data: {"stage":"summarizing","percent":42}\n\n'
        + 'data: {"result":{"success":true,"status":"completed","percent":100,"message":"Ready"}}\n\n');
    await send();
    assert.equal(displayedStage, "Summarizing document... — ≈ 42%");
    assert.equal(progress.text.textContent, "Upload completed. — 100%");
});

test("an interrupted stream stops estimation and reports an error", async () => {
    const {context, send, progress, runtime} = senderContext();
    context.fetch = async () => responseFor('data: {"stage":"summarizing","percent":30}\n\n');
    await send();
    assert.equal(runtime.timers.size, 0);
    assert.equal(progress.text.textContent, "Upload failed. — ≈ 30%");
});

test("changing chat or account ignores the old upload's stages and result", async () => {
    for (const change of [context => { context.threadId = "another-chat"; },
        context => { context.currentUser = {id: "binh"}; }]) {
        const {context, send, messages, progress} = senderContext();
        context.fetch = async () => {
            change(context);
            context.statusText.textContent = "New context";
            return responseFor('data: {"stage":"summarizing"}\n\n'
                + 'data: {"result":{"success":true,"status":"completed"}}\n\n');
        };
        await send();
        assert.deepEqual(messages, []);
        assert.equal(context.pendingFiles[0].file.name, "report.txt");
        assert.equal(context.statusText.textContent, "New context");
        assert.equal(progress.text.textContent, "Uploading attachment...");
    }
});
