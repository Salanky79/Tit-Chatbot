"""Shared MCP SDK transport; account scope and approvals belong to plugin_actions."""
import asyncio
from contextlib import asynccontextmanager

import httpx2
import mcp_types as types
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from config import N_
from plugins.errors import PluginError

PROTOCOL_VERSION = "2026-07-28"
MAX_TOOL_PAGES = 20


async def _manual_elicitation(context, params):
    """Advertise forms while refusing unexpected inline approval requests."""
    return types.ErrorData(code=types.INVALID_REQUEST,
                           message="Approval must be completed in Plugins.")


@asynccontextmanager
async def session(provider, token):
    local_error = None
    try:
        async with asyncio.timeout(provider.operation_timeout):
            # tạo HTTP client
            # http: đối tượng gửi/nhận HTTP
            # Authorization: mang access token của tài khoản đang gọi
            async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, timeout=20) as http: 
                # đưa cho SDK địa chỉ sever và HTTP client đã có token
                transport = streamable_http_client(provider.remote.SERVER, http_client=http)
                # tạo MCP Client
                async with Client(transport, mode=PROTOCOL_VERSION, read_timeout_seconds=20,
                                  client_info=types.Implementation(name="Tit Chatbot", version="1.0"),
                                  elicitation_callback=_manual_elicitation, 
                                  elicitation_capabilities=types.ElicitationCapability(form={}), # có hỗ trợ nội dung form thật (VD: Allow once và Deny Once của GG trả về trong inputRequests)
                                  cache=None) as client:
                    # Close SDK task groups normally so our own errors are not wrapped.
                    try:
                        yield client.session # trở thành biến active ở caller
                    except PluginError as exc:
                        local_error = exc
    except PluginError:
        raise
    except Exception:
        # SDK/HTTP exceptions can contain request details; expose only a safe message.
        raise PluginError(N_("The provider could not confirm the request. Check the destination before retrying a write.")) from None
    if local_error:
        raise local_error


async def schemas(active, supported):
    found, seen, cursor = {}, set(), None
    for _ in range(MAX_TOOL_PAGES):
        params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
        page = await active.list_tools(params=params)
        found.update({tool.name: tool.input_schema for tool in page.tools if tool.name in supported})
        cursor = page.next_cursor
        if not cursor:
            return found
        if cursor in seen:
            raise PluginError(N_("The provider returned an invalid page cursor."))
        seen.add(cursor)
    raise PluginError(N_("The provider's tool list is too large."))


async def call_tool(active, name, arguments, approval=None):
    approval = approval or {}
    # Return input_required to the application. The SDK must not drive approval retries.
    result = await active.call_tool(name, arguments, allow_input_required=True, # cho phép SDK trả phản hồi yêu cầu duyệt về plugin_actions.py
                                   request_state=approval.get("requestState"),
                                   input_responses=approval.get("inputResponses"))
    return result.model_dump(by_alias=True, mode="json", exclude_none=True)
