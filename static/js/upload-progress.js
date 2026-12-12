/* Document uploads stream stage milestones; percentages within a stage are estimates. */
(() => {
    const settings = JSON.parse(document.currentScript.dataset.settings);

    function dispose(progress) {
        clearInterval(progress.timer);
        progress.timer = null;
        progress.finished = true;
    }

    function createProgress(container, filename) {
        const card = document.createElement("div");
        card.className = "upload-progress";
        card.setAttribute("role", "status");
        const name = document.createElement("div");
        name.className = "upload-progress-file";
        name.textContent = filename;
        const header = document.createElement("div");
        header.className = "upload-progress-header";
        const icon = document.createElement("span");
        icon.className = "upload-progress-icon";
        icon.setAttribute("aria-hidden", "true");
        const label = document.createElement("span");
        label.className = "upload-progress-label";
        label.textContent = gettext("Uploading attachment...");
        const percentLabel = document.createElement("span");
        percentLabel.className = "upload-progress-percent";
        header.append(icon, label, percentLabel);
        const bar = document.createElement("progress");
        bar.max = 100;
        bar.setAttribute("aria-label", gettext("Document processing progress"));
        const note = document.createElement("small");
        note.textContent = gettext("Estimated progress");
        note.hidden = true;
        card.append(name, header, bar, note);
        container.appendChild(card);
        container.scrollTop = container.scrollHeight;
        return {card, icon, label, percentLabel, bar, note, percent: 0,
            stage: null, documentId: null, timer: null, finished: false};
    }

    function updateProgress(progress, event) {
        if (progress.finished) return;
        if (!progress.card.isConnected) { dispose(progress); return; }
        const limits = settings.stages[event.stage];
        if (!limits || !Number.isFinite(event.percent)) return;
        if (progress.documentId && progress.documentId !== event.document_id) return;
        if (progress.stage && limits.start < settings.stages[progress.stage].start) return;
        progress.documentId = event.document_id;
        progress.stage = event.stage;
        progress.percent = Math.max(progress.percent, Math.min(limits.ceiling, event.percent));
        const labels = {
            reading: gettext("Reading document"),
            splitting: gettext("Preparing document content"),
            summarizing: gettext("Summarizing document"),
            indexing: gettext("Indexing document"),
            finalizing: gettext("Finalizing document"),
        };
        progress.label.textContent = labels[event.stage];
        progress.note.hidden = false;
        const render = () => {
            progress.bar.value = progress.percent;
            progress.percentLabel.textContent = `≈ ${Math.floor(progress.percent)}%`;
        };
        clearInterval(progress.timer);
        const started = performance.now();
        const initial = progress.percent;
        progress.timer = setInterval(() => {
            if (!progress.card.isConnected) { dispose(progress); return; }
            const elapsed = (performance.now() - started) / 1000;
            const estimate = initial + (limits.ceiling - initial) *
                (1 - Math.exp(-elapsed / settings.timeSeconds));
            progress.percent = Math.max(progress.percent, Math.min(limits.ceiling, estimate));
            render();
        }, settings.intervalMs);
        render();
    }

    function finishProgress(progress, status) {
        if (progress.finished) return;
        dispose(progress);
        const completed = status === "completed";
        progress.card.classList.add(completed ? "done" : status === "partial" ? "partial" : "failed");
        progress.icon.textContent = completed ? "✓" : "!";
        progress.label.textContent = completed ? gettext("Document ready") :
            status === "partial" ? gettext("Document saved; summary incomplete") :
            status === "interrupted" ? gettext("Upload connection lost; the result is unknown.") : gettext("Upload failed.");
        progress.note.hidden = true;
        progress.bar.hidden = !completed;
        progress.percentLabel.hidden = !completed;
        if (completed) {
            progress.percent = progress.bar.value = 100;
            progress.percentLabel.textContent = "100%";
        }
    }

    function uploadError(message, status = "error") {
        const error = new Error(message);
        error.uploadStatus = status;
        return error;
    }

    async function readResponse(response, onProgress, parseSSEPart) {
        if (!response.headers.get("content-type")?.includes("text/event-stream")) {
            const result = await response.json();
            if (!response.ok || !result.success) throw uploadError(result.message || gettext("Upload failed."));
            return result;
        }
        if (!response.ok || !response.body) throw uploadError(gettext("Upload failed."));
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let terminal = null;
        const consume = text => {
            buffer += text;
            let separator;
            while ((separator = /\r?\n\r?\n/.exec(buffer))) {
                const part = buffer.slice(0, separator.index);
                buffer = buffer.slice(separator.index + separator[0].length);
                const event = parseSSEPart(part);
                if (!event || terminal) continue;
                if (event.upload_progress) onProgress(event.upload_progress);
                for (const type of ["upload_complete", "upload_partial", "upload_error"]) {
                    if (event[type]) terminal = {type, result: event[type]};
                }
            }
        };
        try {
            while (!terminal) {
                const {value, done} = await reader.read();
                consume(done ? decoder.decode() : decoder.decode(value, {stream: true}));
                if (done) break;
            }
            if (!terminal) throw uploadError(gettext("Upload connection lost; the result is unknown."), "interrupted");
            if (terminal.type === "upload_error" || !terminal.result.success) {
                throw uploadError(terminal.result.message || gettext("Upload failed."));
            }
            return terminal.result;
        } catch (error) {
            if (!error.uploadStatus) error.uploadStatus = "interrupted";
            throw error;
        } finally {
            try { await reader.cancel(); } catch (_) { /* The connection may already be closed. */ }
            reader.releaseLock();
        }
    }

    window.uploadTools = {createProgress, updateProgress, finishProgress, readResponse};
})();
