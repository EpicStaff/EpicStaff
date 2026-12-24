"""Telegram's side of a desk's built-in Telegram connector, as pure rules: which tokens and
webhook addresses Telegram takes, what an update means, how a message is rendered for
`sendMessage` and how a button tap finds its item again.

No I/O here: the Bot API calls go through `application.ports.AbstractTelegramApi`.
"""

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import UUID

# The networks Telegram posts webhook updates from: django_app's `SOURCE_PRESETS["telegram"]`
# (`tables/constants/webhook_source_presets.py`), kept in step by hand, since the chat service
# imports nothing of Django's. Checked with `allowed_senders.is_allowed_sender`.
TELEGRAM_NETWORKS = ["149.154.160.0/20", "91.108.4.0/22"]
# @BotFather's token format. Also what keeps a token from reaching outside `/bot<token>/` in
# the Bot API's URL path.
BOT_TOKEN_PATTERN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{30,64}")
# The ports Telegram delivers webhooks to, None standing for the scheme's default.
WEBHOOK_PORTS = frozenset({None, 443, 80, 88, 8443})
# The updates the connector reads; Telegram sends no other kind.
ALLOWED_UPDATES = ["message", "callback_query"]
# Telegram's answers to a call made with a token that is no bot's (revoked, mistyped).
TOKEN_REJECTED_STATUSES = frozenset({401, 404})
# Telegram's limit on one message's text, in UTF-16 code units.
TEXT_LIMIT = 4096
MAX_BUTTONS_PER_ROW = 8
MAX_BUTTONS = 100
# The flow's own actions a tap sends back; the widget's others act in the browser.
TAPPED_BUTTON_ACTIONS = frozenset({"sendAction", "sendButtonTextWithParams"})
# `a:<message id hex>:<index into the message's actions>`: 38 bytes for any index below 1000,
# under Telegram's 64-byte limit on `callback_data`.
_CALLBACK_DATA = re.compile(r"a:([0-9a-f]{32}):([0-9]{1,6})")


def is_bot_token(value: str) -> bool:
    return BOT_TOKEN_PATTERN.fullmatch(value) is not None


def accepts_webhook_base(public_base_url: str) -> bool:
    """Whether Telegram delivers webhooks under this address: `https://` on a port it allows."""
    parts = urlsplit(public_base_url)
    try:
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname) and port in WEBHOOK_PORTS


@dataclass(frozen=True)
class TelegramWebhookInfo:
    """Where a desk's bot sends its updates, as Telegram's `getWebhookInfo` tells it."""

    # Empty when the bot has no webhook.
    url: str
    # Whether `url` is the desk's own webhook.
    points_here: bool
    pending_update_count: int
    # Telegram's text about its last failed delivery to `url`; shown to the desk's owner as text.
    last_error_message: str | None
    last_error_at: datetime | None


def parse_webhook_info(info, own_url: str) -> TelegramWebhookInfo | None:
    """`getWebhookInfo`'s `result` for a desk whose webhook is `own_url`; None when it names no
    url. A field missing or of another type, or a date out of range, reads as none (a count as
    0)."""
    url = info.get("url") if isinstance(info, dict) else None
    if not isinstance(url, str):
        return None
    pending = info.get("pending_update_count")
    message = info.get("last_error_message")
    error_date = info.get("last_error_date")
    return TelegramWebhookInfo(
        url=url,
        points_here=url == own_url,
        pending_update_count=_plain_int(pending) or 0,
        last_error_message=message if isinstance(message, str) and message else None,
        last_error_at=_timestamp(error_date),
    )


def _timestamp(value) -> datetime | None:
    """A Unix time as a UTC datetime; None when it is no int, 0, or out of datetime's range."""
    if not _plain_int(value):
        return None
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, ValueError, OSError):
        return None


def _plain_int(value) -> int | None:
    # bool is an int subclass; Telegram never sends one for a count or a date.
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def secret_hash(secret: str) -> str:
    """The stored form of a webhook secret: its SHA-256, hex."""
    return hashlib.sha256(secret.encode()).hexdigest()


def secret_matches(stored_hash: str | None, presented: str | None) -> bool:
    """Whether `presented` is the secret behind `stored_hash`, in constant time."""
    if stored_hash is None or presented is None:
        return False
    return hmac.compare_digest(secret_hash(presented), stored_hash)


