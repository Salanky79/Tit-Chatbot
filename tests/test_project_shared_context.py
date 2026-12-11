"""Project chats share project data while keeping personal memories private."""

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import mongomock
from bson import ObjectId

from agent_tools import context, memory, project_memory
from services.chat import project_context
from storage import conversations, memories, projects


class ProjectSharedContextTests(unittest.TestCase):
    def setUp(self):
        mongo = mongomock.MongoClient()
        self.addCleanup(mongo.close)
        self.db = mongo.project_shared_tests
        for module in (projects, memories, conversations, project_context):
            self.enterContext(patch.object(module, "get_collection", side_effect=self.db.get_collection))
        self.enterContext(patch.object(memories, "_generate_embedding", return_value=[1.0, 0.0]))
        for variable, value in (
            (context._current_project_id, ""),
            (context._current_project_chat_enabled, False),
            (context._current_thread_id, "shared-chat"),
            (context._current_user_id, ""),
        ):
            token = variable.set(value)
            self.addCleanup(variable.reset, token)
        self.an, self.binh = str(ObjectId()), str(ObjectId())
        self.project = projects.create_project(self.an, "Shared project")["_id"]
        self.db.project_members.insert_one({
            "project_id": ObjectId(self.project), "user_id": ObjectId(self.binh),
            "status": "accepted", "role": "chat_only",
        })

    def test_project_settings_no_longer_store_a_mode(self):
        self.assertNotIn("memory_mode", self.db.projects.find_one({"_id": ObjectId(self.project)}))
        # Removed settings follow the existing unknown-field behavior: ignored.
        updated = projects.update_project(self.project, self.an, {
            "instructions": "Use project sources", "memory_mode": "project_and_personal",
        })
        self.assertEqual(updated["instructions"], "Use project sources")
        self.assertNotIn("memory_mode", updated)
        self.assertNotIn("memory_mode", projects.list_projects_for_user(self.an)[0])

    def test_both_users_in_same_chat_cannot_read_or_write_personal_memory(self):
        for user_id in (self.an, self.binh):
            memories.save_memory_entry("personal-chat", "Private fact", user_id=user_id)
        before = list(self.db.long_term_memory.find())
        context.set_current_project(self.project)
        for user_id in (self.an, self.binh):
            with self.subTest(user=user_id):
                context.set_current_user_id(user_id)
                self.assertIn("disabled", memory.remember_this.func("Do not persist"))
                result = json.loads(memory.get_user_memories.func(state={}, query=""))
                self.assertEqual(result["memories"], [])
                entry = next(row for row in before if str(row["user_id"]) == user_id)
                self.assertIn("disabled", memory.update_memory_entry.func(
                    state={}, memory_id=str(entry["_id"]), new_memory="Changed", version=1,
                ))
                self.assertIn("disabled", memory.forget_memory_entry.func(
                    state={}, memory_id=str(entry["_id"]), version=1,
                ))
        self.assertEqual(list(self.db.long_term_memory.find()), before)

    def test_personal_memory_works_again_after_leaving_project(self):
        context.set_current_user_id(self.an)
        context.set_current_project(self.project)
        context.set_current_project(None)
        memory.remember_this.func("Personal preference")
        result = json.loads(memory.get_user_memories.func(state={}, query=""))
        self.assertEqual([row["memory"] for row in result["memories"]], ["Personal preference"])

    def test_shared_facts_are_readable_by_members_but_writable_only_by_editors(self):
        context.set_current_project(self.project)
        context.set_current_user_id(self.an)
        saved = json.loads(project_memory.remember_project_fact.func("Launch in December"))
        self.assertEqual(saved["status"], "saved")
        memories.save_memory_entry("personal-chat", "Private fact", user_id=self.binh)
        other = projects.create_project(self.an, "Other project")["_id"]
        projects.create_project_memory(other, self.an, "Other project fact")
        context.set_current_user_id(self.binh)
        result = json.loads(project_memory.search_project_facts.func(""))
        self.assertEqual([row["memory"] for row in result["memories"]], ["Launch in December"])
        self.assertIn("owners and editors", project_memory.remember_project_fact.func("Blocked"))
        self.assertIn("owners and editors", project_memory.update_project_fact.func(
            state={}, memory_id=saved["memory_id"], new_memory="Blocked", version=1,
        ))
        self.assertIn("owners and editors", project_memory.forget_project_fact.func(
            state={}, memory_id=saved["memory_id"], version=1,
        ))
        context.set_current_user_id(str(ObjectId()))
        self.assertEqual(json.loads(project_memory.search_project_facts.func(""))["status"], "forbidden")

    def test_context_includes_sibling_chat_and_shared_facts_only(self):
        now = datetime.now(timezone.utc)
        other = projects.create_project(self.an, "Other project")["_id"]
        for thread, project_id, text in (
            ("sibling", self.project, "Shared conversation"),
            ("shared-chat", self.project, "Current conversation"),
            ("outside", other, "Other project conversation"),
            ("personal", None, "Private conversation"),
        ):
            self.db.conversations.insert_one({
                "thread_id": thread, "project_id": ObjectId(project_id) if project_id else None,
                "title": thread, "updated_at": now,
            })
            self.db.chat_messages.insert_one({
                "thread_id": thread, "role": "user", "content": text,
                "created_at": now, "sender_id": ObjectId(self.an),
            })
        self.db.users.insert_one({"_id": ObjectId(self.an), "full_name": "An"})
        projects.create_project_memory(self.project, self.an, "Shared decision")
        memories.save_memory_entry("personal", "Private memory", user_id=self.an)
        result = project_context.build_project_context(self.project, "shared-chat", "decision")
        self.assertIn("User (An): Shared conversation", result)
        self.assertIn("Shared decision", result)
        for excluded in ("Current conversation", "Other project conversation", "Private conversation", "Private memory"):
            self.assertNotIn(excluded, result)


if __name__ == "__main__":
    unittest.main()
