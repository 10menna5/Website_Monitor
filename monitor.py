import argparse
import logging
import os
import sys

import requests
from bs4 import BeautifulSoup

TARGET_URL = "https://apps.emys.gov.eg/youth/youth_train"
EXPECTED_PAGE_TEXT = "رحلات قطار الشباب"
CLOSED_PHRASE = "لا توجد أفواج مفتوحة للحجز حالياً"
UPCOMING_PHRASE = "فوج قادم"

REQUEST_TIMEOUT_SECONDS = 30
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> None:
    """Send a message via the Telegram Bot API."""
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": False,
    }
    response = requests.post(api_url, json=payload, timeout=15)
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")


def fetch_page_text(url: str) -> str | None:
    """
    Fetch the target URL and return normalized page text if valid.
    Returns None for temporary network/HTTP failures or unexpected page content.
    """
    try:
        response = requests.get(
            url,
            headers=REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.exceptions.RequestException as exc:
        logger.warning("Temporary connection error while fetching %s: %s", url, exc)
        return None

    if response.status_code != 200:
        logger.warning(
            "Non-200 HTTP status (%s) from %s; ignoring as temporary error.",
            response.status_code,
            url,
        )
        return None

    # Decode explicitly as UTF-8 first (page declares <meta charset="UTF-8">)
    # so missing HTTP charset headers never corrupt Arabic text.
    html = response.content.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")

    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    body_text = soup.get_text(" ", strip=True)
    normalized_text = " ".join(f"{title_text} {body_text}".split())

    if EXPECTED_PAGE_TEXT not in normalized_text:
        logger.warning(
            "Page did not contain expected verification text '%s'; "
            "skipping to avoid false positive.",
            EXPECTED_PAGE_TEXT,
        )
        return None

    return normalized_text


def check_booking_status() -> tuple[bool, list[str]]:
    """
    Check the Youth Train page and return (should_alert, reasons).
    Returns (False, []) if booking is still closed or if check was inconclusive.
    """
    page_text = fetch_page_text(TARGET_URL)
    if page_text is None:
        return False, []

    reasons: list[str] = []
    if CLOSED_PHRASE not in page_text:
        reasons.append(f"Phrase disappeared: '{CLOSED_PHRASE}'")
    if UPCOMING_PHRASE not in page_text:
        reasons.append(f"Phrase changed or disappeared: '{UPCOMING_PHRASE}'")

    if not reasons:
        logger.info(
            "Verified page '%s': booking is still closed ('%s' and '%s' present).",
            EXPECTED_PAGE_TEXT,
            CLOSED_PHRASE,
            UPCOMING_PHRASE,
        )
        return False, []

    logger.info("Booking change detected! Reasons: %s", "; ".join(reasons))
    return True, reasons


def get_telegram_credentials() -> tuple[str, str]:
    """Read required Telegram credentials from environment variables."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables must be set."
        )
    return bot_token, chat_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor Youth Train booking page.")
    parser.add_argument(
        "--test-telegram",
        action="store_true",
        help="Send a test Telegram message and exit.",
    )
    args = parser.parse_args()

    test_env = os.getenv("TEST_TELEGRAM", "").strip().lower() in {"1", "true", "yes"}
    if args.test_telegram or test_env:
        bot_token, chat_id = get_telegram_credentials()
        test_msg = (
            "Test notification from Youth Train Monitor.\n"
            "Your Telegram bot and GitHub Secrets are configured correctly!\n"
            f"Monitored page: {TARGET_URL}"
        )
        send_telegram_message(bot_token, chat_id, test_msg)
        logger.info("Test Telegram message sent successfully.")
        return 0

    should_alert, reasons = check_booking_status()
    if not should_alert:
        return 0

    bot_token, chat_id = get_telegram_credentials()
    reason_lines = "\n".join(f"- {reason}" for reason in reasons)
    alert_msg = (
        "🚨 Youth Train Booking Update!\n\n"
        "Booking appears to be OPEN (or cohort status changed) on the Youth Train page.\n"
        f"Detected changes:\n{reason_lines}\n\n"
        f"Book now: {TARGET_URL}"
    )
    send_telegram_message(bot_token, chat_id, alert_msg)
    logger.info("Alert notification sent via Telegram.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        logger.error("Fatal error: %s", exc)
        sys.exit(1)
