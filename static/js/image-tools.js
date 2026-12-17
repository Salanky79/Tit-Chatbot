/* Image progress is an estimate. Timing and limits are provided by config.py. */
(() => {
    const settings = JSON.parse(document.currentScript.dataset.settings);

    function createImageProgress(botElement, event) {
        const card = document.createElement("div");
        card.className = "image-progress";
        card.setAttribute("role", "status");
        const header = document.createElement("div");
        header.className = "image-progress-header";
        const icon = document.createElement("span");
        icon.className = "image-progress-icon";
        icon.setAttribute("aria-hidden", "true");
        const label = document.createElement("div");
        label.className = "image-progress-label";
        const percent = document.createElement("span");
        percent.className = "image-progress-percent";
        header.append(icon, label, percent);
        const bar = document.createElement("progress");
        bar.max = 100;
        bar.value = 0;
        const note = document.createElement("small");
        note.textContent = gettext("Estimated progress");
        card.append(header, bar, note);
        // .message is a flex row: progress and Markdown belong in the same column.
        let body = botElement.parentElement;
        if (!body.classList.contains("image-message-body")) {
            body = document.createElement("div");
            body.className = "image-message-body";
            botElement.insertAdjacentElement("beforebegin", body);
            body.append(botElement);
        }
        body.insertBefore(card, botElement);
        return {card, icon, label, percentLabel: percent, bar, note, operation: event.operation, timer: null,
            percent: 0, stage: "preparing", finished: false};
    }

    // tiến trình tạo ảnh
    function updateImageProgress(progress, event) {
        if (progress.finished) return;
        progress.stage = event.stage;
        progress.percent = Math.max(progress.percent, event.percent);
        const render = () => {
            progress.bar.value = progress.percent;
            const label = progress.stage === "saving" ? gettext("Saving image") :
                progress.operation === "edit" ? gettext("Editing image") : gettext("Creating image");
            progress.label.textContent = label;
            progress.percentLabel.textContent = `≈ ${Math.floor(progress.percent)}%`;
        };
        if (progress.stage === "processing" && !progress.timer) {
            const started = performance.now();
            progress.timer = setInterval(() => {
                if (progress.finished || progress.stage !== "processing") return;
                const elapsed = (performance.now() - started) / 1000;
                const estimate = settings.processing + (settings.waitMax - settings.processing) *
                    (1 - Math.exp(-elapsed / settings.timeSeconds));
                progress.percent = Math.max(progress.percent, Math.min(settings.waitMax, estimate));
                render();
            }, settings.intervalMs);
        }
        render();
    }

    function finishImageProgress(progress, error = "") {
        if (progress.finished) return;
        progress.finished = true;
        clearInterval(progress.timer);
        progress.card.classList.add(error ? "failed" : "done");
        progress.icon.textContent = error ? "!" : "✓";
        // Detailed errors already appear in the assistant message; don't repeat them here.
        progress.label.textContent = error ? gettext("Image request stopped") :
            progress.operation === "edit" ? gettext("Edited image") : gettext("Generated image");
        if (!error) progress.bar.value = 100;
        progress.bar.hidden = true;
        progress.note.hidden = true;
        progress.percentLabel.hidden = true;
    }

    window.imageTools = {createImageProgress, updateImageProgress, finishImageProgress};
})();
