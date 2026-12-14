"""Verification Command Handlers"""
import asyncio
from contextlib import asynccontextmanager
import itertools
import logging
import os
import time
from typing import Callable, Optional

import httpx
from telegram import Update
from telegram.constants import ChatAction
from telegram.error import RetryAfter, TelegramError
from telegram.ext import ContextTypes

from Boltnew.sheerid_verifier import SheerIDVerifier as BoltnewVerifier
from config import VERIFY_COST
from database_mysql import Database
from k12.sheerid_verifier import SheerIDVerifier as K12Verifier
from military.sheerid_verifier import SheerIDVerifier as MilitaryVerifier
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from spotify.sheerid_verifier import SheerIDVerifier as SpotifyVerifier
from utils import platforms
from utils.verification_progress import run_with_progress
from utils.checks import reject_group_command
from utils.sheerid_base import BaseSheerIDVerifier
from utils.messages import (
    get_insufficient_balance_message,
    get_verify_usage_message,
    pick,
)
from youtube.sheerid_verifier import SheerIDVerifier as YouTubeVerifier

try:
    from utils.concurrency import get_verification_semaphore
except ImportError:
    def get_verification_semaphore(verification_type: str):
        return asyncio.Semaphore(3)

logger = logging.getLogger(__name__)

_ANDROID_DEVICE_LOCK = asyncio.Lock()
_ANDROID_LOCK_OWNER: Optional[str] = None


class _AndroidDeviceBusy(Exception):
    def __init__(self, owner: str):
        super().__init__(owner)
        self.owner = owner


@asynccontextmanager
async def _android_device_guard(owner: str):
    """Ensure only one Android ADB/Frida operation touches the container at a time."""
    global _ANDROID_LOCK_OWNER
    if _ANDROID_DEVICE_LOCK.locked():
        raise _AndroidDeviceBusy(_ANDROID_LOCK_OWNER or "another task")
    await _ANDROID_DEVICE_LOCK.acquire()
    _ANDROID_LOCK_OWNER = owner
    try:
        yield
    finally:
        _ANDROID_LOCK_OWNER = None
        if _ANDROID_DEVICE_LOCK.locked():
            _ANDROID_DEVICE_LOCK.release()


async def _safe_edit_text(
    message, text: str, parse_mode: Optional[str] = None
) -> None:
    """Safely edit a status message so TelegramError does not trigger a false refund."""
    for attempt in (1, 2):
        try:
            await message.edit_text(text, parse_mode=parse_mode)
            return
        except RetryAfter as exc:
            # Telegram asked for a pause; wait once, then give up quietly.
            if attempt == 2:
                return
            await asyncio.sleep(min(float(getattr(exc, "retry_after", 2)), 5.0))
        except TelegramError as exc:
            # A silent failure left the user with a message that never changed,
            # so the reason goes to the log at least once per edit.
            logger.warning("Status message edit failed: %s", exc)
            return


# One frame per edit: the card moves, so the user sees the bot is alive.
_SPINNER = itertools.cycle(("◐", "◓", "◑", "◒"))
RULE = "━━━━━━━━━━━━━━"
# A stage keyword maps to a rough share of the whole run. The newest stage
# only moves the bar forward, so a late message never pulls it back.
_STAGE_PROGRESS = (
    (("checking the verification",), 5),
    (("submitting one", "waiting for the", "submitting a task"), 15),
    (("submitting information",), 25),
    (("temporary mailbox", "asking sheerid to send its email"), 35),
    (("waiting for the sheerid email",), 40),
    (("email code", "email received"), 50),
    (("skip the sso",), 55),
    (("upload slot",), 60),
    (("uploading document", "documents uploaded"), 80),
    (("finalizing",), 90),
    (("checking the review status",), 95),
)


def _progress_percent(stage: str) -> int:
    """Return a 0-100 estimate for a stage, from its words only."""
    text = (stage or "").lower()
    percent = 0
    for keys, value in _STAGE_PROGRESS:
        if any(key in text for key in keys):
            percent = max(percent, value)
    return percent


def _progress_bar(percent: int, width: int = 10) -> str:
    """Draw the bar plus the percentage, e.g. ▰▰▰▱▱▱▱▱▱▱  30%."""
    filled = max(0, min(width, int(round(percent / 100 * width))))
    return "▰" * filled + "▱" * (width - filled) + f"  {percent:>3}%"


async def _keep_typing(message) -> None:
    """Show the typing mark in the chat, so a slow step never looks stuck."""
    bot = getattr(message, "get_bot", None)
    if bot is None:
        return
    await bot().send_chat_action(
        chat_id=message.chat_id, action=ChatAction.TYPING
    )


def _status_editor(message, service_name: str, verification_id: str):
    """Edit one status message in place: a live card with bar, ID and step."""
    started = time.monotonic()
    highest = [0]

    async def edit(stage: str) -> None:
        elapsed = int(time.monotonic() - started)
        highest[0] = max(highest[0], _progress_percent(stage))
        await _safe_edit_text(
            message,
            f"{next(_SPINNER)} {service_name}\n"
            f"{RULE}\n"
            f"{_progress_bar(highest[0])}\n"
            f"🔗 ID: {verification_id}\n"
            f"⏱ Elapsed: {elapsed}s\n"
            f"⚙️ Step: {stage}",
        )

    return edit


def _short_reason(text: object, limit: int = 220) -> str:
    """Return a one-line reason for the user, without a Python traceback."""
    reason = " ".join(str(text).split())
    if not reason:
        return "no reason was returned"
    return reason if len(reason) <= limit else reason[: limit - 1] + "…"


def _queue_notice(manual_token) -> str:
    if manual_token:
        return "Queued. Using the supplied token; no solver task will be purchased."
    return (
        "Queued. If a solver task is requested, the provider may charge even if "
        "SheerID rejects it. No automatic resubmission."
    )


async def _verify_with_progress(
    verifier, captcha_token, message, service_name: str = "Verification", verification_id: str = ""
):
    return await run_with_progress(
        lambda: verifier.verify(captcha_token=captcha_token),
        _status_editor(message, service_name, verification_id or "unknown"),
        keep_typing=lambda: _keep_typing(message),
    )


def _history_status(result: dict) -> str:
    if not result["success"]:
        return "failed"
    return "pending" if result.get("pending", True) else "success"


def _submission_message(result: dict, service: str) -> str:
    if result.get("pending", True):
        message = (
            f"📨 {service}\n"
            f"{RULE}\n"
            "✅ Document submitted. SheerID will review it.\n"
            "⏳ Eligibility is not confirmed yet."
        )
    else:
        message = (
            f"🎉 {service}\n"
            f"{RULE}\n"
            "✅ SheerID approved this verification."
        )
    if result.get("session_replaced"):
        message += (
            "\n\nNote: the link was no longer usable "
            f"({result.get('session_note') or 'expired or closed verification'}), "
            "so a new SheerID verification was started and used for this submission."
        )
    if result.get("verification_id"):
        message += f"\nVerification ID: {result['verification_id']}"
    if result.get("redirect_url"):
        message += f"\nRedirect URL: {result['redirect_url']}"
    return message


