"""Cloudflare request contracts, image selection, ownership and persistence."""

import base64
import io
import os
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import httpx
import mongomock
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from PIL import Image

import config as cfg
import agent
from agent_tools import context, images
from api import documents as api
from services.images import image_generation as generation
from services.documents import rag
from storage import conversations, projects
from tests.rag_support import MemoryRagStore, mock_upload_jobs

HTTP_CLIENT = httpx.Client


def picture(width=64, height=32, format="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "blue").save(buffer, format=format)
    return buffer.getvalue()


class ImageToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = MemoryRagStore()
        self.mongo = mongomock.MongoClient()
        self.addCleanup(self.mongo.close)
        self.db = self.mongo.image_tests
        mock_upload_jobs(self, self.db)
        self.an, self.binh, self.project = [str(ObjectId()) for _ in range(3)]
        self.thread = "image-chat"
        self.db.conversations.insert_one({"thread_id": self.thread, "user_id": self.an})
        for patcher in (
            patch.object(cfg, "UPLOAD_DIR", self.tmp.name),
            patch.object(rag, "get_vectorstore", return_value=self.store),
            patch.object(conversations, "get_collection", side_effect=self.db.get_collection),
            patch.object(projects, "get_collection", side_effect=self.db.get_collection),
            patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "a" * 32, "CLOUDFLARE_API_TOKEN": "test-only"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        for variable, value in (
            (context._current_user_id, self.an), (context._current_thread_id, self.thread),
            (context._current_project_id, ""),
            (context._attachment_document_id, ""), (context._current_attachment_source, ""),
        ):
            token = variable.set(value)
            self.addCleanup(variable.reset, token)

    def mock_api(self, status=200, payload=None, exception=None):
        self.requests = []
        payload = payload if payload is not None else {
            "success": True, "result": {"image": base64.b64encode(picture()).decode()},
        }
        def handle(request):
            self.requests.append(request)
            if exception:
                raise exception
            return httpx.Response(status, json=payload)
        client = HTTP_CLIENT(transport=httpx.MockTransport(handle))
        patcher = patch.object(generation.httpx, "Client", return_value=client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(client.close)

    def invoke(self, name, args=None, previous=None):
        workflow = StateGraph(agent.AgentState)
        workflow.add_node("tools", ToolNode([images.generate_image, images.edit_uploaded_image]))
        workflow.add_node("emit_image", agent.emit_image_node)
        workflow.add_edge(START, "tools")
        workflow.add_edge("tools", "emit_image")
        workflow.add_edge("emit_image", END)
        state = workflow.compile().invoke({"messages": [
            *(previous or []), HumanMessage(content="image request"),
            AIMessage(content="", tool_calls=[{"name": name, "args": args or {}, "id": "image-call"}]),
        ]})
        return state["messages"][-2], state["messages"][-1]

    def seed_image(self, name="original.png", document_id="original", user_id=None, project_id=None, thread=None):
        path = Path(self.tmp.name) / name
        path.write_bytes(picture(1200, 800))
        rag.add_image_to_rag(str(path), thread or self.thread, name, user_id or self.an,
                             document_id=document_id, project_id=project_id)
        return path

    def test_generation_uses_one_multipart_request_even_without_a_file(self):
        self.mock_api()
        result = generation.generate_or_edit_image("a blue cat")
        self.assertEqual(result, picture())
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertIn("multipart/form-data; boundary=", request.headers["content-type"])
        self.assertIn(b'name="prompt"', request.content)
        self.assertIn(b"a blue cat", request.content)
        self.assertNotIn(b"input_image_0", request.content)

    def test_requested_shapes_reach_generation_and_editing_multipart(self):
        self.seed_image()
        context._attachment_document_id.set("original")
        cases = [
            ("generate_image", {"prompt": "a cat"}, (1024, 1024)),
            ("generate_image", {"prompt": "a cat", "aspect_ratio": "16:9"}, (1024, 576)),
            ("edit_uploaded_image", {"instruction": "blue background", "aspect_ratio": "9:16"}, (576, 1024)),
            ("edit_uploaded_image", {"instruction": "blue background", "width": 1536, "height": 1024}, (1536, 1024)),
            ("edit_uploaded_image", {"instruction": "blue background"}, (1024, 1024)),
        ]
        for name, args, expected in cases:
            with self.subTest(name=name, args=args):
                self.mock_api()
                result, _ = self.invoke(name, args)
                self.assertEqual(result.artifact["status"], "completed", result.content)
                request = self.requests[0]
                body = BytesParser(policy=policy.default).parsebytes(
                    b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content)
                parts = {part.get_param("name", header="content-disposition"): part for part in body.iter_parts()}
                dimensions = tuple(int(parts[key].get_payload(decode=True)) for key in ("width", "height"))
                self.assertEqual(dimensions, expected)
                self.assertEqual("input_image_0" in parts, name == "edit_uploaded_image")

    def test_ratio_resolution_and_dimension_limits(self):
        self.assertEqual(generation.resolve_image_dimensions(aspect_ratio="32:18"), (1024, 576))
        self.assertEqual(generation.resolve_image_dimensions(aspect_ratio="4 : 3"), (1024, 768))
        self.assertEqual(generation.resolve_image_dimensions(aspect_ratio="3:2"), (1008, 672))
        self.assertEqual(generation.resolve_image_dimensions(1536, 1024, "9:16"), (1536, 1024))
        for args in ({"aspect_ratio": "0:1"}, {"aspect_ratio": "1:0"}, {"aspect_ratio": "8:1"},
                     {"aspect_ratio": "invalid"}, {"aspect_ratio": "1e1000000000"},
                     {"width": 1024}, {"width": 3840, "height": 2160}):
            with self.subTest(args=args), patch.object(generation.httpx, "Client") as client:
                with self.assertRaises(ValueError):
                    generation.generate_or_edit_image("a cat", **args)
                client.assert_not_called()
        with patch.object(cfg, "IMAGE_DEFAULT_WIDTH", 3840):
            with self.assertRaises(ValueError):
                generation.resolve_image_dimensions()

    def test_unsupported_edit_size_is_a_clarification_without_provider_call(self):
        self.seed_image()
        context._attachment_document_id.set("original")
        with patch.object(generation.httpx, "Client") as client:
            result, _ = self.invoke("edit_uploaded_image", {
                "instruction": "blue background", "width": 3840, "height": 2160,
            })
        self.assertEqual(result.artifact["status"], "clarification")
        self.assertIn(str(cfg.IMAGE_MIN_EDGE), result.content)
        self.assertIn(str(cfg.IMAGE_MAX_EDGE), result.content)
        client.assert_not_called()

    def test_edit_sends_reference_bytes_and_keeps_original_unchanged(self):
        path = self.seed_image()
        original = path.read_bytes()
        prepared = generation._prepare_reference_image(str(path))
        with Image.open(io.BytesIO(prepared)) as image:
            self.assertEqual(max(image.size), cfg.IMAGE_REFERENCE_MAX_EDGE)
            self.assertAlmostEqual(image.width / image.height, 1.5, places=2)
        self.mock_api()
        generation.generate_or_edit_image("replace the background", str(path))
        self.assertIn(b'name="input_image_0"', self.requests[0].content)
        self.assertIn(prepared, self.requests[0].content)
        self.assertEqual(path.read_bytes(), original)

    def test_invalid_payloads_and_statuses_are_safe_and_never_retried(self):
        for status, payload in ((429, {}), (403, {}), (500, {}),
                                (200, {"result": {"image": "invalid base64"}}),
                                (200, {"result": {"image": base64.b64encode(b"not an image").decode()}})):
            with self.subTest(status=status, payload=payload):
                self.mock_api(status, payload)
                with self.assertRaises(RuntimeError) as raised:
                    generation.generate_or_edit_image("a cat")
                self.assertNotIn("test-only", str(raised.exception))
                self.assertEqual(len(self.requests), 1)

    def test_timeout_is_not_retried(self):
        self.mock_api(exception=httpx.ReadTimeout("timed out"))
        with self.assertRaises(RuntimeError):
            generation.generate_or_edit_image("a cat")
        self.assertEqual(len(self.requests), 1)

    def test_missing_credentials_and_invalid_dimensions_fail_before_http(self):
        with patch.object(generation.httpx, "Client") as client:
            with patch.dict(os.environ, {"CLOUDFLARE_API_TOKEN": ""}):
                with self.assertRaises(RuntimeError):
                    generation.generate_or_edit_image("cat")
            for prompt, width in (("", 1024), ("cat", 1), ("x" * (cfg.IMAGE_MAX_PROMPT_CHARS + 1), 1024)):
                with self.assertRaises(ValueError):
                    generation.generate_or_edit_image(prompt, width=width)
            client.assert_not_called()

    def test_generated_image_is_registered_and_can_be_edited_next_turn(self):
        self.mock_api()
        result, answer = self.invoke("generate_image", {"prompt": "a cat"})
        self.assertEqual(result.artifact["status"], "completed")
        self.assertIn(result.artifact["url"], answer.content)
        image = rag.get_image_record(result.artifact["document_id"], self.thread, self.an)
        self.assertTrue(Path(image["file_path"]).is_file())
        self.assertNotIn("image", result.artifact)  # no Base64 in checkpoints
        self.mock_api()
        edited, _ = self.invoke("edit_uploaded_image", {"instruction": "white background"}, [result, answer])
        self.assertEqual(edited.artifact["status"], "completed", edited.content)
        self.assertNotEqual(edited.artifact["document_id"], result.artifact["document_id"])
        self.assertIn(b'input_image_0', self.requests[0].content)
        self.assertEqual(self.store._collection.count(), 2)

    def test_ambiguity_and_missing_attachment_never_call_provider(self):
        self.seed_image()
        self.seed_image("second.png", "second")
        with patch.object(images, "generate_or_edit_image") as provider:
            result, _ = self.invoke("edit_uploaded_image", {"instruction": "blue background"})
            self.assertEqual(result.artifact["status"], "clarification")
            context._attachment_document_id.set("missing")
            result, _ = self.invoke("edit_uploaded_image", {"instruction": "blue background"})
            self.assertEqual(result.artifact["status"], "clarification")
            provider.assert_not_called()

    def test_explicit_filename_overrides_attachment_and_latest_result(self):
        self.seed_image()
        self.seed_image("second.png", "second")
        context._attachment_document_id.set("second")
        selected = images._resolve_image("original.png", {})
        self.assertEqual(selected["document_id"], "original")

    def test_personal_images_are_isolated_even_in_the_same_thread(self):
        self.seed_image()
        self.assertIsNone(rag.get_image_record("original", self.thread, self.binh))
        context._current_user_id.set(self.binh)
        with patch.object(images, "generate_or_edit_image") as provider:
            result, _ = self.invoke("generate_image", {"prompt": "cat"})
            self.assertEqual(result.artifact["status"], "error")
            provider.assert_not_called()

    def test_project_chat_only_member_cannot_generate_but_editor_can(self):
        self.db.projects.insert_one({"_id": ObjectId(self.project), "owner_id": ObjectId(self.an)})
        self.db.project_members.insert_one({"project_id": ObjectId(self.project), "user_id": ObjectId(self.binh),
                                            "status": "accepted", "role": "chat_only"})
        self.db.conversations.update_one({"thread_id": self.thread}, {"$set": {"project_id": self.project}})
        context._current_project_id.set(self.project)
        context._current_user_id.set(self.binh)
        with patch.object(images, "generate_or_edit_image") as provider:
            result, _ = self.invoke("generate_image", {"prompt": "cat"})
            self.assertEqual(result.artifact["status"], "error")
            provider.assert_not_called()
        self.db.project_members.update_one({"user_id": ObjectId(self.binh)}, {"$set": {"role": "editor"}})
        self.mock_api()
        result, _ = self.invoke("generate_image", {"prompt": "cat"})
        self.assertEqual(result.artifact["status"], "completed")
        record = self.db.project_files.find_one({"document_id": result.artifact["document_id"]})
        self.assertEqual(str(record["uploaded_by"]), self.binh)

    def test_project_image_tool_reads_another_chat_but_media_lookup_can_restrict_thread(self):
        self.seed_image(project_id=self.project, thread="another")
        self.seed_image(name="outside.png", document_id="outside", project_id=str(ObjectId()), thread="another")
        context._current_project_id.set(self.project)
        context._current_user_id.set(self.binh)
        image = images._resolve_image("original.png", {})
        self.assertEqual(image["document_id"], "original")
        with self.assertRaises(ValueError):
            images._resolve_image("outside.png", {})
        self.assertIsNone(rag.get_image_record("original", self.thread, self.an, self.project, True))
        self.assertIsNotNone(rag.get_image_record("original", self.thread, self.an, self.project, False))

    def test_project_registration_failure_rolls_back_new_file_and_chroma(self):
        self.db.projects.insert_one({"_id": ObjectId(self.project), "owner_id": ObjectId(self.an)})
        self.db.conversations.update_one({"thread_id": self.thread}, {"$set": {"project_id": self.project}})
        with patch.object(generation, "register_project_file", side_effect=RuntimeError("storage failure")):
            with self.assertRaises(RuntimeError):
                generation.save_generated_image(picture(), self.thread, self.an, self.project)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
        self.assertEqual(self.store._collection.count(), 0)

    def test_download_route_checks_ownership_and_returns_actual_png(self):
        result = generation.save_generated_image(picture(format="JPEG"), self.thread, self.an)
        app = FastAPI()
        app.include_router(api.router, prefix="/api")
        with TestClient(app) as client, patch.object(api, "get_current_user", return_value={"id": self.an}):
            response = client.get(result["url"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "image/png")
            self.assertTrue(response.content.startswith(b"\x89PNG"))
            self.assertIn("no-store", response.headers["cache-control"])
            download = client.get(result["download_url"])
            self.assertIn("attachment", download.headers["content-disposition"])
            with patch.object(api, "get_current_user", return_value={"id": self.binh}):
                self.assertEqual(client.get(result["url"]).status_code, 404)
            with patch.object(api, "get_current_user", return_value=None):
                self.assertEqual(client.get(result["url"]).status_code, 401)
            image = rag.get_image_record(result["document_id"], self.thread, self.an)
            Path(image["file_path"]).unlink()
            self.assertEqual(client.get(result["url"]).status_code, 404)

    def test_repeated_image_request_in_same_turn_does_not_call_provider(self):
        previous = ToolMessage(content="Quota reached", name="generate_image", tool_call_id="old",
                               artifact={"kind": "image_result", "status": "error"})
        with patch.object(images, "get_stream_writer", return_value=lambda event: None), \
                patch.object(images, "generate_or_edit_image") as provider:
            _, artifact = images._run_image_tool("try another prompt", {"messages": [HumanMessage("create"), previous]})
        self.assertEqual(artifact["status"], "error")
        provider.assert_not_called()


if __name__ == "__main__":
    unittest.main()
