"""Image custom events coexist with messages, direct returns and chat history."""

import shutil
import subprocess
import os
import unittest
from unittest.mock import patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.config import get_stream_writer
from langgraph.graph import START, END, StateGraph
from langgraph.prebuilt import ToolNode

import agent
from api import chat


class ImageStreamTests(unittest.TestCase):
    def test_real_graph_custom_events_arrive_before_final_image_and_are_saved_once(self):
        @tool(response_format="content_and_artifact")
        def generate_image():
            """Generate a fixture image without network requests."""
            writer = get_stream_writer()
            writer({"image_progress": {"operation_id": "one", "stage": "processing", "percent": 15}})
            content = "![image](/api/threads/chat/images/one)"
            writer({"image_complete": {"operation_id": "one", "url": "/api/threads/chat/images/one", "content": content}})
            return content, {"kind": "image_result", "status": "completed"}

        workflow = StateGraph(agent.AgentState)
        workflow.add_node("request", lambda state: {"messages": [AIMessage(content="", tool_calls=[
            {"name": "generate_image", "args": {}, "id": "one"}])]})
        workflow.add_node("tools", ToolNode([generate_image]))
        workflow.add_node("emit_image", agent.emit_image_node)
        workflow.add_edge(START, "request")
        workflow.add_edge("request", "tools")
        workflow.add_edge("tools", "emit_image")
        workflow.add_edge("emit_image", END)
        with patch.object(chat, "save_chat_message") as save:
            events = list(chat._chat_event_generator(workflow.compile(), "chat", "user", "draw", "model", {}))
        stream = "".join(events)
        self.assertLess(stream.index("image_progress"), stream.index("image_complete"))
        self.assertIn('"done": true', stream)
        self.assertEqual(save.call_args.args[2].count("/api/threads/chat/images/one"), 1)

    def test_mixed_batch_omitted_image_is_appended_live_and_to_history(self):
        content = "![image](/api/threads/chat/images/image)"
        class FakeAgent:
            def stream(self, *args, **kwargs):
                yield "custom", {"image_complete": {"url": "/api/threads/chat/images/image", "content": content}}
                yield "messages", (AIMessageChunk(content="Other answer"), {"langgraph_node": "chatbot"})
        with patch.object(chat, "save_chat_message") as save:
            events = list(chat._chat_event_generator(FakeAgent(), "chat", "user", "draw and search", "model", {}))
        self.assertIn(content, save.call_args.args[2])
        self.assertTrue(any('"token": "\\n\\n![image]' in event for event in events))

    def test_image_error_is_terminal_and_old_results_do_not_route_next_turn(self):
        result = ToolMessage(content="No allowance", name="generate_image", tool_call_id="one",
                             artifact={"kind": "image_result", "status": "error"})
        self.assertEqual(agent.route_after_tools({"messages": [result]}), "emit_image")
        self.assertEqual(agent.emit_image_node({"messages": [result]})["messages"][0].content, "No allowance")
        self.assertEqual(agent.route_after_tools({"messages": [result, AIMessage(content="next")]}), "chatbot")
        other = ToolMessage(content="search result", name="search_uploaded_documents", tool_call_id="two")
        self.assertEqual(agent.route_after_tools({"messages": [result, other]}), "chatbot")

    def test_state_and_scope_fields_are_not_exposed_as_model_arguments(self):
        from agent_tools.images import generate_image, edit_uploaded_image
        for image_tool in (generate_image, edit_uploaded_image):
            properties = image_tool.tool_call_schema.model_json_schema()["properties"]
            self.assertNotIn("state", properties)
            self.assertNotIn("user_id", properties)
            self.assertNotIn("file_path", properties)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for the progress UI check")
    def test_progress_stops_below_100_on_error_and_clears_its_timer(self):
        script = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
