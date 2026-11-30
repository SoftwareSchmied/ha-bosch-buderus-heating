"""Protocol constants for the observed PointT cloud API."""

from typing import Final

POINTT_BASE_URL: Final = (
    "https://pointt-api.bosch-thermotechnology.com/pointt-api/api/v1"
)
OAUTH_AUTHORIZE_URL: Final = "https://singlekey-id.com/auth/connect/authorize"
OAUTH_TOKEN_URL: Final = "https://singlekey-id.com/auth/connect/token"
OAUTH_CLIENT_ID: Final = "762162C0-FA2D-4540-AE66-6489F189FADC"
# Every sign-in and every renewed sign-in asks for this set, for both brands.
# SingleKey ID requires ``email`` for this client: without it, it shows its
# "misconfigured application" page instead of the sign-in form and never
# redirects back with an OAuth error (issue #127).
# The set also holds permissions the integration never uses: claiming and
# removing gateways, managing gateway users, the token exchange and tariff
# data. It stays complete on purpose: SingleKey ID refused a smaller set for
# this client (issue #127). No request of the integration needs these
# permissions; SECURITY.md explains what this means for a stored token.
OAUTH_SCOPES: Final = (
    "openid",
    "email",
    "profile",
    "offline_access",
    "pointt.gateway.claiming",
    "pointt.gateway.removal",
    "pointt.gateway.list",
    "pointt.gateway.users",
    "pointt.gateway.resource.dashapp",
    "pointt.castt.flow.token-exchange",
    "bacon",
    "hcc.tariff.read",
)

MAX_BULK_PATHS: Final = 30
DEFAULT_CONCURRENCY: Final = 3
DEFAULT_CONNECT_TIMEOUT: Final = 10.0
# A read (a GET or a bulk request) waits up to 60 s for its answer: slow but
# successful answers of almost 30 s occur, and a short limit would lose them.
# A write (PUT, POST other than bulk, DELETE) keeps 30 s; the read-back after
# it tells whether a slow write took effect.
READ_TOTAL_TIMEOUT: Final = 60.0
WRITE_TOTAL_TIMEOUT: Final = 30.0
# The single limit of every request before reads got their own; the write
# limit today.
DEFAULT_TOTAL_TIMEOUT: Final = WRITE_TOTAL_TIMEOUT
# The token endpoint rotates the refresh token on every request. A request that
# reached it may answer slowly; giving up early would leave the old token
# consumed. Only the token endpoint gets this longer total timeout.
TOKEN_TOTAL_TIMEOUT: Final = 90.0
# PointT expects requests to look like the official DashApp client. A generic
# integration user agent is rejected by some API paths even after a successful
# SingleKey ID token exchange.
DEFAULT_USER_AGENT: Final = "DashApp/3.7.0 (iOS-Release)"
MAX_RESPONSE_BYTES: Final = 2 * 1024 * 1024
