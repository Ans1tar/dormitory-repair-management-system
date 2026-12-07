"""CSRF protection for session-authenticated HTML forms."""

import hmac
import secrets

from flask import abort, request, session


def csrf_token() -> str:
    """Return the current session's unpredictable form token."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def protect_forms() -> None:
    """Reject modifying requests without the matching session token."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    expected = session.get("csrf_token", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
        abort(400, description="页面已过期，请刷新页面后重新提交。")
