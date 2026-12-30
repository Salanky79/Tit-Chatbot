// Exercise worker SSE progress, JSON fallbacks and the subsequent chat stream.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("static/js/chat.js", "utf8");
const readerSource = source.slice(source.indexOf("    function parseSSEPart("),
    source.indexOf("    async function sendMessage("));
const readUploadResult = vm.runInNewContext(readerSource + "\nreadUploadResult", {gettext: text => text, TextDecoder});
const finishSource = source.slice(source.indexOf("    function finishUploadProgress("),
    source.indexOf("    // === KHỐI 09:"));
const finishUploadProgress = vm.runInNewContext(finishSource + "\nfinishUploadProgress", {gettext: text => text, clearInterval});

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

test("reads one JSON result and propagates validation errors", async () => {
    const result = await readUploadResult(Response.json({success: true, status: "completed"}));
    assert.equal(result.status, "completed");
    await assert.rejects(readUploadResult(Response.json({success: false, message: "Denied"}, {status: 403})), /Denied/);
});

function senderContext() {
    const messages = [];
    const progress = progressElement();
    const runtime = {statusText: {}};
    const context = {
        sendBtn: {disabled: false}, messageInput: {value: "Summarize this file", style: {}, focus() {}},
        pendingFiles: [{file: {name: "report.txt", type: "text/plain"}, result: null}], threadId: "source-chat", activeProjectId: "project",
        currentUser: {id: "an"}, pluginsPanel: {open() {}},
        isDictating: false, isTemporaryChat: true, modelSelect: null, statusText: runtime.statusText,
        FormData: class { constructor() { this.items = {}; } append(key, value) { this.items[key] = value; } },
        gettext: text => text, readUploadResult, TextDecoder, parseSSEPart: vm.runInNewContext(`${readerSource}\nparseSSEPart`, {console}),
        navigator: {language: "en"}, localStorage: {removeItem() {}}, noticeText: null,
        console: {error: (...args) => assert.fail(args.map(String).join(" "))},
        addToolProgress: () => progress,
        finishUploadProgress, clearInterval,
        clearPendingAttachment() { context.pendingFiles = []; },
        showPendingAttachments() {},
        isImageFile: file => /\.(png|jpg|jpeg|webp)$/i.test(file.name),
        addMessage: (...args) => { messages.push(args); return {dataset: {raw: ""}}; }
    };
    const updateSource = source.slice(source.indexOf("    function updateUploadProgress("),
        source.indexOf("    function finishUploadProgress("));
    context.updateUploadProgress = vm.runInNewContext(updateSource + "\nupdateUploadProgress", {
        ...context, performance, setInterval, clearInterval,
        uploadProgressSettings: {stagePercent: {queued: 0, extracting: 10, chunking: 25,
            summarizing: 30, indexing: 75, publishing: 98}, intervalMs: 500, timeSeconds: 45}
    });
    const sendSource = source.slice(source.indexOf("    async function sendMessage("),
        source.indexOf("    // === KHỐI 19:"));
    const send = vm.runInNewContext(`${sendSource}\nsendMessage`, context);
    return {context, send, messages, progress, runtime};
}

test("SSE stages survive fragmented UTF-8, CRLF, heartbeat and final EOF", async () => {
    const response = responseFor(': heartbeat\r\n\r\ndata: {"stage":"summarizing","percent":30}\r\n\r\n'
        + 'data: {"result":{"success":true,"status":"completed","message":"Đã xong"}}', 1);
    response.headers.set("content-type", "text/event-stream");
    const stages = [];
    const result = await readUploadResult(response, (stage, percent) => stages.push([stage, percent]));
    assert.deepEqual(stages, [["summarizing", 30]]);
    assert.equal(result.message, "Đã xong");
});

test("SSE EOF without a result reports an interrupted upload", async () => {
    const response = responseFor('data: {"stage":"indexing","percent":75}\n\n');
    response.headers.set("content-type", "text/event-stream");
    await assert.rejects(readUploadResult(response), /interrupted/);
});