def _captcha_failure_message(result: dict) -> str:
    state = result.get("captcha_state") or {}
    details = result.get("rejection_details") or {}
    source = state.get("token_source") if details.get("token_submitted", True) else "none"
    note = {
        "manual": "The supplied token was used; no solver task was requested.",
        "solver": "The solver returned a token, not a verification decision. Provider charges may still apply.",
        "none": "The rejected request did not carry a CAPTCHA token.",
    }.get(source, "")
    reason = "SheerID requires a CAPTCHA token" if source == "none" else "SheerID rejected the CAPTCHA token"
    if details:
        reason += (
            f" (HTTP {details['http_status']}, {details.get('current_step') or 'unknown step'}: "
            f"{', '.join(details['error_ids'])})"
        )
    return (
        f"❌ Submission failed: {reason}.\n"
        f"{note}\nNo automatic retry. The response does not explain why. "
        "Continue on the official verification page or contact program support.\n\n"
        f"Refunded {VERIFY_COST} bot credit(s); this does not refund any solver fee."
    )


def _link_problem(verifier_class, verification_id: str) -> Optional[str]:
    """Ask SheerID about the link before a credit is taken.

    A closed, unknown, or already-finished link costs the user a credit and a
    solver fee for nothing, so it is refused here with a clear message.
    """
    check = getattr(verifier_class, "link_problem", None)
    if not callable(check):
        return None
    try:
        return check(verification_id)
    except Exception as exc:  # a pre-check must never block a good link
        logger.info("Link pre-check failed, continuing: %s", exc)
        return None


def _step_failure_message(result: dict) -> str:
    """Name the SheerID step that failed and the evidence it returned."""
    details = result.get("step_error") or {}
    step = details.get("step") or "SheerID step"
    if str(step) == "Start verification":
        # The link is closed and SheerID will not let the bot start a new
        # verification, so the raw status and errorIds add nothing.
        return (
            "🔒 This SheerID link is closed\n"
            f"{RULE}\n"
            f"{_short_reason(result.get('message') or '')}\n"
            "🔁 No automatic retry was made.\n"
            f"💳 Refunded {VERIFY_COST} bot credit(s) — solver fees are not refunded."
        )
    if "fraudRulesReject" in (details.get("error_ids") or []):
        # SheerID's risk rules refused the submission, so the link is dead and
        # no status code or error list changes that. One short card only, with
        # several wordings so a second run does not show the same text.
        return "\n".join(
            [
                pick(
                    (
                        "🚫 SheerID refused this attempt",
                        "🛑 SheerID stopped this run",
                        "⛔ This run was blocked by SheerID",
                    )
                ),
                RULE,
                "🔒 Cause: its fraud rules refused the submission (fraudRulesReject).",
                "🧾 This link is finished. Do not send it again.",
                f"💳 Refunded {VERIFY_COST} bot credit(s).",
                "",
                pick(
                    (
                        "▶️ Open the offer page again, copy the new link, and send it here.",
                        "▶️ Start a fresh offer from the offer page, then send its new link here.",
                        "▶️ Get a new link from the offer page and send it here.",
                    )
                ),
            ]
        )
    status = details.get("http_status")
    current = details.get("current_step") or "unknown"
    error_ids = ", ".join(details.get("error_ids") or []) or "none"
    lines = [
        f"❌ {step} failed",
        f"HTTP status: {status if status is not None else 'unknown'}",
        f"Step reported by SheerID: {current}",
        f"errorIds: {error_ids}",
    ]
    if details.get("system_error_message"):
        lines.append(f"Details: {details['system_error_message']}")
    if current == "error" or "invalidStep" in (details.get("error_ids") or []):
        if str(step).startswith("Email loop"):
            lines += [
                "",
                "SheerID refused to cancel the email step, so this verification cannot "
                "continue. It now waits for a code sent to the school email inbox. "
                "Open a new offer link and run the command again.",
            ]
        else:
            lines += [
                "",
                "SheerID has closed that verification, so the same link cannot be reused. "
                "Open the offer page again to get a new verification link, then run the command with it.",
            ]
    lines += [
        "",
        "🔁 No automatic retry was made.",
        f"💳 Refunded {VERIFY_COST} bot credit(s) — solver fees are not refunded.",
    ]
    return "\n".join(lines)


def _captcha_problem(result: dict) -> bool:
    """Return True when the result describes a SheerID CAPTCHA rejection."""
    if "captcha_rejected" in result:
        return bool(result["captcha_rejected"])
    # Older verifier results did not expose structured rejection state.
    return "invalidCaptchaToken" in result.get("message", "")


async def _handle_standard_verification(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    verifier_class,
    command_name: str,
    verification_type: str,
    service_name: str,
    parse_func: Callable[[str], Optional[str]],
):
    """Shared verification flow for /verify, /verify2, /verify3, /verify5, /verify6."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message(command_name, service_name)
        )
        return

    url = context.args[0]
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    verification_id = parse_func(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    # В режиме SHEERID_EMAIL_MODE=manual бот спрашивает email у пользователя,
    # подставляет его в форму и затем ждёт код/ссылку из письма.
    if (os.getenv("SHEERID_EMAIL_MODE") or "").strip().lower() == "manual":
        from handlers.manual_email_commands import start_manual_email_verification

        await start_manual_email_verification(
            update,
            context,
            db,
            verifier_class=verifier_class,
            command_name=command_name,
            verification_type=verification_type,
            service_name=service_name,
            parse_func=parse_func,
            cost=VERIFY_COST,
            url=url,
            captcha_token=captcha_token,
        )
        return

    # One verifier (one browser, one HTTP client, one profile) is used for the
    # pre-checks and for the whole verification, all on the same worker thread
    # outside the asyncio event loop (required by Playwright Sync API).
    verifier = verifier_class(verification_id)
    # Подхватываем закреплённую sticky-сессию прокси из /createsession, если она активна.
    try:
        from utils import proxy_session

        proxy_session.apply_to_verifier(verifier, update.effective_user.id)
    except Exception as exc:
        logger.warning("Sticky session lookup failed: %s", exc)
    charged = False
    early_reply: Optional[str] = None
    processing_msg = None

    def _run_all():
        nonlocal charged, early_reply
        try:
            # Open the real browser first, so the HTTP requests below carry the
            # browser's User-Agent and cookies instead of an empty one.
            # A Decodo/residential session sometimes fails the first open;
            # one retry with a fresh sticky session covers that without
            # burning a new verification link.
            last_exc = None
            for attempt in (1, 2):
                try:
                    verifier.open_browser(headless=False)
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    logger.warning(
                        "Browser open attempt %d failed: %s", attempt, exc
                    )
                    try:
                        verifier.close()
                    except Exception:
                        pass
                    if not getattr(verifier, "lock_session", False):
                        verifier.session_id = None
                    verifier._browser = None
            if last_exc is not None:
                early_reply = f"Browser unavailable: {last_exc}"
                return None

            problem = verifier.check_problem()
            if problem:
                early_reply = problem
                return None

            checked_step = verifier.check_step()
            # Only lock an expected step when we actually read one. An empty
            # string from a failed pre-check must not later reject a valid
            # collectStudentPersonalInfo.
            if checked_step:
                verifier._expected_step = checked_step

            if not db.deduct_balance(user_id, VERIFY_COST):
                early_reply = "Failed to deduct credits. Please try again later."
                return None
            charged = True

            return verifier.verify(captcha_token=captcha_token)
        finally:
            try:
                verifier.close()
            except Exception:
                pass

    async def _ensure_processing_msg():
        nonlocal processing_msg
        if processing_msg is None:
            processing_msg = await update.message.reply_text(
                f"Starting {service_name} verification...\n"
                f"Verification ID: {verification_id}\n"
                f"Deducted {VERIFY_COST} credit(s)\n\n"
                f"{_queue_notice(captcha_token)}"
            )
        return processing_msg

    async def _edit_progress(stage: str):
        msg = await _ensure_processing_msg()
        editor = _status_editor(msg, service_name, verification_id or "unknown")
        await editor(stage)

    try:
        semaphore = get_verification_semaphore(verification_type)

        if semaphore.locked():
            processing_msg = await update.message.reply_text(
                f"⏳ {service_name}: all slots are busy right now.\n"
                f"Verification ID: {verification_id}\n"
                f"You are in the queue; this message changes when your run starts."
            )

        async with semaphore:
            result = await run_with_progress(
                _run_all,
                _edit_progress,
                keep_typing=lambda: _keep_typing(processing_msg or update.message),
            )

        if early_reply is not None:
            if processing_msg is not None:
                await _safe_edit_text(processing_msg, early_reply)
            else:
                await update.message.reply_text(early_reply)
            return

        await _ensure_processing_msg()

        db.add_verification(
            user_id,
            verification_type,
            url,
            _history_status(result),
            str(result),
            result.get("verification_id") or verification_id,
        )

        if result["success"]:
            await _safe_edit_text(processing_msg, _submission_message(result, service_name))
        else:
            if charged:
                db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result),
                )
            elif result.get("step_error"):
                await _safe_edit_text(
                    processing_msg,
                    _step_failure_message(result),
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ {service_name}: verification failed\n"
                    f"Verification ID: {verification_id}\n"
                    f"Reason: {_short_reason(error_msg)}\n\n"
                    f"Refunded {VERIFY_COST} credit(s); this does not refund any solver fee.",
                )
    except Exception as e:
        logger.error("%s verification error: %s", service_name, e)
        refund_note = ""
        if charged:
            db.add_balance(user_id, VERIFY_COST)
            refund_note = (
                f"\n\nRefunded {VERIFY_COST} credit(s); this does not refund any solver fee."
            )
        error_text = (
            f"❌ {service_name}: verification stopped before it finished\n"
            f"Verification ID: {verification_id}\n"
            f"Reason: {_short_reason(e)}{refund_note}"
        )
        if processing_msg is not None:
            await _safe_edit_text(processing_msg, error_text)
        else:
            await update.message.reply_text(error_text)


async def verify_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify command - Gemini One Pro."""
    await _handle_standard_verification(
        update, context, db, OneVerifier, "/verify", "gemini_one_pro", "Gemini One Pro",
        OneVerifier.parse_verification_id,
    )


