"""Google One verification with a mailbox the user can open.

SheerID's email step sends a code to the address written on the student card.
The bot cannot read a real school mailbox, so this command asks the user for
the address first and for the code later, then finishes the step with it.
"""
import asyncio
import logging
import os
import queue
import re
import time
from typing import Dict, Optional

from telegram import Update
from telegram.ext import ContextTypes

from database_mysql import Database
from handlers.verify_commands import (
    RULE,
    _history_status,
    _keep_typing,
    _safe_edit_text,
    _short_reason,
    _status_editor,
    _step_failure_message,
    _submission_message,
)
from one.name_generator import NameGenerator
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from utils import temp_email
from utils.checks import reject_group_command
from utils.verification_progress import run_with_progress

logger = logging.getLogger(__name__)



async def _delete_message(message) -> None:
    """Remove a question the bot no longer needs, so the chat stays clean."""
    if message is None:
        return
    try:
        await message.delete()
    except Exception:
        pass


def _env_int(name: str, default: int) -> int:
    """Read a positive integer from the environment, with a fallback."""
    try:
        value = int(os.getenv(name) or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# This command costs more than a normal run because a person answers two
# questions during it, and the bot waits for that person.
COST = 2
# The wait and the number of open questions can be tuned for a busy server.
CODE_WAIT_SECONDS = min(max(_env_int("VERIFY7_CODE_WAIT", 900), 60), 3600)
MAX_WAITING = _env_int("VERIFY7_MAX_WAITING", 300)
SERVICE_NAME = "Gemini One Pro (your own email)"
VERIFICATION_TYPE = "gemini_one_pro"

EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
DOMAIN_ONLY = re.compile(r"^@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PLAIN_CODE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

# One open question per user: "details" waits for the name and address,
# "code" waits for the code from the mailbox.
_sessions: Dict[int, dict] = {}

ASK_DETAILS = (
    "✅ Link accepted — nothing charged yet.\n"
    f"{RULE}\n"
    "🪪 Student card name: {first_name} {last_name}\n"
    f"💳 Cost: {COST} credit(s), taken when you send the address.\n"
    f"{RULE}\n"
    "📮 Send one of these:\n"
    "• an address you can open now\n"
    "   alina.trak@campus.agp.edu.pl\n"
    "• only the part after @ — the bot builds the rest\n"
    "   @soma.edu.pl → {local}@soma.edu.pl\n"
    "• your own name and address\n"
    "   Your Name | your.address@school.edu.pl\n"
    "• the word auto — the bot opens its own temporary inbox\n"
    "   and reads SheerID's code itself\n"
    f"{RULE}\n"
    "⚠️ The inbox must be one YOU can open now.\n"
    "SheerID sends the code there. A name you invented on a school domain "
    "belongs to a stranger, and you never see the code.\n"
    "Never use an address that belongs to someone else."
)

ASK_DETAILS_AGAIN = (
    "I could not read that. Send the name and the email address in this format:\n"
    "Alina Trak | alina.trak@campus.agp.edu.pl\n\n"
    "Or send only the address, and the bot picks a name:\n"
    "alina.trak@campus.agp.edu.pl"
)

ASK_CODE = (
    "📧 SheerID sent its code to {email}\n"
    f"{RULE}\n"
    "1️⃣ Open that inbox.\n"
    "2️⃣ Copy the link from the SheerID email — do not click it.\n"
    "3️⃣ Paste it here.\n"
    f"{RULE}\n"
    "• Only a code in the mail? Send the code alone.\n"
    "• The link is broken? Paste the whole email text.\n"
    "• Nothing arrived? Press 'Resend email' on the SheerID page,\n"
    "   then check the Spam folder.\n"
    "⏳ The bot waits up to {minutes} minutes."
)

ASK_CODE_AGAIN = (
    "⚠️ SheerID did not accept that code. The verification is still open.\n\n"
    "Open the SheerID email again and copy the code exactly.\n"
    "Do not click the link: copy it and paste it here.\n"
    "If you already clicked it, press 'Resend email' and send the new code.\n"
    "Check that no digit is missing.\n\n"
    "The bot waits {minutes} more minutes."
)

# A link that was already waiting at the email step keeps the address from its
# earlier try when SheerID refuses the new one. Then only that inbox can finish
# the link, so the user is told where it went.
ASK_CODE_OLD_LINK = (
    "⚠️ This link was already waiting for an email before this run, and SheerID "
    "did not move it to the new address.\n"
    "Its email went to: {address}\n"
    "The address from this run ({email}) gets no mail from this link.\n\n"
    "If you can open that inbox: open the SheerID link in a browser, "
    "press 'Resend email', then send me the link from that email.\n"
    "If you cannot: open the offer page again for a new link.\n\n"
    "The bot waits up to {minutes} minutes."
)
# A lost SheerID message would mean a long wait for nothing, so the bot asks
# SheerID for one new email while the user is still looking at the question.
RESEND_AFTER_SECONDS = 60.0
RESEND_NOTE = (
    "📨 The email is late, so the bot asked SheerID to send a new one to the "
    "same address.\n"
    "Open the newest email and send its link or code."
)
RESEND_LIMIT = (
    "❌ SheerID will not send another email for this link: it has already sent "
    "the maximum number of codes.\n"
    "Open the offer page again, get a new link, and run the command with it."
)

# Shown when the link already waited at the email step before the user sends
# an address: the bot then asks SheerID to move that loop to the new address.
EMAIL_STEP_NOTE = (
    "\n\n⚠️ This link already waited for an email before.\n"
    "Send the address you can open now: the bot asks SheerID to send its email "
    "there again. If SheerID refuses, that link keeps the older address and a "
    "new link from the offer page is the only way."
)


def _local_part(first_name: str, last_name: str) -> str:
    """Build the part before @ from the name: 'alina.trak'."""
    text = f"{first_name}.{last_name}".lower()
    local = re.sub(r"[^a-z0-9]+", ".", text).strip(".")
    return local or "student"


def build_address(email_part: str, first_name: str, last_name: str) -> Optional[str]:
    """Complete a bare '@domain' with the name, or keep a full address."""
    part = (email_part or "").strip()
    if DOMAIN_ONLY.match(part):
        if not first_name:
            return None
        return f"{_local_part(first_name, last_name)}{part.lower()}"
    return part.lower() if EMAIL.match(part) else None


def parse_details(
    text: str, default_first: str = "", default_last: str = ""
) -> Optional[Dict[str, str]]:
    """Read 'First Last | email', 'email | First Last', or an email alone.

    The name is optional: the bot already offered one in its first message, so
    an address alone keeps that name.
    """
    parts = [part.strip() for part in re.split(r"[|,;]", text or "") if part.strip()]
    if not parts or len(parts) > 2:
        return None
    email_part = ""
    name_part = ""
    for part in parts:
        if "@" in part:
            if email_part:
                return None
            email_part = part
        else:
            if name_part:
                return None
            name_part = part
    if not email_part:
        return None
    words = [word for word in re.split(r"\s+", name_part) if word]
    first_name = words[0] if words else ""
    last_name = " ".join(words[1:])
    if not first_name:
        first_name, last_name = default_first.strip(), default_last.strip()
    if not first_name:
        # A full address was given without a name: pick one, as the other
        # commands do. A bare '@domain' still needs the name from the user.
        if EMAIL.match(email_part.strip()):
            name = NameGenerator.generate()
            first_name = name["first_name"]
            last_name = name["last_name"]
    elif not last_name:
        last_name = NameGenerator.generate()["last_name"]
    address = build_address(email_part, first_name, last_name)
    if not address:
        return None
    return {"first_name": first_name, "last_name": last_name, "email": address}


AUTO_WORDS = {"auto", "تلقائي", "temp", "بريد مؤقت"}


def is_auto_request(text: str) -> bool:
    """Return True when the user wants the bot's own temporary inbox."""
    return (text or "").strip().lower() in AUTO_WORDS


def _code_from_text(text: str) -> Optional[str]:
    """Return the email token, the link's token, or a plain code."""
    token = temp_email.extract_email_token(text)
    if token:
        return token
    candidate = (text or "").strip()
    return candidate if PLAIN_CODE.match(candidate) else None


async def start_manual_email_verification(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    *,
    verifier_class=OneVerifier,
    command_name: str = "/verify7",
    verification_type: str = VERIFICATION_TYPE,
    service_name: str = SERVICE_NAME,
    parse_func=None,
    cost: int = COST,
    url: Optional[str] = None,
    captcha_token: Optional[str] = None,
) -> None:
    """Запустить интерактивный сценарий: спросить email, затем спросить код/ссылку из письма."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    open_question = _sessions.get(user_id) or {}
    if open_question.get("awaiting") == "code":
        await update.message.reply_text(
            "One of your verifications is waiting for the SheerID code.\n"
            "Send that code, or send /cancel to stop it before you start another."
        )
        return

    if url is None:
        if not context.args:
            await update.message.reply_text(
                f"📘 {command_name} — {service_name}\n"
                f"{RULE}\n"
                f"{command_name} <SheerID URL>\n"
                "\n🧩 How it works\n"
                "• The bot picks the name on the student card.\n"
                "• You send an email inbox you can open.\n"
                "• SheerID sends its code there; the bot asks you for it.\n"
                "• Send the word auto to use the bot's own temporary inbox.\n"
                f"\n💳 Cost: {cost} credit(s)."
            )
            return
        url = context.args[0]
        if captcha_token is None and len(context.args) > 1:
            captcha_token = context.args[1]

    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    waiting = sum(
        1 for item in _sessions.values() if item.get("awaiting") == "code"
    )
    if waiting >= MAX_WAITING:
        await update.message.reply_text(
            "The bot is at its limit for verifications that wait for an email code.\n"
            "Try again in a few minutes.\nNo credit was taken."
        )
        return

    if user["balance"] < cost:
        await update.message.reply_text(
            f"This command costs {cost} credit(s). Your balance is "
            f"{user['balance']}.\nNo credit was taken."
        )
        return

    parser = parse_func or verifier_class.parse_verification_id
    verification_id = parser(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    verifier = verifier_class(verification_id)
    checked_step = ""

    name = NameGenerator.generate()
    _sessions[user_id] = {
        "url": url,
        "verification_id": verification_id,
        "chat_id": update.effective_chat.id,
        "awaiting": "details",
        "code_queue": None,
        "name": {"first_name": name["first_name"], "last_name": name["last_name"]},
        "verifier": verifier,
        "verifier_class": verifier_class,
        "service_name": service_name,
        "verification_type": verification_type,
        "cost": cost,
        "captcha_token": captcha_token,
        "checked_step": checked_step,
    }
    local = _local_part(name["first_name"], name["last_name"])
    reply = ASK_DETAILS.format(
        first_name=name["first_name"], last_name=name["last_name"], local=local
    )
    if cost != COST:
        reply = reply.replace(f"Cost: {COST} credit(s)", f"Cost: {cost} credit(s)")
    question = await update.message.reply_text(
        f"🔗 ID: {verification_id}\n\n" + reply
    )
    _sessions[user_id]["details_message"] = question


async def verify7_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /verify7 - Gemini One Pro with an inbox the user can open."""
    await start_manual_email_verification(
        update,
        context,
        db,
        verifier_class=OneVerifier,
        command_name="/verify7",
        verification_type=VERIFICATION_TYPE,
        service_name=SERVICE_NAME,
        parse_func=OneVerifier.parse_verification_id,
        cost=COST,
    )


async def manual_email_reply(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Read the details, the SheerID code, or a cancel message."""
    user_id = update.effective_user.id
    session = _sessions.get(user_id)
    if not session:
        return

    text = (update.message.text or "").strip()
    if not text:
        return

    if text.lower() in ("/cancel", "cancel", "إلغاء"):
        verifier = session.get("verifier")
        if verifier is not None:
            try:
                verifier.close()
            except Exception:
                pass
        _sessions.pop(user_id, None)
        box = session.get("code_queue")
        if box is not None:
            box.put("")
        await update.message.reply_text(
            "Stopped.\nThe verification link stays open at SheerID; "
            "run the command again with the same link when you are ready."
        )
        return

    if session["awaiting"] == "code":
        await _delete_message(session.pop("code_question_message", None))
        token = _code_from_text(text)
        if not token:
            await update.message.reply_text(
                "I could not find a SheerID code in that message.\n"
                "Send the link from the SheerID email, or the code alone."
            )
            return
        # The bot accepts a full link or a bare code and extracts the token itself.
        if "http" in text or "emailToken" in text or "verificationId" in text:
            receipt = "📥 Got it: link"
        else:
            receipt = "📥 Got it: code"
        status_message = session.get("status_message")
        if status_message is not None:
            await _safe_edit_text(status_message, receipt)
        else:
            await update.message.reply_text(receipt)
        await asyncio.sleep(0)
        extracted = "🔐 Code read — sending it to SheerID…"
        if status_message is not None:
            await _safe_edit_text(status_message, extracted)
        else:
            await update.message.reply_text(extracted)
        box = session.get("code_queue")
        if box is not None:
            box.put(token)
        _sessions.pop(user_id, None)
        note = "✅ Code received. SheerID is finishing the verification..."
        if status_message is not None:
            await _safe_edit_text(status_message, note)
        else:
            await update.message.reply_text(note)
        return

    name = session.get("name") or {}
    if is_auto_request(text):
        # No inbox to open: the bot reads SheerID's message from its own
        # temporary mailbox, so the user answers nothing more.
        first_name = name.get("first_name", "")
        last_name = name.get("last_name", "")
        if not first_name:
            picked = NameGenerator.generate()
            first_name, last_name = picked["first_name"], picked["last_name"]
        _sessions.pop(user_id, None)
        await _delete_message(session.pop("details_message", None))
        asyncio.create_task(
            _run(
                update,
                context,
                db,
                session,
                {
                    "first_name": first_name,
                    "last_name": last_name,
                    "email": "",
                    "auto": True,
                },
            )
        )
        return

    details = parse_details(
        text, name.get("first_name", ""), name.get("last_name", "")
    )
    if not details:
        await update.message.reply_text(ASK_DETAILS_AGAIN)
        return

    _sessions.pop(user_id, None)
    # The details question is spent: remove it before the run starts.
    await _delete_message(session.pop("details_message", None))
    asyncio.create_task(_run(update, context, db, session, details))


async def _run(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    session: dict,
    details: Dict[str, str],
) -> None:
    """Start the run, ask for the code when SheerID asks for it, then report."""
    user_id = update.effective_user.id
    chat_id = session["chat_id"]
    verification_id = session["verification_id"]
    loop = asyncio.get_running_loop()

    # The address is part of the title, so a status screen always shows which
    # inbox this run uses.
    auto = bool(details.get("auto"))
    base_service_name = session.get("service_name") or SERVICE_NAME
    verification_type = session.get("verification_type") or VERIFICATION_TYPE
    cost = int(session.get("cost", COST))
    verifier_class = session.get("verifier_class") or OneVerifier
    captcha_token = session.get("captcha_token")
    shown_email = "the bot's temporary inbox" if auto else details["email"]
    service_name = f"{base_service_name} — {shown_email}"
    status = await context.bot.send_message(
        chat_id,
        f"◐ {service_name}\n"
        f"{RULE}\n"
        f"🔗 ID: {verification_id}\n"
        f"📮 Email: {shown_email}\n"
        f"💳 Cost: {cost} credit(s)\n"
        f"⚙️ Starting…",
    )

    # The code reply edits this message, so the user sees one screen per run.
    session["status_message"] = status

    asked: list = []
    # The verifier is built inside the worker thread, so its state is read
    # through this holder when the code question is written.
    running: Dict[str, object] = {}

    def ask_for_code() -> Optional[str]:
        """Send the request, then block this worker until the user answers.

        The session leaves the table when the details arrive, so it is put back
        here. Without it the code reply finds no open question and is dropped.
        """
        box: "queue.Queue[str]" = queue.Queue(maxsize=1)
        session["code_queue"] = box
        session["awaiting"] = "code"
        _sessions[user_id] = session
        asked.append(1)
        verifier = running.get("verifier")
        if getattr(verifier, "email_loop_preexisting", False):
            text = ASK_CODE_OLD_LINK.format(
                address=getattr(verifier, "email_loop_address", "")
                or "an inbox from the earlier try, which this run cannot name",
                email=details["email"],
                minutes=CODE_WAIT_SECONDS // 60,
            )
        else:
            text = (
                ASK_CODE.format(email=details["email"], minutes=CODE_WAIT_SECONDS // 60)
                if len(asked) == 1
                else ASK_CODE_AGAIN.format(minutes=CODE_WAIT_SECONDS // 60)
            )
        pending = asyncio.run_coroutine_threadsafe(
            context.bot.send_message(chat_id, text),
            loop,
        )
        try:
            session["code_question_message"] = pending.result(timeout=30)
        except Exception as exc:
            # The user never saw the question, so waiting for the code would
            # only delay the refund.
            logger.error("Could not ask for the SheerID code: %s", exc)
            _sessions.pop(user_id, None)
            return None
        def notify(text: str) -> None:
            """Show one line on the run's status message, never raise."""
            try:
                asyncio.run_coroutine_threadsafe(
                    _safe_edit_text(session.get("status_message"), text),
                    loop,
                ).result(timeout=10)
            except Exception:
                pass

        started = time.monotonic()
        resent = False
        try:
            while True:
                remaining = CODE_WAIT_SECONDS - (time.monotonic() - started)
                if remaining <= 0:
                    break
                try:
                    code = box.get(timeout=min(30.0, remaining))
                except queue.Empty:
                    code = None
                if code:
                    return code
                if resent or time.monotonic() - started < RESEND_AFTER_SECONDS:
                    continue
                resent = True
                resend = getattr(verifier, "resend_email_loop_token", None)
                status = 0
                if resend is not None:
                    try:
                        status = int(resend() or 0)
                    except Exception as exc:
                        logger.warning("SheerID email resend failed: %s", exc)
                if status == 429:
                    # The link cannot send another code, so waiting only
                    # delays the refund.
                    logger.warning(
                        "SheerID has sent the maximum number of email-loop "
                        "codes for this link"
                    )
                    notify(RESEND_LIMIT)
                    return None
                if 200 <= status < 300:
                    logger.info("SheerID sent a new email-loop code")
                    notify(RESEND_NOTE)
            logger.warning("No SheerID email code from the user in time")
            notify("⏰ Time is up. Send a new link when you are ready.")
            return None
        finally:
            session["code_queue"] = None
            if _sessions.get(user_id) is session:
                _sessions.pop(user_id, None)

    charged = {"value": False}

    def work() -> dict:
        verifier = session.get("verifier")
        owns_verifier = verifier is None
        if owns_verifier:
            verifier = verifier_class(verification_id)
        # Подхватываем закреплённую sticky-сессию прокси из /createsession и в ручном режиме.
        try:
            from utils import proxy_session

            proxy_session.apply_to_verifier(verifier, user_id)
        except Exception as exc:
            logger.warning("Sticky session lookup failed: %s", exc)
        running["verifier"] = verifier
        try:
            # Browser first, then every SheerID request, on one identity.
            opener = getattr(verifier, "open_browser", None)
            if opener is not None:
                try:
                    opener()
                except Exception as exc:
                    raise RuntimeError(f"browser unavailable: {exc}") from exc
            # Credit is taken only after the browser is open, so a browser
            # failure never charges the user.
            if not db.deduct_balance(user_id, cost):
                raise RuntimeError("could not deduct credits")
            charged["value"] = True
            problem = verifier.check_problem(allow_email_loop=True)
            if problem:
                raise RuntimeError(problem)
            checked_step = verifier.check_step()
            if checked_step:
                verifier._expected_step = checked_step
            email = details["email"]
            if auto:
                inbox = temp_email.create_inbox(
                    details["first_name"], details["last_name"]
                )
                if inbox is None:
                    raise RuntimeError(
                        "the bot's temporary inbox could not be opened; "
                        "send an address you can open instead"
                    )
                verifier.inbox = inbox
                email = inbox.address
            else:
                verifier.email_token_provider = ask_for_code
            verify_kwargs = {
                "first_name": details["first_name"] or None,
                "last_name": details["last_name"] or None,
                "email": email,
            }
            if captcha_token:
                verify_kwargs["captcha_token"] = captcha_token
            return verifier.verify(**verify_kwargs)
        finally:
            try:
                verifier.close()
            except Exception:
                pass
            session["verifier"] = None

    try:
        result = await run_with_progress(
            work,
            _status_editor(status, service_name, verification_id),
            keep_typing=lambda: _keep_typing(status),
        )

        db.add_verification(
            user_id,
            verification_type,
            session["url"],
            _history_status(result),
            str(result),
            result.get("verification_id") or verification_id,
        )

        if result["success"]:
            await _safe_edit_text(status, _submission_message(result, base_service_name))
        else:
            if charged["value"]:
                db.add_balance(user_id, cost)
                charged["value"] = False
            if result.get("step_error"):
                await _safe_edit_text(status, _step_failure_message(result))
            else:
                await _safe_edit_text(
                    status,
                    f"❌ {base_service_name}: verification failed\n"
                    f"{RULE}\n"
                    f"🔗 ID: {verification_id}\n"
                    f"🔍 Reason: {_short_reason(result.get('message', 'Unknown error'))}\n"
                    f"💳 Refunded {cost} credit(s) — solver fees are not refunded.",
                )
    except Exception as exc:
        logger.error("%s verification error: %s", base_service_name, exc)
        if charged["value"]:
            db.add_balance(user_id, cost)
            charged["value"] = False
        await _safe_edit_text(
            status,
            f"❌ {base_service_name}: stopped before it finished\n"
            f"{RULE}\n"
            f"🔗 ID: {verification_id}\n"
            f"🔍 Reason: {_short_reason(exc)}\n"
            f"💳 Refunded {cost} credit(s) — solver fees are not refunded.",
        )
