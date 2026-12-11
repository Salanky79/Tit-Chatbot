"""Publish Project changes immediately after successful HTTP mutations."""

import logging

from starlette.concurrency import run_in_threadpool

from services.notifications.realtime import hub
from storage.projects import project_event_audience, user_project_event_audiences

logger = logging.getLogger(__name__)

# lấy danh sách người liên quan đến một Project
async def snapshot_project_audience(project_id: str) -> dict:
    if not hub.connections:
        return {"members": [], "invitees": []}
    return await run_in_threadpool(project_event_audience, project_id)

# lấy danh sách các Project liên quan đến một user, rồi lấy danh sách người cần được báo ở từng Project.
async def snapshot_user_audiences(user_id: str) -> dict:
    if not hub.connections:
        return {}
    return await run_in_threadpool(user_project_event_audiences, user_id)


async def publish_project_change(project_id: str, reason: str, *, audience=None,
                                 invitation_user_ids=(), include_invitees=False):
    """Events are hints, not persisted messages; DB success survives emit failure."""
    if not hub.connections:
        return
    try:
        if audience is None:
            audience = await snapshot_project_audience(project_id)
        # nội dung đi kèm event
        payload = {"project_id": str(project_id), "reason": reason, "members_changed": True}
        await hub.emit_to_users("projects_changed", payload, audience["members"])
        invitees = {str(uid) for uid in invitation_user_ids}
        if include_invitees:
            invitees.update(audience["invitees"])
        await hub.emit_to_users("project_invitation_changed", payload, invitees)
    except Exception:
        logger.warning("Could not publish Project change", exc_info=True)