async def verify2_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify2 command - ChatGPT Teacher K12."""
    await _handle_standard_verification(
        update, context, db, K12Verifier, "/verify2", "chatgpt_teacher_k12", "ChatGPT Teacher K12",
        K12Verifier.parse_verification_id,
    )


async def verify3_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify3 command - Spotify Student."""
    await _handle_standard_verification(
        update, context, db, SpotifyVerifier, "/verify3", "spotify_student", "Spotify Student",
        SpotifyVerifier.parse_verification_id,
    )


async def verify4_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify4 command - Bolt.new Teacher."""
    platform = platforms.get_platform("bolt")
    if platform and platform.disabled:
        await update.message.reply_text(
            f"⛔ {platform.name} is closed.\n"
            f"{platform.closed_note or 'The offer is no longer available.'}\n"
            "No credit was taken."
        )
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message("/verify4", "Bolt.new Teacher")
        )
        return

    url = context.args[0]
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    external_user_id = BoltnewVerifier.parse_external_user_id(url)
    verification_id = BoltnewVerifier.parse_verification_id(url)

    if not external_user_id and not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    if not db.deduct_balance(user_id, VERIFY_COST):
        await update.message.reply_text("Failed to deduct credits. Please try again later.")
        return

    processing_msg = await update.message.reply_text(
        f"🚀 Starting Bolt.new Teacher verification...\n"
        f"Deducted {VERIFY_COST} credit(s)\n\n"
        f"{_queue_notice(captcha_token)}"
    )

    semaphore = get_verification_semaphore("bolt_teacher")

    try:
        async with semaphore:
            with BoltnewVerifier(url, verification_id=verification_id) as verifier:
                result = await _verify_with_progress(
                    verifier, captcha_token, processing_msg, "Bolt.new Teacher", verification_id or ""
                )

        if not result.get("success"):
            db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result),
                )
            elif result.get("step_error"):
                await _safe_edit_text(
                    processing_msg,
                    _step_failure_message(result),
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Bolt.new Teacher: document submission failed\n"
                    f"Verification ID: {verification_id or 'unknown'}\n"
                    f"Reason: {_short_reason(error_msg)}\n\n"
                    f"Refunded {VERIFY_COST} credit(s); this does not refund any solver fee.",
                )
            return

        vid = result.get("verification_id", "")
        if not vid:
            db.add_balance(user_id, VERIFY_COST)
            await _safe_edit_text(
                processing_msg,
                f"❌ Failed to obtain verification ID\n\n"
                f"Refunded {VERIFY_COST} credit(s)",
            )
            return

        await _safe_edit_text(
            processing_msg,
            f"✅ Document submitted!\n"
            f"📋 Verification ID: `{vid}`\n\n"
            f"🔍 Polling for reward code...\n"
            f"(Waiting up to 20 seconds)",
            parse_mode="Markdown",
        )

        code = await _auto_get_reward_code(vid, max_wait=20, interval=5)

        if code:
            result_msg = (
                f"🎉 Verification succeeded!\n\n"
                f"✅ Document submitted\n"
                f"✅ Review approved\n"
                f"✅ Code retrieved\n\n"
                f"🎁 Code: `{code}`\n"
            )
            if result.get("redirect_url"):
                result_msg += f"\n🔗 Redirect URL:\n{result['redirect_url']}"

            await _safe_edit_text(processing_msg, result_msg, parse_mode="Markdown")

            db.add_verification(
                user_id,
                "bolt_teacher",
                url,
                "success",
                f"Code: {code}",
                vid,
            )
        else:
            await _safe_edit_text(
                processing_msg,
                f"✅ Document submitted successfully!\n\n"
                f"⏳ The code is not ready yet (review typically takes 1-5 minutes)\n\n"
                f"📋 Verification ID: `{vid}`\n\n"
                f"💡 Check status later with:\n"
                f"`/getV4Code {vid}`\n\n"
                f"Note: Credits have already been consumed; checking status is free.",
                parse_mode="Markdown",
            )

            db.add_verification(
                user_id,
                "bolt_teacher",
                url,
                "pending",
                "Waiting for review",
                vid,
            )

    except Exception as e:
        logger.error("Bolt.new verification error: %s", e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ Bolt.new Teacher: verification stopped before it finished\n"
            f"Verification ID: {verification_id or 'unknown'}\n"
            f"Reason: {_short_reason(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s); this does not refund any solver fee.",
        )


class ReviewRejected(Exception):
    """SheerID reported a terminal review error, not a polling timeout."""


async def _auto_get_reward_code(
    verification_id: str,
    max_wait: int = 20,
    interval: int = 5,
) -> Optional[str]:
    """Poll SheerID verification status briefly for a reward code."""
    start_time = time.time()

    _proxy = None
    try:
        import config as _cfg

        _proxy = getattr(_cfg, "SHEERID_PROXY", "") or os.getenv("SHEERID_PROXY", "")
    except Exception:
        _proxy = os.getenv("SHEERID_PROXY", "")
    async with httpx.AsyncClient(timeout=30.0, proxy=_proxy or None) as client:
        while True:
            elapsed = int(time.time() - start_time)

            if elapsed >= max_wait:
                logger.info("Auto code polling timed out (%ss); user can query manually", elapsed)
                return None

            try:
                response = await client.get(
                    f"https://my.sheerid.com/rest/v2/verification/{verification_id}"
                )

                if response.status_code == 200:
                    data = response.json()
                    current_step = data.get("currentStep")

                    if current_step == "success" and not BaseSheerIDVerifier._error_ids(data):
                        code = data.get("rewardCode") or (data.get("rewardData") or {}).get("rewardCode")
                        if code:
                            logger.info("Retrieved reward code %s in %ss", code, elapsed)
                            return code
                    elif current_step == "error" or BaseSheerIDVerifier._error_ids(data):
                        errors = BaseSheerIDVerifier._error_ids(data)
                        raise ReviewRejected(f"SheerID rejected the review: {', '.join(errors) or 'unspecified reason'}")

                await asyncio.sleep(interval)

            except ReviewRejected:
                raise
            except Exception as e:
                logger.warning("Error polling reward code: %s", e)
                await asyncio.sleep(interval)


async def verify5_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify5 command - YouTube Student Premium."""
    await _handle_standard_verification(
        update, context, db, YouTubeVerifier, "/verify5", "youtube_student", "YouTube Student Premium",
        YouTubeVerifier.parse_verification_id,
    )