# ---- updates ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class TelegramText:
    """A private chat's user wrote `content` (the text, else a caption).

    A command such as `/start` is text like any other: starting over is the business of the
    flow or of a bridge in front of the bot, not of the chat.
    """

    chat_id: str
    content: str


@dataclass(frozen=True)
class TelegramTap:
    """A tap on an inline button. `target` is the (message id, action index) its `callback_data`
    names; None when the data is not one the chat wrote."""

    chat_id: str
    callback_query_id: str
    target: tuple[UUID, int] | None


def parse_update(update: dict) -> TelegramText | TelegramTap | None:
    """What a webhook update asks of the desk; None for anything the connector ignores.

    Ignored: an update of another kind (an edit, a channel post, ...), a message outside a
    private chat, a message with neither text nor caption (a sticker, a bare voice note), and a
    tap on no message of a chat (inline mode, which the connector never uses).
    """
    message = update.get("message")
    if isinstance(message, dict):
        return _parse_message(message)
    query = update.get("callback_query")
    if isinstance(query, dict):
        return _parse_tap(query)
    return None


def _parse_message(message: dict) -> TelegramText | None:
    chat = message.get("chat")
    if not isinstance(chat, dict) or chat.get("type") != "private" or "id" not in chat:
        return None
    text = message.get("text")
    if isinstance(text, str) and text:
        return TelegramText(str(chat["id"]), text)
    caption = message.get("caption")
    if isinstance(caption, str) and caption:
        return TelegramText(str(chat["id"]), caption)
    return None


def _parse_tap(query: dict) -> TelegramTap | None:
    message = query.get("message")
    chat = message.get("chat") if isinstance(message, dict) else None
    if not isinstance(chat, dict) or "id" not in chat or "id" not in query:
        return None
    data = query.get("data")
    target = decode_callback_data(data) if isinstance(data, str) else None
    return TelegramTap(str(chat["id"]), str(query["id"]), target)


def encode_callback_data(message_id: UUID, index: int) -> str:
    return f"a:{message_id.hex}:{index}"


def decode_callback_data(data: str) -> tuple[UUID, int] | None:
    """The (message id, action index) of `callback_data` the chat wrote; None for any other."""
    match = _CALLBACK_DATA.fullmatch(data)
    if match is None:
        return None
    return UUID(hex=match.group(1)), int(match.group(2))


def tap_answer(actions: list | None, index: int) -> tuple[str, dict | None] | None:
    """The user message a tap on `actions[index]` stands for: (content, action), as the widget
    sends it; None when that item is no button the chat renders as one to tap.

    A button sends its text and `{type, action, text, params?}`; a prompt sends its text alone.
    """
    if not isinstance(actions, list) or not 0 <= index < len(actions):
        return None
    item = actions[index]
    if _callback_button(item) is None:
        return None
    if item["type"] == "prompt":
        return item["text"], None
    action = {"type": item["type"], "action": item["action"], "text": item["text"]}
    if "params" in item:
        action["params"] = item["params"]
    return item["text"], action


# ---- rendering ---------------------------------------------------------------------------------


def send_message_bodies(
    chat_id: str,
    message_id: UUID,
    content: str,
    actions: list | None,
    *,
    sender_name: str | None = None,
) -> list[dict]:
    """The `sendMessage` calls that show a message in the chat, in order; none for a text of
    only whitespace, which Telegram cannot show (its keyboard goes too).

    The text goes as it is: no `parse_mode`, so nothing in it is markup. `sender_name` (an
    operator's visible name; None for the bot's and the system's messages) heads the first
    part as `<name>:` on a line of its own and counts toward that part's limit. Text over
    Telegram's limit is split (`split_text`); the inline keyboard built from `actions`
    (`inline_keyboard`) goes on the last part. Deterministic: a retry renders the same parts,
    so it can start after those already sent.
    """
    if not content.strip():
        return []
    heading = "" if sender_name is None else f"{sender_name}:\n"
    # The content is split on its own, so no cut lands on the heading's line break.
    parts = split_text(content, first_limit=TEXT_LIMIT - _utf16_units(heading))
    parts[0] = heading + parts[0]
    # Telegram refuses a text of only whitespace, and a refusal would drop the whole message.
    bodies = [{"chat_id": chat_id, "text": part} for part in parts if part.strip()]
    keyboard = inline_keyboard(message_id, actions)
    if keyboard:
        bodies[-1]["reply_markup"] = {"inline_keyboard": keyboard}
    return bodies


