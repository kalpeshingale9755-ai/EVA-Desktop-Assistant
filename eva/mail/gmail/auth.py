"""Gmail OAuth 2.0 (Desktop app flow). Opens the browser once, then reuses the saved token.

Handles an expired access token by refreshing it silently. If the refresh token itself
is dead (revoked / expired), the old token is deleted and the browser flow runs again.
"""
from __future__ import annotations

import os
from pathlib import Path

from eva.common.logging_setup import get_logger
from eva.mail.settings import MailSettings

log = get_logger("eva.mail.gmail.auth")


class GmailAuthError(RuntimeError):
    """Something EVA can explain to the user in one sentence."""


def _save_token(path: Path, creds) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(path, 0o600)   # best effort (limited effect on Windows)
    except OSError:
        pass


def get_credentials(settings: MailSettings | None = None):
    """Return valid Google credentials, refreshing or re-authorizing when needed."""
    # Imported here so the rest of EVA still starts if the Google libraries are not installed.
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise GmailAuthError(
            "Google libraries are missing. Run: python -m pip install google-api-python-client "
            "google-auth-httplib2 google-auth-oauthlib") from exc

    s = settings or MailSettings()
    token_path = s.token_path()
    scopes = list(s.gmail_scopes)

    creds = None
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), scopes)
        except (ValueError, OSError):
            log.warning("Saved Gmail token is unreadable, will re-authorize.")
            creds = None

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(token_path, creds)
            log.info("Gmail access token refreshed.")
            return creds
        except RefreshError:
            log.warning("Gmail refresh token no longer works, re-authorizing.")
            token_path.unlink(missing_ok=True)

    cred_file = s.credentials_path()
    if not cred_file.exists():
        raise GmailAuthError(f"credentials.json not found. Put it here: {cred_file}")
    flow = InstalledAppFlow.from_client_secrets_file(str(cred_file), scopes)
    
    creds = flow.run_local_server(port=s.oauth_port)     # opens the browser
    #creds = flow.run_local_server(host="127.0.0.1", port=s.oauth_port)
    
    _save_token(token_path, creds)
    log.info("Gmail authorized, token saved to %s", token_path)
    return creds