async def verify6_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify6 command - ChatGPT Military (Veteran/Active Duty)."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message("/verify6", "ChatGPT Military")
        )
        return

    url = context.args[0]
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    verification_id = MilitaryVerifier.parse_verification_id(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    if not db.deduct_balance(user_id, VERIFY_COST):
        await update.message.reply_text("Failed to deduct credits. Please try again later.")
        return

    processing_msg = await update.message.reply_text(
        f"🎖️ Starting ChatGPT Military verification...\n"
        f"Verification ID: {verification_id}\n"
        f"Deducted {VERIFY_COST} credit(s)\n\n"
        f"{_queue_notice(captcha_token)}"
    )

    semaphore = get_verification_semaphore("chatgpt_military")

    try:
        async with semaphore:
            with MilitaryVerifier(verification_id) as verifier:
                result = await _verify_with_progress(
                    verifier, captcha_token, processing_msg, "ChatGPT Military", verification_id
                )

        db.add_verification(
            user_id,
            "chatgpt_military",
            url,
            _history_status(result),
            str(result),
            verification_id,
        )

        if result["success"]:
            await _safe_edit_text(processing_msg, _submission_message(result, "ChatGPT Military"))
        else:
            db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result),
                )
            elif result.get("step_error"):
                await _safe_edit_text(
                    processing_msg,
                    _step_failure_message(result),
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ ChatGPT Military: verification failed\n"
                    f"Verification ID: {verification_id}\n"
                    f"Reason: {_short_reason(error_msg)}\n\n"
                    f"Refunded {VERIFY_COST} credit(s); this does not refund any solver fee.",
                )
    except Exception as e:
        logger.error("Military verification error: %s", e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ ChatGPT Military: verification stopped before it finished\n"
            f"Verification ID: {verification_id}\n"
            f"Reason: {_short_reason(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s); this does not refund any solver fee.",
        )


async def _handle_status_query(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    command_name: str,
):
    """Shared implementation for the status commands (/getV4Code, /check)."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            f"Usage: {command_name} <verification_id>\n\n"
            f"Example: {command_name} 6929436b50d7dc18638890d0\n\n"
            "The verification_id is returned by the verification commands."
        )
        return

    verification_id = context.args[0].strip()

    processing_msg = await update.message.reply_text(
        "🔍 Querying verification code, please wait..."
    )

    try:
        _proxy = None
        try:
            import config as _cfg

            _proxy = getattr(_cfg, "SHEERID_PROXY", "") or os.getenv("SHEERID_PROXY", "")
        except Exception:
            _proxy = os.getenv("SHEERID_PROXY", "")
        async with httpx.AsyncClient(timeout=30.0, proxy=_proxy or None) as client:
            response = await client.get(
                f"https://my.sheerid.com/rest/v2/verification/{verification_id}"
            )

            if response.status_code != 200:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Query failed, status code: {response.status_code}\n\n"
                    "Please try again later or contact an admin.",
                )
                return

            data = response.json()
            current_step = data.get("currentStep")
            reward_code = data.get("rewardCode") or (data.get("rewardData") or {}).get("rewardCode")
            redirect_url = data.get("redirectUrl")

            errors = BaseSheerIDVerifier._error_ids(data)
            if current_step == "success" and not errors and reward_code:
                result_msg = "✅ Verification succeeded!\n\n"
                result_msg += f"🎉 Code: `{reward_code}`\n\n"
                if redirect_url:
                    result_msg += f"Redirect URL:\n{redirect_url}"
                await _safe_edit_text(processing_msg, result_msg, parse_mode="Markdown")
            elif current_step == "pending" and not errors:
                await _safe_edit_text(
                    processing_msg,
                    "⏳ Verification is still under review. Please try again later.\n\n"
                    "This usually takes 1-5 minutes.",
                )
            elif current_step == "error" or BaseSheerIDVerifier._error_ids(data):
                error_ids = BaseSheerIDVerifier._error_ids(data)
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Verification failed\n\n"
                    f"Errors: {', '.join(error_ids) if error_ids else 'Unknown error'}",
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"⚠️ Current status: {current_step}\n\n"
                    "Code has not been generated yet. Please try again later.",
                )

    except Exception as e:
        logger.error("Failed to fetch verification status: %s", e)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred while querying: {str(e)}\n\n"
            "Please try again later or contact an admin.",
        )


async def getV4Code_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /getV4Code command - fetch Bolt.new Teacher reward code."""
    await _handle_status_query(update, context, db, "/getV4Code")


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /check command - fetch the status of any verification."""
    await _handle_status_query(update, context, db, "/check")


async def createsession_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Create a sticky proxy session and send the browser proxy to the user."""
    if await reject_group_command(update):
        return
    user_id = update.effective_user.id
    state = ""
    if context.args:
        state = context.args[0].strip().lower()[:2]
    from utils import proxy_session

    # Подбираем чистый US IP в фоновом потоке, чтобы не блокировать цикл событий бота.
    record, data, note = await asyncio.to_thread(
        proxy_session.create_clean_session, user_id, state
    )
    proxy = record.get("proxy") or ""
    if not proxy:
        await update.message.reply_text(
            "Proxy is not configured. Set SHEERID_PROXY in .env first."
        )
        return
    parts = proxy_session.proxy_parts(proxy)
    if isinstance(data, dict):
        detected = proxy_session.state_from_region(str(data.get("region") or ""))
        if detected and not state:
            # Запоминаем штат выходного IP для вуза/таймзоны, не меняя проверенный proxy URL.
            proxy_session.remember_state(user_id, detected)
        saved_state = state or detected
        ip_line = (
            "IP: " + str(data.get("ip") or "?") + "\n"
            "Org: " + str(data.get("org") or "?") + "\n"
            "Region: " + str(data.get("region") or "?") + " / " + str(data.get("country") or "?") + "\n"
            "Saved state: " + (saved_state or "unknown")
        )
        if note:
            ip_line += "\nWarning: " + note
    else:
        ip_line = note or "IP check failed"
    lines = [
        "Sticky proxy session created (10 min).",
        "Use this proxy in your browser, open the SheerID link, then run /verify.",
        "The bot will use the same session.",
        "",
        "Host: " + parts["host"],
        "Port: " + parts["port"],
        "User: " + parts["username"],
        "Pass: " + parts["password"],
        "",
        "URL:",
        parts["url"],
        "",
        ip_line,
        "Session: " + record["session_id"][:16],
    ]
    await update.message.reply_text("\n".join(lines))