test("SSE worker errors use the existing failure path", async () => {
    const response = responseFor('data: {"result":{"success":false,"status":"error","message":"model failed"}}\n\n');
    response.headers.set("content-type", "text/event-stream");
    await assert.rejects(readUploadResult(response), /model failed/);
});

test("SSE progress renders before completion and clears its timer", async () => {
    const {context, send, progress} = senderContext();
    context.fetch = async (path, options) => {
        assert.equal(options.headers.Accept, "text/event-stream");
        return new Response(new ReadableStream({
            start(controller) {
                controller.enqueue(new TextEncoder().encode('data: {"stage":"summarizing","percent":30}\n\n'));
                setTimeout(() => {
                    assert.match(progress.text.textContent, /Summarizing document/);
                    assert.match(progress.text.textContent, /30%/);
                    controller.enqueue(new TextEncoder().encode('data: {"result":{"success":true,"status":"partial","message":"Draft"}}\n\n'));
                    controller.close();
                }, 10);
            }
        }), {headers: {"content-type": "text/event-stream"}});
    };
    await send();
    assert.match(progress.text.textContent, /Upload paused/);
    assert.equal(progress.timer, null);
    assert.equal(context.messageInput.value, "Summarize this file");
});

test("partial keeps the typed question, does not start chat", async () => {
    const {context, send, messages, progress, runtime} = senderContext();
    const paths = [];
    context.fetch = async path => {
        paths.push(path);
        return Response.json({success: true, status: "partial", message: "Saved draft"});
    };
    await send();
    assert.deepEqual(paths, ["/api/upload"]);
    assert.equal(context.messageInput.value, "Summarize this file");
    assert.equal(messages[1][1], "Saved draft");
    assert.equal(context.sendBtn.disabled, false);
    assert.equal(progress.text.textContent, "Upload paused.");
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
            return Response.json(uploadResult(file));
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
    test(`manual send retries ${status} and reuses completed attachments`, async () => {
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
            return Response.json(result);
        };
        await send();
        assert.deepEqual(uploads, ["first.pdf", "second.pdf"]);
        assert.equal(entries[0].result.status, "completed");
        assert.equal(entries[2].result, null);
        assert.equal(context.messageInput.value, "Summarize this file");
        context.fetch = async (path, options) => {
            if (path === "/api/upload") {
                uploads.push(options.body.items.file.name);
                return Response.json(uploadResult(options.body.items.file));
            }
            assert.deepEqual(JSON.parse(options.body).attachments.map(item => item.document_id), ["first.pdf", "second.pdf", "third.png"]);
            return responseFor('data: {"done":true}\n\n');
        };
        await send();
        assert.deepEqual(uploads, ["first.pdf", "second.pdf", "second.pdf", "third.png"]);
    });
}

test("switching chat after the first upload prevents starting the remaining uploads", async () => {
    const {context, send} = senderContext();
    context.pendingFiles.push({file: {name: "second.pdf"}, result: null});
    let calls = 0;
    context.fetch = async () => {
        calls++;
        context.threadId = "new-chat";
        return Response.json(uploadResult({name: "first.pdf"}));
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

test("accepted does not send the chat or discard the question", async () => {
    const {context, send, messages} = senderContext();
    context.fetch = async path => {
        assert.equal(path, "/api/upload");
        return Response.json({success: true, status: "accepted", message: "Queued"}, {status: 202});
    };
    await send();
    assert.equal(context.messageInput.value, "Summarize this file");
    assert.equal(messages[1][1], "Queued");
});

test("changing chat or account ignores the old upload result", async () => {
    for (const change of [context => { context.threadId = "another-chat"; },
        context => { context.currentUser = {id: "binh"}; }]) {
        const {context, send, messages, progress} = senderContext();
        context.fetch = async () => {
            change(context);
            context.statusText.textContent = "New context";
            return Response.json({success: true, status: "completed"});
        };
        await send();
        assert.deepEqual(messages, []);
        assert.equal(context.pendingFiles[0].file.name, "report.txt");
        assert.equal(context.statusText.textContent, "New context");
        assert.equal(progress.text.textContent, "Processing attachment...");
    }
});
