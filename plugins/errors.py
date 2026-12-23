"""Errors safe to present to users of external integrations."""


class PluginError(Exception):
    status_code = 400


class AccessDenied(PluginError):
    status_code = 403


class GrantExpired(PluginError):
    """The account must authorize this integration again."""
