const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("static/js/chat.js", "utf8");
const start = source.indexOf('    const savedModel = localStorage.getItem("selected_model");');
const end = source.indexOf('        modelSelect.addEventListener("change"', start);
const restore = source.slice(start, source.lastIndexOf('    if (modelSelect)', end));

for (const saved of ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "unknown", null, "gpt-5.5"]) {
    test(`restoring ${saved} selects an available OpenAI model`, () => {
        const values = new Map([["selected_model", saved]]);
        const modelSelect = {
            options: ["gpt-5.4-mini", "gpt-5.4", "gpt-5.5"].map(value => ({value})),
            dataset: {defaultModel: "gpt-5.4-mini"},
            value: "gpt-5.4-mini",
        };
        vm.runInNewContext(restore, {modelSelect, localStorage: {
            getItem: key => values.get(key),
            setItem: (key, value) => values.set(key, value),
        }});
        const expected = saved === "gpt-5.5" ? saved : "gpt-5.4-mini";
        assert.equal(modelSelect.value, expected);
        assert.equal(values.get("selected_model"), expected);
    });
}
