"""Google's registered OAuth client, granted scopes and account metadata."""
from config import N_
from plugins.errors import PluginError
from services.integrations import plugin_auth as oauth, plugin_credentials as credentials

AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = ("openid", "email", "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
          "https://www.googleapis.com/auth/calendar.events")
ENV = {"client_id": "GOOGLE_CALENDAR_CLIENT_ID", "client_secret": "GOOGLE_CALENDAR_CLIENT_SECRET",
       "redirect_uri": "GOOGLE_CALENDAR_REDIRECT_URI"}
ISSUERS = {"", "https://accounts.google.com", "accounts.google.com"}
AUTHORIZE_PARAMS = {"scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent"}
TOKEN_PARAMS = {}
CONFIGURATION_ERROR = N_("Configure Google Calendar OAuth credentials and callback on the Tit server.")
REQUEST_ERROR = N_("Google could not complete authorization. Try connecting again.")
RECONNECT_ERROR = N_("Reconnect your Google Calendar account.")


def trusted(url):
    if url not in {TOKEN, REVOKE, USERINFO}:
        raise PluginError(N_("Unexpected Google OAuth endpoint."))
    return url


def client(provider, values):
    return {**values, "authorize": AUTHORIZE, "token": TOKEN, "revoke": REVOKE}

# dictionary thông tin OAuth client, phản hồi nhận từ endpoint đổi token, connection cũ nếu có
# kiểm tra quyền Calendar, lấy Google ID/email, xử lý settings khi đổi tài khoản Google.
def account_fields(provider, client, tokens, previous):
    granted = set(tokens.get("scope", "").split())
    if not set(SCOPES[2:]).issubset(granted):
        raise PluginError(N_("Grant both calendar-list and event access to connect Google Calendar."))
    if not tokens.get("access_token"):
        raise PluginError(N_("The provider did not return an access token."))
    identity = oauth.request(provider, "GET", USERINFO, headers={"Authorization": "Bearer " + tokens["access_token"]})
    if not identity.get("sub") or not identity.get("email"):
        raise PluginError(N_("Google did not return account information."))
    same_account = previous and previous.get("account_id") == identity["sub"]
    previous_refresh = (credentials.open_secret(previous["encrypted_credentials"]).get("refresh_token")
                        if same_account else None)
    fields = {"account_id": identity["sub"], "account_label": identity["email"], "scopes": sorted(granted)}
    if not same_account:
        fields["settings"] = {}
    return fields, previous_refresh


def revoke(provider, conn, secret):
    oauth.request(provider, "POST", REVOKE, data={"token": secret.get("refresh_token") or secret["access_token"]})
    return True
