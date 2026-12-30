"""SSE result authority and Redis connection cleanup."""

import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from redis.exceptions import ConnectionError

from services.documents import upload_progress


class UploadEventTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.job = {"document_id": "document", "celery_task_id": "attempt", "status": "running"}
        self.client = Mock(xread=AsyncMock(return_value=[]), aclose=AsyncMock())
        self.enterContext(patch.object(upload_progress.async_redis.Redis, "from_url", return_value=self.client))

    async def events(self):
        return [json.loads(frame[5:]) async for frame in upload_progress.stream_upload(self.job)
                if frame.startswith("data:")]

    async def test_missing_events_still_return_the_committed_mongo_result(self):
        result = {"success": True, "status": "completed", "document_id": "document"}
        with patch.object(upload_progress.upload_jobs, "get_upload", return_value={**self.job, "result": result}):
            events = await self.events()
        self.assertEqual(events[-1]["result"]["status"], "completed")
        self.assertEqual(events[-1]["result"]["percent"], 100)
        self.client.aclose.assert_awaited_once()

    async def test_redis_outage_keeps_the_saved_result_accessible(self):
        self.client.xread.side_effect = ConnectionError("offline")
        result = {"success": False, "status": "error", "message": "model failed"}
        with patch.object(upload_progress.upload_jobs, "get_upload", return_value={**self.job, "result": result}), \
                patch.object(upload_progress.asyncio, "sleep", new=AsyncMock()):
            events = await self.events()
        self.assertEqual(events[-1]["result"], result)
        self.client.aclose.assert_awaited_once()

    async def test_deletion_ends_stream_and_releases_connection(self):
        with patch.object(upload_progress.upload_jobs, "get_upload", return_value=None):
            events = await self.events()
        self.assertEqual(events[-1]["result"]["status"], "error")
        self.client.aclose.assert_awaited_once()

    async def test_recovery_does_not_finish_the_old_attempt(self):
        with patch.object(upload_progress.upload_jobs, "get_upload",
                          return_value={**self.job, "celery_task_id": "new-attempt"}):
            events = await self.events()
        self.assertEqual(events[-1]["result"]["status"], "accepted")

    async def test_closing_at_first_event_releases_connection(self):
        stream = upload_progress.stream_upload(self.job)
        await anext(stream)
        await stream.aclose()
        self.client.aclose.assert_awaited_once()
