const uiLocale = document.documentElement.lang;
const uiMessages = JSON.parse(document.getElementById("i18n-messages").textContent);

function gettext(message, values = {}) {
    const translated = Object.hasOwn(uiMessages, message) ? uiMessages[message] : message;
    return translated.replace(/%\((\w+)\)s/g, (token, key) =>
        Object.hasOwn(values, key) ? values[key] : token
    );
}

document.querySelectorAll("[data-language-select]").forEach(select => {
    const previous = select.value;
    select.addEventListener("change", async () => {
        select.disabled = true;
        try {
            const response = await fetch("/api/ui-language", {
                method: "POST",
                body: new URLSearchParams({locale: select.value})
            });
            if (!response.ok) throw new Error(gettext("Could not change the interface language."));
            window.location.reload();
        } catch {
            select.value = previous;
            select.disabled = false;
            alert(gettext("Could not change the interface language."));
        }
    });
});