async def glogin_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Log into Google on the Android emulator (same as /g1run, login only)."""
    if await reject_group_command(update):
        return
    raw = " ".join(context.args or []).strip()
    if not raw and update.message and update.message.text:
        raw = update.message.text
    from utils.account_line import parse_account_line
    from utils.android_google_login import login_google as android_login

    account = parse_account_line(raw)
    if not account:
        await update.message.reply_text(
            "Format: /glogin email:password:2fa_secret\n"
            "Example: /glogin name@gmail.com:password:BASE32SECRET\n\n"
            "Logs into the Docker Android emulator. Use /g1run to also run the script."
        )
        return

    status = await update.message.reply_text(
        "Logging into Android emulator as " + account["email"] + "..."
    )

    def _login():
        return android_login(
            account["email"],
            account["password"],
            account.get("totp_secret") or "",
        )

    try:
        result = await asyncio.to_thread(_login)
    except Exception as exc:
        await status.edit_text("Android login failed: " + str(exc))
        return

    await status.edit_text("Login result: " + result)


async def g1login_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Login Google account into the Docker Android emulator, then run the G1 script."""
    if await reject_group_command(update):
        return
    raw = " ".join(context.args or []).strip()
    if not raw and update.message and update.message.text:
        raw = update.message.text
    from utils.account_line import parse_account_line
    from utils.android_google_login import (
        DEFAULT_ADB_TARGET,
        ensure_google_one,
        ensure_play_store,
        full_prep,
        login_google as android_login,
        login_play_store,
    )
    import subprocess, sys

    account = parse_account_line(raw)
    if not account:
        await update.message.reply_text(
            "Format: /g1login email:password:2fa_secret\n"
            "Example: /g1login name@gmail.com:password:BASE32SECRET\n\n"
            "Logs into the Android emulator (Docker) and runs the SKU script.\n"
            "CapSolver is used if a captcha appears (configure CAPSOLVER_API_KEY)."
        )
        return

    try:
        async with _android_device_guard(f"/g1login ({account['email']})"):
            status = await update.message.reply_text(
                "Logging into Android emulator as " + account["email"] + "..."
            )

            def _do_login():
                return android_login(
                    account["email"],
                    account["password"],
                    account.get("totp_secret") or "",
                )

            try:
                login_result = await asyncio.to_thread(_do_login)
                ps_status = await asyncio.to_thread(ensure_play_store)
                await asyncio.to_thread(
                    login_play_store,
                    account["email"],
                    account["password"],
                    account.get("totp_secret") or "",
                )
            except Exception as exc:
                await status.edit_text("Android login failed: " + str(exc))
                return

            app_status = await asyncio.to_thread(ensure_google_one)
            prep = await asyncio.to_thread(full_prep)
            await status.edit_text(
                "Login step: " + login_result + "\n" + ps_status + "\n" + app_status + "\n" + prep + "\nStarting G1 script..."
            )

            script_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "g1-acq-plus", "android-mumu-scripts")
            script = os.path.join(script_dir, "g1stack.py")
            if not os.path.isfile(script):
                await status.edit_text("Script not found after login: " + script)
                return

            serial = (os.environ.get("ANDROID_ADB_HOST") or DEFAULT_ADB_TARGET or "").strip()
            cmd = [sys.executable, script, "--batch"]
            if serial:
                cmd.extend(["--serial", serial])
            sub_env = dict(os.environ)
            if account.get("password"):
                sub_env["G1_PURCHASE_PASSWORD"] = account["password"]

            def _run():
                proc = subprocess.run(
                    cmd,
                    cwd=script_dir,
                    env=sub_env,
                    capture_output=True,
                    text=True,
                    timeout=360,
                )
                out = (proc.stdout or "") + "\n" + (proc.stderr or "")
                return proc.returncode, out[-3800:]

            try:
                code, output = await asyncio.to_thread(_run)
            except Exception as exc:
                await status.edit_text("Script failed: " + str(exc))
                return

            msg = "Done (script exit " + str(code) + "):\n" + (output.strip() or "(no output)")
            if len(msg) > 4000:
                msg = msg[:4000] + "\n...truncated"
            await status.edit_text(msg)
    except _AndroidDeviceBusy as busy:
        await update.message.reply_text(
            f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
        )


