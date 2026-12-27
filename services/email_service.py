"""Transactional email API. The stored newspaper and idempotency key are reused."""
import logging
import httpx

log = logging.getLogger(__name__)


class EmailError(RuntimeError):
    pass


def send_email(api_key: str, delivery: dict, issue: dict) -> str:
    # Avoid logging secrets, request bodies or recipient addresses.
    try:
        with httpx.Client(timeout=httpx.Timeout(30, connect=10)) as client:
            response = client.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {api_key}",
                         "Idempotency-Key": delivery["idempotency_key"],
                         "Content-Type": "application/json"},
                json={"from": delivery["sender"], "to": [delivery["recipient"]],
                      "subject": issue["subject"], "html": issue["html_content"],
                      "text": issue["text_content"]},
            )
    except httpx.HTTPError as exc:
        raise EmailError(f"Resend request failed ({type(exc).__name__}); acceptance may be unknown") from exc
    if not response.is_success:
        raise EmailError(
            f"Resend HTTP {response.status_code}: {response.text}"
        )
    try:
        provider_id = response.json()["id"]
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise ValueError("Missing message ID")
    except (ValueError, KeyError, TypeError) as exc:
        raise EmailError("Resend returned no usable message ID; acceptance may be unknown") from exc
    log.info("Email accepted by Resend (message ID: %s)", provider_id)
    return provider_id
