from __future__ import annotations

import hashlib
import hmac

from app.core.config import get_settings

MAX_NOTIFY_ATTEMPTS = 5


def generate_unsubscribe_token(email: str) -> str:
    settings = get_settings()
    return hmac.new(
        settings.unsubscribe_secret_key.encode("utf-8"),
        email.strip().lower().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
