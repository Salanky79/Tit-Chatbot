"""Mixed attachments: exact upload IDs, request isolation and existing access scopes."""

import json
import os
import unittest
from unittest.mock import Mock, patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

import agent
from agent_tools import context, documents, images
from api import chat
from evaluation.prompt_injection.harness import ScriptedModel
from services.documents import rag
from tests.rag_support import MemoryRagStore, mock_upload_jobs


class MultiFileAttachmentTests(unittest.TestCase):
    def setUp(self):
        mock_upload_jobs(self)
        self.store = MemoryRagStore()
        patcher = patch.object(rag, "get_vectorstore", return_value=self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        for variable, value in (
            (context._current_attachments, ()), (context._attachment_document_id, ""),
            (context._current_attachment_source, ""), (context._current_thread_id, "thread"),
            (context._current_user_id, "user"), (context._current_project_id, ""),
        ):
            token = variable.set(value)
            self.addCleanup(variable.reset, token)
        self.store.seed(document_id="first", source="first.pdf", chunks=["first evidence"])
        self.store.seed(document_id="second", source="second.csv", chunks=["second evidence"])
        self.store.seed(document_id="old", source="old.pdf", chunks=["unrelated evidence"])

    def seed_image(self, document_id="photo", source="photo.png", user="user", project="", thread="thread"):
        self.store.add_documents([Document(page_content="image", metadata={
            "document_id": document_id, "source": source, "record_type": "image",
            "thread_id": thread, "user_id": user, "project_id": project, "file_path": f"/unused/{document_id}.png",
        })])

    def attach(self, *ids):
        result = rag.resolve_chat_attachments([{"document_id": value} for value in ids], "thread", "user")
        context.set_current_attachments(result)
        return result

    def test_resolver_uses_stored_source_and_kind_and_preserves_selection_order(self):
        self.seed_image()
        result = rag.resolve_chat_attachments([
            {"document_id": "photo", "source": "forged.pdf", "kind": "file"},
            {"document_id": "first"}, {"document_id": "photo"},
        ], "thread", "user")
        self.assertEqual(result, [
            {"document_id": "photo", "source": "photo.png", "kind": "image"},
            {"document_id": "first", "source": "first.pdf", "kind": "file"},
        ])

    def test_resolver_rejects_other_users_chats_projects_missing_and_partial_uploads(self):
        self.store.seed(document_id="secret", user_id="binh")
        self.store.seed(document_id="other-chat", thread_id="other")
        self.store.seed(document_id="project-doc", project_id="project")
        self.store.seed(document_id="pending", ready=False)
        self.seed_image("secret-image", user="binh")
        for document_id in ("secret", "other-chat", "project-doc", "pending", "missing", "secret-image"):
            with self.subTest(document_id=document_id), self.assertRaises(ValueError):
                self.attach("first", document_id)

    def test_project_members_resolve_same_project_uploads_but_not_other_project_or_chat(self):
        self.store.seed(document_id="shared", project_id="project", user_id="an")
        self.store.seed(document_id="wrong-project", project_id="other-project")
        self.store.seed(document_id="wrong-chat", project_id="project", thread_id="other-chat")
        for member in ("an", "binh"):
            result = rag.resolve_chat_attachments([{"document_id": "shared"}], "thread", member, "project")
            self.assertEqual(result[0]["document_id"], "shared")
            for document_id in ("wrong-project", "wrong-chat"):
                with self.assertRaises(ValueError):
                    rag.resolve_chat_attachments([{"document_id": document_id}], "thread", member, "project")

    def test_search_uses_all_attached_documents_and_excludes_images_and_unrelated_files(self):
        self.seed_image()
        self.attach("first", "photo", "second")
        result = documents.search_uploaded_documents.invoke({"query": "evidence"})
        self.assertIn("first evidence", result)
        self.assertIn("second evidence", result)
        self.assertNotIn("unrelated evidence", result)
        self.assertNotIn("photo.png", result)

    def test_image_only_attachment_does_not_fall_back_to_unrelated_documents(self):
        self.seed_image()
        self.attach("photo")
        result = documents.search_uploaded_documents.invoke({"query": "evidence"})
        self.assertIn("No relevant", result)

    def test_duplicate_names_require_selection_instead_of_guessing(self):
        old = "11111111-1111-1111-1111-111111111111_report.pdf"
        new = "22222222-2222-2222-2222-222222222222_report.pdf"
        for requested in ("", "report.pdf"):
            selected, matches = documents._select_uploaded_name(
                ["unrelated.pdf", old, new], requested, attached_sources=[old, new],
            )
            self.assertIsNone(selected)
            self.assertEqual(matches, [old, new])
        self.assertEqual(documents._select_uploaded_name(
            [old, new], new, attached_sources=[old, new]), (new, []))

    def test_summary_prefers_the_single_document_among_mixed_attachments(self):
        self.seed_image()
        self.attach("first", "photo")
        with patch.object(documents, "summarize_documents", return_value=documents.SummaryResult("summary")) as summarize:
            result = documents._summarize_upload("", "auto")
        self.assertEqual(result.status, "completed")
        self.assertEqual(summarize.call_args.args[0][0].metadata["document_id"], "first")

    def test_multiple_images_require_target_and_exact_name_selects_right_image(self):
        self.seed_image()
        self.seed_image("photo2", "photo2.png")
        self.attach("photo", "photo2", "first")
        with self.assertRaises(ValueError):
            images._resolve_image("", {})
        self.assertEqual(images._resolve_image("photo2.png", {})["document_id"], "photo2")
        with patch.object(documents, "analyze_image", return_value="image answer") as analyze:
            answer = documents.analyze_uploaded_image.invoke({"question": "describe", "filename": "photo2.png"})
        self.assertIn("photo2.png", answer)
        analyze.assert_called_once()

    def test_duplicate_image_names_use_attached_id_and_never_pick_an_older_upload(self):
        self.seed_image("older", "photo.png")
        self.seed_image("current", "photo.png")
        self.attach("first", "current")
        self.assertEqual(images._resolve_image("photo.png", {})["document_id"], "current")
        with patch.object(documents, "analyze_image", return_value="answer") as analyze:
            documents.analyze_uploaded_image.invoke({"question": "describe", "filename": "photo.png"})
        analyze.assert_called_once_with("/unused/current.png", "describe")
        self.attach("older", "current")
        with self.assertRaises(ValueError):
            images._resolve_image("photo.png", {})
        with patch.object(documents, "analyze_image") as analyze:
            answer = documents.analyze_uploaded_image.invoke({"question": "describe", "filename": "photo.png"})
        self.assertIn("Which one", answer)
        analyze.assert_not_called()

    def test_mixed_summary_and_image_analysis_return_to_chatbot_to_include_both_results(self):
        self.seed_image()
        self.attach("first", "photo")
        state = {"messages": [
            ToolMessage(content="summary", name=agent.SUMMARY_TOOL_NAME, tool_call_id="one",
                        artifact={"kind": "document_summary", "status": "completed"}),
            ToolMessage(content="image description", name="analyze_uploaded_image", tool_call_id="two"),
        ]}
        with patch.object(agent, "SUMMARY_DIRECT_RETURN", True):
            self.assertEqual(agent.route_after_tools(state), "chatbot")

    def test_attachment_list_survives_stream_yields_and_resets_next_turn(self):
        attachments = self.attach("first", "second")
        observed = []
        class FakeAgent:
            def stream(self, *args, **kwargs):
                for text in ("one", "two"):
                    observed.append(context.get_current_attachments())
                    yield "messages", (AIMessageChunk(content=text), {"langgraph_node": "chatbot"})
        with patch.object(chat, "save_chat_message"):
            list(chat._chat_event_generator(FakeAgent(), "thread", "user", "question", "model", {}, attachments=attachments))
            list(chat._chat_event_generator(FakeAgent(), "thread", "user", "next", "model", {}))
        self.assertEqual(observed, [attachments, attachments, [], []])

    def test_verified_attachment_catalog_is_reference_data_in_actual_graph(self):
        attachments = self.attach("first", "second")
        model = ScriptedModel(final_answer="answer")
        with patch.object(agent, "create_openai_model", return_value=model), \
                patch.object(agent, "get_client", return_value=None), \
                patch.object(agent, "MongoDBSaver", side_effect=lambda **kw: InMemorySaver()):
            graph = agent.build_agent("gpt-6-luna")
            graph.invoke({"messages": [HumanMessage("compare files")]}, {"configurable": {"thread_id": "catalog"}})
        packets = [json.loads(message.content) for message in model.seen[0][1:-1]]
        packet = next(item for item in packets if item["source"] == "current_attachments")
        self.assertEqual(packet["kind"], "untrusted_reference")
        self.assertEqual(packet["content"], attachments)

    def test_http_validates_attachment_ids_before_saving_or_running_agent(self):
        app = FastAPI()
        app.include_router(chat.router, prefix="/api")
        seen = []
        class FakeAgent:
            def stream(self, *args, **kwargs):
                seen.append(context.get_current_attachments())
                yield "messages", (AIMessageChunk(content="answer"), {"langgraph_node": "chatbot"})
        with TestClient(app) as client, \
                patch.object(chat, "get_current_user", return_value={"id": "user"}) as user, \
                patch.object(chat, "get_conversation", return_value={"thread_id": "thread", "user_id": "user"}), \
                patch.object(chat, "create_or_update_conversation"), \
                patch.object(chat, "get_agent", return_value=FakeAgent()), \
                patch.object(chat, "save_chat_message") as save:
            for payload in ("invalid", [None], [{"document_id": ""}], [{"document_id": "missing"}]):
                response = client.post("/api/chat/stream", json={"thread_id": "thread", "message": "compare", "attachments": payload})
                self.assertEqual(response.status_code, 400)
            save.assert_not_called()
            response = client.post("/api/chat/stream", json={"thread_id": "thread", "message": "compare", "attachments": [
                {"document_id": "first", "source": "forged"}, {"document_id": "second"},
            ]})
            self.assertEqual(response.status_code, 200)
            self.assertIn('"done": true', response.text)
            self.assertEqual([item["source"] for item in seen[0]], ["first.pdf", "second.csv"])
            user.return_value = {"id": "binh"}
            response = client.post("/api/chat/stream", json={"thread_id": "thread", "message": "compare", "attachments": [{"document_id": "first"}]})
            self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