let now = 0, active = new Set();
const element = () => {
    const node = {className: '', children: [], parentElement: null, setAttribute() {}};
    node.classList = {
        add(name) { node.className += ' ' + name; },
        contains(name) { return node.className.split(' ').includes(name); }
    };
    node.insertBefore = (child, before) => {
        if (child.parentElement) {
            const siblings = child.parentElement.children;
            siblings.splice(siblings.indexOf(child), 1);
        }
        node.children.splice(before ? node.children.indexOf(before) : node.children.length, 0, child);
        child.parentElement = node;
    };
    node.append = (...children) => children.forEach(child => node.insertBefore(child, null));
    node.appendChild = child => {node.insertBefore(child, null); return child;};
    Object.defineProperty(node, 'nextElementSibling', {get() {
        const siblings = node.parentElement?.children || [];
        return siblings[siblings.indexOf(node) + 1] || null;
    }});
    node.insertAdjacentElement = (position, child) => node.parentElement.insertBefore(
        child, position === 'afterend' ? node.nextElementSibling : node);
    node.closest = selector => {
        for (let current = node; current; current = current.parentElement) {
            if (current.classList.contains(selector.slice(1))) return current;
        }
        return null;
    };
    node.remove = () => {
        const siblings = node.parentElement.children;
        siblings.splice(siblings.indexOf(node), 1);
        node.parentElement = null;
    };
    return node;
};
const context = {
    window: {}, gettext: text => text, performance: {now: () => now},
    setInterval: callback => {active.add(callback); return callback;},
    clearInterval: callback => active.delete(callback),
    document: {createElement: element, currentScript: {dataset: {settings: JSON.stringify({
        intervalMs: 500, timeSeconds: 45, processing: 15, waitMax: 85
    })}}}
};
vm.runInNewContext(fs.readFileSync('static/js/image-tools.js', 'utf8'), context);
const ui = context.window.imageTools;
const row = element(), avatar = element(), bot = element();
row.className = 'message assistant';
row.append(avatar, bot);
const failed = ui.createImageProgress(bot, {operation: 'edit'});
assert.equal(row.children.length, 2); // avatar + body, not three horizontal flex items
assert.equal(bot.parentElement.className, 'image-message-body');
assert.equal(failed.card.parentElement, bot.parentElement);
assert.equal(bot.parentElement.children[0], failed.card);
bot.innerHTML = '<p>Updated Markdown</p>';
assert.equal(failed.card.parentElement, bot.parentElement); // progress is outside the replaced content
ui.updateImageProgress(failed, {stage: 'processing', percent: 15});
now = 1e9;
for (const tick of active) tick();
assert(failed.bar.value <= 85);
ui.finishImageProgress(failed, 'interrupted');
assert(failed.bar.value < 100);
assert.equal(failed.label.textContent, 'Image request stopped'); // detail remains in the chat message only
assert(failed.bar.hidden && failed.note.hidden && failed.percentLabel.hidden);
assert.equal(active.size, 0);
const success = ui.createImageProgress(bot, {operation: 'generate'});
ui.updateImageProgress(success, {stage: 'processing', percent: 15});
ui.updateImageProgress(success, {stage: 'saving', percent: 90});
for (const tick of active) tick();
assert.equal(success.bar.value, 90);
ui.finishImageProgress(success);
assert.equal(success.bar.value, 100);
assert(success.bar.hidden && success.note.hidden && success.percentLabel.hidden);
assert.equal(success.icon.textContent, '✓');
assert.equal(success.label.textContent, 'Generated image');
assert(success.card.classList.contains('done'));
assert.equal(row.children.length, 2); // subsequent results reuse the body column
assert.equal(active.size, 0);
assert(failed.bar.value < 100);
// Run the real follow-up renderer after image completion: it must not become
// another flex item beside the image body and squeeze it to a few pixels.
const chatSource = fs.readFileSync('static/js/chat.js', 'utf8');
const followups = chatSource.slice(chatSource.indexOf('function addFollowupSuggestions('),
    chatSource.indexOf('let followupAbortController'));
context.escapeHtml = text => text;
context.chatContainer = element();
context.messageInput = {focus() {}};
context.autoResize = () => {};
context.chatContainer.append(row);
vm.runInNewContext(followups, context);
assert(context.addFollowupSuggestions(['Change the background', 'Brighten the subject'], bot));
assert.equal(row.children.length, 2, 'follow-ups must stay outside the image flex row');
assert.equal(row.nextElementSibling.className, 'followup-suggestions');
assert.equal(context.chatContainer.children.length, 2);
context.addFollowupSuggestions(['New suggestion one', 'New suggestion two'], bot);
assert.equal(context.chatContainer.children.length, 2, 'replace previous suggestions instead of duplicating');
const textRow = element(), textBot = element();
textRow.className = 'message assistant';
textRow.append(element(), textBot);
context.chatContainer.append(textRow);
context.addFollowupSuggestions(['Text follow-up one', 'Text follow-up two'], textBot);
assert.equal(textRow.children.length, 2);
assert.equal(textRow.nextElementSibling.className, 'followup-suggestions');
// Late reasoning in a mixed tool turn must also stay outside the image row.
Object.assign(context, {botElement: bot, thinkingCard: null, thinkingBody: null,
    thinkingLabel: null, thinkingStartedAt: 0, thinkingTimer: null, thinkingFinalized: false});
const thinking = chatSource.slice(chatSource.indexOf('function ensureThinkingBox('),
    chatSource.indexOf('function finalizeThinkingBox('));
vm.runInNewContext(thinking, context);
context.ensureThinkingBox();
assert.equal(row.children.length, 2, 'late reasoning must stay outside the image flex row');
const rowIndex = context.chatContainer.children.indexOf(row);
assert.equal(context.chatContainer.children[rowIndex - 1].className, 'thinking-box');
context.clearInterval(context.thinkingTimer);
assert.equal(active.size, 0);
console.log('Progress lifecycle verified');
'''
        result = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
