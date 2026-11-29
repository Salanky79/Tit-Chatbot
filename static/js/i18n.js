const uiLocale = document.documentElement.lang;
const uiMessages = JSON.parse(document.getElementById("i18n-messages").textContent);

function gettext(message, values = {}) {
    const translated = Object.hasOwn(uiMessages, message) ? uiMessages[message] : message;
    return translated.replace(/%\((\w+)\)s/g, (token, key) =>
        Object.hasOwn(values, key) ? values[key] : token
    );
}

document.querySelectorAll(".language-picker").forEach(picker => {
    const trigger = picker.querySelector(".language-trigger");
    const menu = picker.querySelector(".language-menu");
    const choices = Array.from(menu.querySelectorAll("[data-language-value]"));
    const error = menu.querySelector(".language-error");
    let busy = false;

    function positionMenu() {
        const rect = trigger.getBoundingClientRect();
        const width = Math.min(248, window.innerWidth - 24);
        menu.style.width = width + "px";
        menu.style.left = Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12)) + "px";
        menu.style.top = rect.bottom + 10 + "px";
    }

    menu.addEventListener("beforetoggle", event => {
        if (event.newState === "open") positionMenu();
    });
    menu.addEventListener("toggle", event => {
        const open = event.newState === "open";
        trigger.setAttribute("aria-expanded", String(open));
        if (open) {
            const selected = choices.find(choice => choice.getAttribute("aria-checked") === "true");
            (selected || choices[0]).focus();
        }
    });
    window.addEventListener("resize", () => {
        if (menu.matches(":popover-open")) positionMenu();
    });
    menu.addEventListener("keydown", event => {
        const index = choices.indexOf(document.activeElement);
        const destinations = {
            ArrowDown: (index + 1) % choices.length,
            ArrowUp: (index - 1 + choices.length) % choices.length,
            Home: 0,
            End: choices.length - 1,
        };
        if (Object.hasOwn(destinations, event.key) && !busy) {
            event.preventDefault();
            choices[destinations[event.key]].focus();
        }
    });
    choices.forEach(choice => choice.addEventListener("click", async () => {
        if (busy) return;
        if (choice.getAttribute("aria-checked") === "true") {
            menu.hidePopover();
            trigger.focus();
            return;
        }
        busy = true;
        error.hidden = true;
        menu.setAttribute("aria-busy", "true");
        choices.forEach(button => { button.disabled = true; });
        try {
            const response = await fetch("/api/ui-language", {
                method: "POST",
                body: new URLSearchParams({locale: choice.dataset.languageValue})
            });
            if (!response.ok) throw new Error();
            window.location.reload();
        } catch {
            busy = false;
            menu.removeAttribute("aria-busy");
            choices.forEach(button => { button.disabled = false; });
            error.textContent = gettext("Could not change the interface language.");
            error.hidden = false;
            if (!menu.matches(":popover-open")) menu.showPopover();
            choice.focus();
        }
    }));
    trigger.addEventListener("keydown", event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            menu.showPopover();
        }
    });
});