async def g1script_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Run the G1 Frida SKU script on the already-logged-in Android account."""
    if await reject_group_command(update):
        return
    import subprocess, sys
    from utils.android_google_login import DEFAULT_ADB_TARGET

    args = context.args or []
    mode = (args[0] if args else "batch").strip().lower()
    dry = "--dry" in args or "dry" in args

    script_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "g1-acq-plus", "android-mumu-scripts")
    script = os.path.join(script_dir, "g1stack.py")
    if not os.path.isfile(script):
        await update.message.reply_text("Script not found: " + script)
        return

    cmd = [sys.executable, script]
    if mode in ("batch", "stack", ""):
        cmd.append("--batch")
    elif mode == "dry":
        cmd.append("--dry")
    if dry and "--dry" not in cmd:
        cmd.append("--dry")
    serial = (os.environ.get("ANDROID_ADB_HOST") or DEFAULT_ADB_TARGET or "").strip()
    if serial:
        cmd.extend(["--serial", serial])

    try:
        async with _android_device_guard("/g1script"):
            status = await update.message.reply_text(
                "Starting G1 script on the account already logged in on Android...\n"
                "Command: " + " ".join(cmd[2:])
            )

            def _run():
                proc = subprocess.run(
                    cmd,
                    cwd=script_dir,
                    capture_output=True,
                    text=True,
                    timeout=360,
                )
                out = (proc.stdout or "") + "\n" + (proc.stderr or "")
                return proc.returncode, out[-3800:]

            try:
                code, output = await asyncio.to_thread(_run)
            except Exception as exc:
                await status.edit_text("Script failed: " + str(exc))
                return

            msg = "Script finished (exit " + str(code) + "):\n" + (output.strip() or "(no output)")
            if len(msg) > 4000:
                msg = msg[:4000] + "\n...truncated"
            await status.edit_text(msg)
    except _AndroidDeviceBusy as busy:
        await update.message.reply_text(
            f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
        )


async def g1run_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Login with email:password:2fa into the Android emulator then run the G1 Frida script."""
    if await reject_group_command(update):
        return
    raw = " ".join(context.args or []).strip()
    if not raw and update.message and update.message.text:
        raw = update.message.text
    from utils.account_line import parse_account_line
    from utils.android_google_login import (
        DEFAULT_ADB_TARGET,
        ensure_google_one,
        ensure_play_store,
        full_prep,
        login_google as android_login,
        login_play_store,
    )
    import subprocess, sys

    account = parse_account_line(raw)
    if not account:
        await update.message.reply_text(
            "Format: /g1run email:password:2fa_secret\n"
            "Example: /g1run name@gmail.com:password:BASE32SECRET\n\n"
            "Logs into the Docker Android emulator, then runs the G1 SKU script."
        )
        return

    try:
        async with _android_device_guard(f"/g1run ({account['email']})"):
            status = await update.message.reply_text(
                "Logging into Android emulator as " + account["email"] + "...\nThen running G1 script."
            )

            def _login():
                return android_login(
                    account["email"],
                    account["password"],
                    account.get("totp_secret") or "",
                )

            try:
                login_result = await asyncio.to_thread(_login)
                ps_status = await asyncio.to_thread(ensure_play_store)
                await asyncio.to_thread(
                    login_play_store,
                    account["email"],
                    account["password"],
                    account.get("totp_secret") or "",
                )
            except Exception as exc:
                await status.edit_text("Android login failed: " + str(exc))
                return

            app_status = await asyncio.to_thread(ensure_google_one)
            prep = await asyncio.to_thread(full_prep)
            await status.edit_text(
                "Login step: " + login_result + "\n" + ps_status + "\n" + app_status + "\n" + prep + "\nStarting G1 script..."
            )

            script_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "g1-acq-plus", "android-mumu-scripts")
            script = os.path.join(script_dir, "g1stack.py")
            if not os.path.isfile(script):
                await status.edit_text("Script not found: " + script)
                return

            serial = (os.environ.get("ANDROID_ADB_HOST") or DEFAULT_ADB_TARGET or "").strip()
            cmd = [sys.executable, script, "--batch"]
            if serial:
                cmd.extend(["--serial", serial])
            sub_env = dict(os.environ)
            if account.get("password"):
                sub_env["G1_PURCHASE_PASSWORD"] = account["password"]

            def _run():
                proc = subprocess.run(
                    cmd,
                    cwd=script_dir,
                    env=sub_env,
                    capture_output=True,
                    text=True,
                    timeout=360,
                )
                out = (proc.stdout or "") + "\n" + (proc.stderr or "")
                return proc.returncode, out[-3800:]

            try:
                code, output = await asyncio.to_thread(_run)
            except Exception as exc:
                await status.edit_text("Script failed: " + str(exc))
                return

            msg = "Done (script exit " + str(code) + "):\n" + (output.strip() or "(no output)")
            if len(msg) > 4000:
                msg = msg[:4000] + "\n...truncated"
            await status.edit_text(msg)
    except _AndroidDeviceBusy as busy:
        await update.message.reply_text(
            f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
        )


_PROMO_XIAOMI_BRANDS = ("xiaomi", "poco", "redmi", "blackshark", "leitz")
_PROMO_PIXEL_BRANDS = ("pixel",)


def _promo_family(profile: Optional[str]) -> str:
    """Map a spoof profile name to a g1promo family (xiaomi/pixel/auto)."""
    n = (profile or "").lower()
    if any(b in n for b in _PROMO_XIAOMI_BRANDS):
        return "xiaomi"
    if any(b in n for b in _PROMO_PIXEL_BRANDS):
        return "pixel"
    return "auto"


