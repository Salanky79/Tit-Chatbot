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
        sendBtn: {disabled: false}, messageInput: {value: "Summarize this file"},
        pendingFile: {name: "report.txt"}, threadId: "source-chat", activeProjectId: "project",
        currentUser: {id: "an"}, notionPanel: {version: () => 1, afterUpload: async () => {}},
        isDictating: false, isTemporaryChat: true, modelSelect: null, statusText: runtime.statusText,
        FormData: class { append() {} }, gettext: text => text, readUploadStream,
        addToolProgress: () => progress, updateUploadProgress: runtime.updateUploadProgress,
        finishUploadProgress: runtime.finishUploadProgress, clearInterval: runtime.clearInterval,
        clearPendingAttachment() { context.pendingFile = null; },
        addMessage: (...args) => messages.push(args)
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
        context.notionPanel.afterUpload = () => assert.fail("stale upload updated plugin state");
        context.fetch = async () => {
            change(context);
            context.statusText.textContent = "New context";
            return responseFor('data: {"stage":"summarizing"}\n\n'
                + 'data: {"result":{"success":true,"status":"completed"}}\n\n');
        };
        await send();
        assert.deepEqual(messages, []);
        assert.equal(context.pendingFile.name, "report.txt");
        assert.equal(context.statusText.textContent, "New context");
        assert.equal(progress.text.textContent, "Uploading attachment...");
    }
});
