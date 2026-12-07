"""Read-only Gmail client (Stage 1). Fetches inbox headers: sender, subject, date."""
from __future__ import annotations

from email.utils import parsedate_to_datetime

from eva.common.logging_setup import get_logger
from eva.mail.gmail.auth import GmailAuthError, get_credentials
from eva.mail.gmail.parsing import extract_body, sanitize
from eva.mail.mail_types import EmailHeader, EmailMessage
from eva.mail.settings import MailSettings

log = get_logger("eva.mail.gmail.client")


class HistoryExpiredError(RuntimeError):
    """Gmail no longer has the history we asked for (our saved history id is too old)."""


def _http_status(exc: Exception):
    """HTTP status of a googleapiclient HttpError, without importing the library."""
    return getattr(getattr(exc, "resp", None), "status", None)


def _parse_date(value: str):
    try:
        return parsedate_to_datetime(value) if value else None
    except (TypeError, ValueError):
        return None


def parse_message(msg: dict) -> EmailHeader:
    """Turn a Gmail 'metadata' message dict into an EmailHeader. Pure function (easy to test)."""
    headers = {h.get("name", "").lower(): h.get("value", "")
               for h in msg.get("payload", {}).get("headers", [])}
    return EmailHeader(
        message_id=msg.get("id", ""),
        thread_id=msg.get("threadId", ""),
        sender=sanitize(headers.get("from", "(unknown sender)")),
        subject=sanitize(headers.get("subject", "(no subject)")),
        date=_parse_date(headers.get("date", "")),
        snippet=sanitize(msg.get("snippet", "")),
        unread="UNREAD" in msg.get("labelIds", []),
    )


class GmailClient:
    def __init__(self, settings: MailSettings | None = None, service=None) -> None:
        self._settings = settings or MailSettings()
        self._service = service      # tests inject a fake; normally built on first use

    def _svc(self):
        if self._service is None:
            try:
                from googleapiclient.discovery import build
            except ImportError as exc:
                raise GmailAuthError("google-api-python-client is not installed.") from exc
            creds = get_credentials(self._settings)
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    def _headers_for(self, refs: list[dict]) -> list[EmailHeader]:
        svc = self._svc()
        out: list[EmailHeader] = []
        for ref in refs:
            msg = svc.users().messages().get(
                userId="me", id=ref["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"]).execute()
            out.append(parse_message(msg))
        return out

    def list_inbox(self, max_results: int | None = None) -> list[EmailHeader]:
        n = max_results or self._settings.inbox_fetch_count
        listing = self._svc().users().messages().list(
            userId="me", labelIds=["INBOX"], maxResults=n).execute()
        out = self._headers_for(listing.get("messages", []))
        log.info("Fetched %d inbox message(s).", len(out))
        return out

    def search(self, query: str, max_results: int | None = None) -> list[EmailHeader]:
        """Gmail search syntax, e.g. 'from:asha is:unread newer_than:7d'. Headers only."""
        n = max_results or self._settings.inbox_fetch_count
        listing = self._svc().users().messages().list(
            userId="me", q=query, maxResults=n).execute()
        out = self._headers_for(listing.get("messages", []))
        log.info("Search found %d message(s).", len(out))     # the query itself is not logged
        return out

    def get_message(self, message_id: str) -> EmailMessage:
        """One full email: readable body text and attachment names (never attachment contents)."""
        msg = self._svc().users().messages().get(
            userId="me", id=message_id, format="full").execute()
        body, attachments, truncated = extract_body(
            msg.get("payload", {}),
            max_chars=self._settings.max_body_chars,
            strip_quotes=self._settings.strip_quoted_replies)
        hmap = {h.get("name", "").lower(): h.get("value", "")
                for h in msg.get("payload", {}).get("headers", [])}
        bulk = ("list-unsubscribe" in hmap
                or hmap.get("precedence", "").strip().lower() in ("bulk", "list", "junk"))
        return EmailMessage(
            header=parse_message(msg),
            body_text=body,
            attachments=attachments,
            labels=tuple(msg.get("labelIds", [])),
            truncated=truncated,
            bulk_hint=bulk,
        )

    # ---- Stage 3: detecting new mail --------------------------------------------
    def current_history_id(self) -> str:
        """Gmail's current history id: the 'bookmark' we compare against later."""
        profile = self._svc().users().getProfile(userId="me").execute()
        return str(profile["historyId"])

    def recent_inbox_ids(self, max_results: int = 100) -> list[str]:
        """Ids only (cheap, no headers). Used once, to mark existing mail as 'old'."""
        listing = self._svc().users().messages().list(
            userId="me", labelIds=["INBOX"], maxResults=max_results).execute()
        return [m["id"] for m in listing.get("messages", [])]

    def new_inbox_message_ids(self, start_history_id: str) -> tuple[list[str], str]:
        """Ids of messages added to the INBOX since start_history_id (oldest first),
        and the history id to save for next time."""
        svc = self._svc()
        ids: list[str] = []
        newest = start_history_id
        page_token = None
        while True:
            kwargs = dict(userId="me", startHistoryId=start_history_id,
                          historyTypes=["messageAdded"], labelId="INBOX")
            if page_token:
                kwargs["pageToken"] = page_token
            try:
                resp = svc.users().history().list(**kwargs).execute()
            except Exception as exc:
                if _http_status(exc) == 404:
                    raise HistoryExpiredError("Saved history id is too old.") from exc
                raise
            for record in resp.get("history", []):
                for added in record.get("messagesAdded", []):
                    msg = added.get("message", {})
                    labels = set(msg.get("labelIds", []))
                    if "INBOX" not in labels or labels & {"SENT", "DRAFT"}:
                        continue
                    if msg.get("id") and msg["id"] not in ids:
                        ids.append(msg["id"])
            newest = str(resp.get("historyId", newest))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return ids, newest

    def headers_for_ids(self, ids: list[str]) -> list[EmailHeader]:
        """Headers for these ids. An email deleted in the meantime (404) is skipped."""
        svc = self._svc()
        out: list[EmailHeader] = []
        for mid in ids:
            try:
                msg = svc.users().messages().get(
                    userId="me", id=mid, format="metadata",
                    metadataHeaders=["From", "Subject", "Date"]).execute()
            except Exception as exc:
                if _http_status(exc) == 404:
                    continue
                raise
            out.append(parse_message(msg))
        return out

    def unread_count(self) -> int:
        """Unread mails in the inbox (one cheap call)."""
        label = self._svc().users().labels().get(userId="me", id="INBOX").execute()
        return int(label.get("messagesUnread", 0))