def _parse_promo_result(output: str) -> Optional[dict]:
    """Extract the last G1PROMO_RESULT={...} JSON payload from script output."""
    import json

    for line in reversed((output or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith("G1PROMO_RESULT="):
            try:
                data = json.loads(stripped[len("G1PROMO_RESULT="):])
                return data if isinstance(data, dict) else None
            except ValueError:
                return None
    return None


def _format_promo_output(code: int, output: str, profile: Optional[str] = None) -> str:
    """Format g1promo.py output into a readable summary + trimmed log tail."""
    res = _parse_promo_result(output)
    log_lines = [
        ln for ln in (output or "").splitlines()
        if not ln.strip().startswith("G1PROMO_RESULT=")
    ]
    raw_log = "\n".join(log_lines).strip()
    tail = raw_log[-1800:] if len(raw_log) > 1800 else raw_log

    if res:
        st = str(res.get("status") or "error")
        family = str(res.get("family") or "?")
        sku = res.get("sku")
        offer_id = res.get("offer_id")
        period = res.get("period")
        zero_offers = res.get("zero_offers", 0)
        exp_before = res.get("expiry_before") or "none"
        exp_after = res.get("expiry_after") or "none"

        headers = {
            "subscribed": "✅ Google One promo activated!",
            "dry_scan": "🔍 Promo dry scan complete (no purchase)",
            "no_zero_offers": "⚠️ No $0 promo offers matched — nothing purchased",
            "needs_payment_method": "💳 Trial is eligible ($0), but Google Play requires adding a payment method (card/PayPal) to this account (or pass --card num:MMYY:cvc[:zip])",
            "item_unavailable": "⛔ Google Play rejected the purchase ('The item you requested is not available for purchase') — likely account/device eligibility, Play Integrity, or 24h risk cooldown",
            "ineligible": "⚠️ Account is not eligible for this free trial",
            "needs_password": "🔐 Google Play asked for purchase password/PIN — re-run with --pin <pin>",
            "unverified": "⚠️ Subscribe was clicked, but no active subscription appeared in Play library.db yet — check screen/log below",
            "not_confirmed": "⚠️ Checkout was not confirmed at $0 — aborted safely",
            "launch_failed": "❌ Failed to launch Google Play checkout",
            "unknown_family": "❌ Could not detect device family (pass a Xiaomi or Pixel profile)",
        }
        lines = [headers.get(st, f"❌ Promo run ended with status={st} (exit {code})")]
        if profile:
            lines.append(f"Device: {profile} (family: {family})")
        else:
            lines.append(f"Family: {family}")
        lines.append(f"$0 offers found: {zero_offers}")
        if sku:
            offer_desc = f"{sku} / {offer_id}" if offer_id else str(sku)
            if period:
                offer_desc += f" ({period})"
            label = "Best match" if st == "dry_scan" else "Offer"
            lines.append(f"{label}: {offer_desc}")
        if st == "subscribed":
            lines.append(f"Expiry: {exp_before} -> {exp_after}")
        elif res.get("expiry_before"):
            lines.append(f"Current expiry: {exp_before}")

        msg = "\n".join(lines)
        if tail:
            msg += "\n\nLog tail:\n" + tail
    else:
        msg = f"Promo script finished (exit {code}):\n" + (tail or "(no output)")

    if len(msg) > 4000:
        msg = msg[:3985] + "\n...truncated"
    return msg


async def g1promo_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Spoof device, log into Android & Play Store, and run g1promo.py ($0 promo gate)."""
    if await reject_group_command(update):
        return

    import subprocess
    import sys
    from utils import android_proxy, android_spoof, g1_account_state
    from utils.account_line import parse_account_line
    from utils.android_google_login import (
        DEFAULT_ADB_TARGET,
        ensure_google_one,
        ensure_play_store,
        full_prep,
        login_google as android_login,
        login_play_store,
    )

    tokens = list(context.args or [])
    if not tokens and update.message and getattr(update.message, "text", None):
        parts = update.message.text.strip().split()
        tokens = parts[1:] if parts and parts[0].startswith("/") else parts

    dry = False
    fast = False
    force = False
    pin_override = ""
    sku_override = ""
    offer_override = ""
    country_override = ""
    card_override = ""
    positional = []
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        low = tok.lower()
        if low in ("--dry", "--scan", "-n", "--dry-run"):
            dry = True
        elif low in ("--fast", "--direct"):
            fast = True
        elif low in ("--force", "-f"):
            force = True
        elif low in ("--pin", "--password"):
            if idx + 1 < len(tokens):
                pin_override = tokens[idx + 1]
                idx += 1
        elif low.startswith("--pin="):
            pin_override = tok.split("=", 1)[1]
        elif low.startswith("--password="):
            pin_override = tok.split("=", 1)[1]
        elif low == "--sku":
            if idx + 1 < len(tokens):
                sku_override = tokens[idx + 1]
                idx += 1
        elif low.startswith("--sku="):
            sku_override = tok.split("=", 1)[1]
        elif low == "--offer":
            if idx + 1 < len(tokens):
                offer_override = tokens[idx + 1]
                idx += 1
        elif low.startswith("--offer="):
            offer_override = tok.split("=", 1)[1]
        elif low in ("--country", "--proxy"):
            if idx + 1 < len(tokens):
                country_override = tokens[idx + 1]
                idx += 1
        elif low.startswith("--country="):
            country_override = tok.split("=", 1)[1]
        elif low.startswith("--proxy="):
            country_override = tok.split("=", 1)[1]
        elif low == "--card":
            if idx + 1 < len(tokens):
                card_override = tokens[idx + 1]
                idx += 1
        elif low.startswith("--card="):
            card_override = tok.split("=", 1)[1]
        elif not tok.startswith("-"):
            positional.append(tok)
        idx += 1

    account = parse_account_line(positional[0]) if positional else None
    if not account:
        await update.message.reply_text(
            "Format: /g1promo email:password:2fa_secret [device] [--fast] [--country kz] [--dry] [--pin <pin>] [--force]\n"
            "Example: /g1promo user@gmail.com:password:BASE32SECRET Xiaomi17ProMax --fast --country kz\n\n"
            "Spoofs the Android device, optionally routes Android through Decodo residential proxy "
            "(--country <cc>), logs into Google & Play Store, and activates a $0 Google One trial.\n"
            "Flags: --fast (skip 32-SKU scan), --country <cc> (2-letter proxy country, e.g. kz/us/de), "
            "--dry (scan only), --sku <sku> [--offer <id>], --pin <pin>, --force."
        )
        return

    if not dry and not force:
        used_rec = g1_account_state.is_promo_used(account["email"])
        if used_rec:
            await update.message.reply_text(g1_account_state.format_used_warning(used_rec))
            return

    device_arg = positional[1] if len(positional) > 1 else ""
    device_name = (device_arg or os.environ.get("SPOOF_DEVICE") or "").strip()
    profile = None
    if device_name:
        try:
            profile = await asyncio.to_thread(android_spoof.resolve_profile, device_name)
        except Exception as exc:
            await update.message.reply_text("Spoofing unavailable: " + str(exc))
            return
        if not profile:
            await update.message.reply_text(
                "Unknown device: " + device_name + "\nSend /spoof to list profiles."
            )
            return

    family = _promo_family(profile)
    mode_label = "dry scan" if dry else "live"
    prof_label = profile or "(current device)"
    purchase_password = pin_override or account.get("password") or ""
    proxy_country = (country_override or os.environ.get("ANDROID_PROXY_COUNTRY") or "").strip().lower()
    if proxy_country in ("off", "none", "direct"):
        proxy_country = ""

    try:
        async with _android_device_guard(f"/g1promo ({account['email']})"):
            proxy_enabled = False
            try:
                status = await update.message.reply_text(
                    f"Starting /g1promo ({mode_label}) for {account['email']}\n"
                    f"Device: {prof_label} (family: {family})"
                    + (f"\nProxy: Decodo ({proxy_country.upper()})" if proxy_country else "")
                )

                proxy_note = ""
                if proxy_country:
                    await status.edit_text(f"Setting up Android residential proxy ({proxy_country.upper()})...")
                    try:
                        pr = await asyncio.to_thread(android_proxy.enable_android_proxy, proxy_country)
                        proxy_enabled = True
                        proxy_note = f"Proxy: {pr['country'].upper()} via {pr['relay']}\n"
                    except Exception as exc:
                        await status.edit_text("Android proxy setup failed: " + str(exc))
                        return

                spoof_note = "Spoof: skipped (using current device identity)"
                if profile:
                    await status.edit_text(proxy_note + f"[1/4] Applying spoof profile {profile}...")
                    try:
                        spoof_res = await asyncio.to_thread(android_spoof.apply_profile, profile)
                    except Exception as exc:
                        await status.edit_text("Spoof failed: " + str(exc))
                        return
                    spoof_note = (
                        f"Spoof: {spoof_res.get('title', profile)} "
                        f"({spoof_res.get('applied', 0)}/{spoof_res.get('total', 0)} props)"
                    )
                    if not spoof_res.get("ok"):
                        spoof_note += " [partial]"

                await status.edit_text(
                    proxy_note + spoof_note + f"\n[2/4] Logging into Android & Play Store as {account['email']}..."
                )
                try:
                    login_result = await asyncio.to_thread(
                        android_login,
                        account["email"],
                        account["password"],
                        account.get("totp_secret") or "",
                    )
                    ps_status = await asyncio.to_thread(ensure_play_store)
                    await asyncio.to_thread(
                        login_play_store,
                        account["email"],
                        account["password"],
                        account.get("totp_secret") or "",
                    )
                except Exception as exc:
                    await status.edit_text("Android login failed: " + str(exc))
                    return

                await status.edit_text(
                    proxy_note + spoof_note + "\nLogin: " + str(login_result) + "\n" + str(ps_status) + "\n[3/4] Preparing Google One & Play Store..."
                )
                try:
                    app_status = await asyncio.to_thread(ensure_google_one)
                    prep = await asyncio.to_thread(full_prep)
                except Exception as exc:
                    await status.edit_text("Android prep failed: " + str(exc))
                    return

                script_dir = os.path.join(
                    os.path.dirname(os.path.dirname(__file__)), "g1-acq-plus", "android-mumu-scripts"
                )
                script = os.path.join(script_dir, "g1promo.py")
                if not os.path.isfile(script):
                    await status.edit_text("Script not found: " + script)
                    return

                serial = (os.environ.get("ANDROID_ADB_HOST") or DEFAULT_ADB_TARGET or "").strip()
                cmd = [sys.executable, script, "--family", family, "--wait", "60" if (fast or sku_override) else "120"]
                if serial:
                    cmd.extend(["--serial", serial])
                if dry:
                    cmd.append("--dry")
                if fast:
                    cmd.append("--fast")
                if sku_override:
                    cmd.extend(["--sku", sku_override])
                if offer_override:
                    cmd.extend(["--offer", offer_override])

                sub_env = dict(os.environ)
                if purchase_password:
                    sub_env["G1_PURCHASE_PASSWORD"] = purchase_password
                if proxy_enabled:
                    sub_env["G1_KEEP_PROXY"] = "1"
                if card_override:
                    import json as _json
                    cparts = [p.strip() for p in card_override.replace("/", "").split(":")]
                    if len(cparts) >= 3:
                        sub_env["G1_CARD_JSON"] = _json.dumps({
                            "number": cparts[0],
                            "exp": cparts[1],
                            "cvc": cparts[2],
                            "zip": cparts[3] if len(cparts) > 3 else "",
                        })

                await status.edit_text(
                    f"{proxy_note}{spoof_note}\n{app_status}\n{prep}\n"
                    f"[4/4] Running g1promo.py (family={family}, {mode_label})..."
                )

                def _run():
                    proc = subprocess.run(
                        cmd,
                        cwd=script_dir,
                        env=sub_env,
                        capture_output=True,
                        text=True,
                        timeout=900,
                    )
                    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
                    return proc.returncode, out

                try:
                    code, output = await asyncio.to_thread(_run)
                except Exception as exc:
                    await status.edit_text("Promo script failed: " + str(exc))
                    return

                parsed = _parse_promo_result(output)
                if parsed:
                    try:
                        g1_account_state.record_account_result(
                            account["email"], parsed, profile=profile, mode="promo"
                        )
                    except Exception as exc:
                        logger.warning("Failed to persist g1promo account state: %s", exc)

                await status.edit_text(_format_promo_output(code, output, profile=profile))
            finally:
                if proxy_enabled:
                    await asyncio.to_thread(android_proxy.disable_android_proxy)
    except _AndroidDeviceBusy as busy:
        await update.message.reply_text(
            f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
        )


async def spoof_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Apply a SpoofingCollection device profile to the Android container."""
    if await reject_group_command(update):
        return
    from utils import android_spoof

    args = context.args or []
    name = args[0].strip() if args else ""

    def _collect():
        return android_spoof.status(), android_spoof.list_profiles()

    try:
        st, profiles = await asyncio.to_thread(_collect)
    except Exception as exc:
        await update.message.reply_text("Spoofing unavailable: " + str(exc))
        return

    if not name or name.lower() in ("list", "status"):
        lines = ["Device spoofing (SpoofingCollection)", ""]
        snap = st.get("snapshot")
        if st.get("connected"):
            props = st.get("props") or {}
            lines.append("Connected: " + str(st.get("serial", "?")))
            for key in android_spoof.IDENTITY_PROPS:
                lines.append("  " + key + " = " + (props.get(key) or "(empty)"))
        else:
            lines.append("Android container not connected (ANDROID_ADB_HOST)")
        if snap:
            lines.append("Applied profile: " + str(snap.get("profile", "?")))
        else:
            lines.append("No profile applied (real device identity)")
        lines.append("")
        lines.append("Profiles (/spoof <name>):")
        for pname, title in profiles:
            lines.append("  " + pname + " - " + title)
        await update.message.reply_text("\n".join(lines)[:4000])
        return

    if name.lower() in ("off", "reset", "restore"):
        try:
            async with _android_device_guard("/spoof off"):
                try:
                    result = await asyncio.to_thread(android_spoof.reset_profile)
                except Exception as exc:
                    await update.message.reply_text("Spoof reset failed: " + str(exc))
                    return
                if result.get("note"):
                    await update.message.reply_text(result["note"])
                else:
                    await update.message.reply_text(
                        "Restored original device props ("
                        + str(result.get("restored", 0))
                        + " props, was: "
                        + str(result.get("profile", "?"))
                        + ")"
                    )
        except _AndroidDeviceBusy as busy:
            await update.message.reply_text(
                f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
            )
        return

    profile = android_spoof.resolve_profile(name)
    if not profile:
        await update.message.reply_text(
            "Unknown device: " + name + "\nSend /spoof to list profiles."
        )
        return

    try:
        async with _android_device_guard(f"/spoof {profile}"):
            status_msg = await update.message.reply_text("Applying spoof profile " + profile + "...")

            try:
                result = await asyncio.to_thread(android_spoof.apply_profile, profile)
            except Exception as exc:
                await status_msg.edit_text("Spoof failed: " + str(exc))
                return

            if result["ok"]:
                await status_msg.edit_text(
                    "Spoof applied: "
                    + result["title"]
                    + "\n"
                    + str(result["applied"])
                    + "/"
                    + str(result["total"])
                    + " props on "
                    + result["serial"]
                    + "\nNote: props reset when the container restarts - re-run /spoof after a restart."
                )
            else:
                await status_msg.edit_text(
                    "Spoof partially applied: "
                    + str(result["applied"])
                    + "/"
                    + str(result["total"])
                    + "\nMismatched: "
                    + ", ".join(result["mismatched"][:5])
                    + ("\n" + result["error"] if result.get("error") else "")
                )
    except _AndroidDeviceBusy as busy:
        await update.message.reply_text(
            f"⏳ Android container is currently busy ({busy.owner}). Please try again shortly."
        )


async def full_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Login to Google, grab the SheerID link and run /verify."""
    if await reject_group_command(update):
        return
    raw = " ".join(context.args or []).strip()
    from utils.account_line import parse_account_line
    from utils import proxy_session
    from utils.google_login import (
        OfferNotAvailableError,
        capture_offer_url,
        ensure_google_login,
        profile_dir_for,
    )
    from utils.sheerid_browser import SheerIDBrowser
    from utils.captcha_solver import CaptchaSolver

    account = parse_account_line(raw)
    if not account:
        await update.message.reply_text(
            "Format: /full email:password:2fa_secret"
        )
        return
    proxy_session.remember_account(update.effective_user.id, account)
    sticky = proxy_session.get_session(update.effective_user.id)
    if not sticky:
        sticky, _, _ = await asyncio.to_thread(
            proxy_session.create_clean_session, update.effective_user.id, ""
        )
    status = await update.message.reply_text("Logging in and opening the student offer...")

    def _grab():
        profile_dir = profile_dir_for(account.get("email", ""))
        os.makedirs(profile_dir, exist_ok=True)
        browser = SheerIDBrowser(
            verification_id="",
            url="https://accounts.google.com/",
            headless=False,
            proxy=sticky.get("proxy") or "",
            profile_dir=profile_dir,
        )
        browser.open()
        try:
            solver = CaptchaSolver()
        except Exception:
            solver = None
        ensure_google_login(
            browser.page,
            account["email"],
            account["password"],
            account["totp_secret"],
            solver,
        )
        return capture_offer_url(browser.page)

    try:
        offer = await asyncio.to_thread(_grab)
    except OfferNotAvailableError as exc:
        await status.edit_text(
            "Student offer is not available right now.\n"
            f"{exc}\n\n"
            "A retry is scheduled and will run automatically; you can also "
            "send /full again later."
        )
        return
    except Exception as exc:
        await status.edit_text("Full path failed: " + str(exc))
        return
    if "sheerid.com" not in (offer or ""):
        await status.edit_text("Logged in, but SheerID link was not found.\nLast URL: " + (offer or ""))
        return
    context.args = [offer]
    await status.edit_text("SheerID link captured. Starting verification...")
    await _handle_standard_verification(
        update, context, db, OneVerifier, "/verify", "gemini_one_pro", "Gemini One Pro",
        OneVerifier.parse_verification_id,
    )