def split_text(text: str, limit: int = TEXT_LIMIT, *, first_limit: int | None = None) -> list[str]:
    """`text` in parts of at most `limit` UTF-16 code units, each as long as it can be; the
    first part at most `first_limit`, when given (room left for a heading).

    A part ends at the last newline inside the limit, else the last space; the break itself
    is dropped. A run of text without either is cut at the limit, never inside a character.
    """
    parts = []
    part_limit = limit if first_limit is None else first_limit
    while _utf16_units(text) > part_limit:
        window = text[: _prefix_within(text, part_limit)]
        cut = window.rfind("\n")
        if cut <= 0:
            cut = window.rfind(" ")
        if cut <= 0:
            parts.append(window)
            text = text[len(window) :]
        else:
            parts.append(window[:cut])
            text = text[cut + 1 :]
        part_limit = limit
    parts.append(text)
    return parts


def _utf16_units(text: str) -> int:
    return sum(2 if ord(character) > 0xFFFF else 1 for character in text)


def _prefix_within(text: str, limit: int) -> int:
    """How many characters of `text` fit in `limit` UTF-16 code units."""
    units = 0
    for count, character in enumerate(text):
        units += 2 if ord(character) > 0xFFFF else 1
        if units > limit:
            return count
    return len(text)


def inline_keyboard(message_id: UUID, actions: list | None) -> list[list[dict]]:
    """The inline keyboard rows for a message's `actions`; empty when none can be shown.

    Buttons the flow handles (`sendAction`, `sendButtonTextWithParams`) and prompts become
    callback buttons naming the item (`encode_callback_data`); a link to an absolute http(s)
    URL becomes a URL button. Every other item is left out: Telegram has nothing to show it
    with. Items of one `sequence` share a row, in order, wrapped at MAX_BUTTONS_PER_ROW; an
    item without one has its own. Buttons past MAX_BUTTONS are dropped.
    """
    if not isinstance(actions, list):
        return []
    rows: list[list[dict]] = []
    row_of_sequence: dict[int | str, list[dict]] = {}
    for index, item in enumerate(actions):
        button = _button(message_id, index, item)
        if button is None:
            continue
        sequence = item.get("sequence")
        if not isinstance(sequence, int | str):
            rows.append([button])
        elif sequence in row_of_sequence:
            row_of_sequence[sequence].append(button)
        else:
            row_of_sequence[sequence] = [button]
            rows.append(row_of_sequence[sequence])
    wrapped = [
        row[start : start + MAX_BUTTONS_PER_ROW]
        for row in rows
        for start in range(0, len(row), MAX_BUTTONS_PER_ROW)
    ]
    return _first_buttons(wrapped, MAX_BUTTONS)


def _first_buttons(rows: list[list[dict]], limit: int) -> list[list[dict]]:
    kept = []
    for row in rows:
        if limit <= 0:
            break
        kept.append(row[:limit])
        limit -= len(kept[-1])
    return kept


def _button(message_id: UUID, index: int, item) -> dict | None:
    callback = _callback_button(item)
    if callback is not None:
        return {"text": callback, "callback_data": encode_callback_data(message_id, index)}
    url = _link_url(item)
    if url is not None:
        return {"text": item["text"], "url": url}
    return None


def _callback_button(item) -> str | None:
    """The label of an item a tap sends back to the flow; None for any other item."""
    if not isinstance(item, dict) or not _label(item):
        return None
    if item.get("type") == "prompt":
        return item["text"]
    if item.get("type") == "button" and item.get("action") in TAPPED_BUTTON_ACTIONS:
        return item["text"]
    return None


def _link_url(item) -> str | None:
    if not isinstance(item, dict) or item.get("type") != "link" or not _label(item):
        return None
    params = item.get("params")
    url = params.get("url") if isinstance(params, dict) else None
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    return url if parts.scheme in ("http", "https") and parts.netloc else None


def _label(item: dict) -> bool:
    text = item.get("text")
    return isinstance(text, str) and bool(text.strip())
