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
    const response = responseFor('data: {"stage":"saving"}\r\n\r\n: keep-alive\n\n'
        + 'data: {"stage":"summarizing"}\n\n'
        + 'data: {"result":{"success":true,"status":"completed","message":"Đã tải tài liệu"}}', 1);
    const result = await readUploadStream(response, stage => stages.push(stage));
    assert.deepEqual(stages, ["saving", "summarizing"]);
    assert.equal(result.status, "completed");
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

test("partial and error progress never show the completed checkmark", () => {
    const finishSource = source.slice(source.indexOf("    function finishUploadProgress("),
        source.indexOf("    // === KHỐI 09:"));
    const finish = vm.runInNewContext(`${finishSource}\nfinishUploadProgress`, {gettext: text => text});
    for (const status of ["completed", "partial", "error"]) {
        const classes = [];
        const progress = {wrapper: {classList: {add: (...values) => classes.push(...values)}}, icon: {}, text: {}};
        finish(progress, status);
        assert.equal(progress.icon.textContent === "✓", status === "completed");
        assert.ok(classes.includes(`upload-${status}`));
        assert.notEqual(progress.icon.className, "tool-spinner");
    }
});

function senderContext() {
    const messages = [];
    const progress = {wrapper: {classList: {add() {}}}, icon: {}, text: {setAttribute() {}}};
    const context = {
        sendBtn: {disabled: false}, messageInput: {value: "Summarize this file"},
        pendingFile: {name: "report.txt"}, threadId: "source-chat", activeProjectId: "project",
        currentUser: {id: "an"}, notionPanel: {version: () => 1, afterUpload: async () => {}},
        isDictating: false, isTemporaryChat: true, modelSelect: null, statusText: {},
        FormData: class { append() {} }, gettext: text => text, readUploadStream,
        addToolProgress: () => progress, finishUploadProgress: () => {},
        clearPendingAttachment() { context.pendingFile = null; },
        addMessage: (...args) => messages.push(args)
    };
    const sendSource = source.slice(source.indexOf("    async function sendMessage("),
        source.indexOf("    // === KHỐI 19:"));
    const send = vm.runInNewContext(`${sendSource}\nsendMessage`, context);
    return {context, send, messages, progress};
}

test("partial keeps the typed question and does not start chat", async () => {
    const {context, send, messages} = senderContext();
    const paths = [];
    context.fetch = async path => {
        paths.push(path);
        return responseFor('data: {"result":{"success":true,"status":"partial","message":"Saved draft"}}\n\n');
    };
    await send();
    assert.deepEqual(paths, ["/api/upload"]);
    assert.equal(context.messageInput.value, "Summarize this file");
    assert.equal(messages[1][1], "Saved draft");
    assert.equal(context.sendBtn.disabled, false);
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
