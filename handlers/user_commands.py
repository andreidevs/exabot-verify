"""User Command Handlers"""
import logging
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import ADMIN_USER_ID, CHECKIN_REWARD, INVITE_REWARD
from database_mysql import Database
from utils.checks import reject_group_command
from utils.messages import (
    get_about_message,
    get_help_message,
    get_welcome_message,
)

logger = logging.getLogger(__name__)


def _donate_keyboard() -> InlineKeyboardMarkup:
    """Inline button that opens a chat with the admin for donations."""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Donate", url="https://t.me/hleliofficiel")]]
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /start command."""
    if await reject_group_command(update):
        return

    user = update.effective_user
    user_id = user.id
    username = user.username or ""
    full_name = user.full_name or ""

    if db.user_exists(user_id):
        # Update profile info if changed
        if not db.update_user_profile(user_id, username, full_name):
            logger.warning("Failed to update profile for user %s", user_id)

        await update.message.reply_text(
            f"Welcome back, {full_name}!\n"
            "Your account is already registered.\n"
            "Send /help to see available commands.",
            reply_markup=_donate_keyboard(),
        )
        return

    invited_by: Optional[int] = None
    if context.args:
        try:
            invited_by = int(context.args[0])
        except Exception:
            invited_by = None
        if invited_by == user_id:
            # Ignore self-referral attempts
            invited_by = None
        elif invited_by is not None and not db.user_exists(invited_by):
            invited_by = None

    if db.create_user(user_id, username, full_name, invited_by):
        welcome_msg = get_welcome_message(full_name, bool(invited_by))
        await update.message.reply_text(welcome_msg, reply_markup=_donate_keyboard())
    else:
        await update.message.reply_text("Registration failed. Please try again later.")


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /about command."""
    if await reject_group_command(update):
        return

    await update.message.reply_text(get_about_message())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /help command."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id
    is_admin = user_id == ADMIN_USER_ID
    await update.message.reply_text(
        get_help_message(is_admin), reply_markup=_donate_keyboard()
    )


async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /balance command."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return

    await update.message.reply_text(
        f"💰 Credit Balance\n\nCurrent balance: {user['balance']} credit(s)"
    )


async def checkin_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /qd daily check-in command."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not db.can_checkin(user_id):
        await update.message.reply_text("❌ You have already checked in today. Please come back tomorrow.")
        return

    if db.checkin(user_id):
        user = db.get_user(user_id)
        await update.message.reply_text(
            f"✅ Check-in successful!\n"
            f"Credits earned: +{CHECKIN_REWARD}\n"
            f"Current balance: {user['balance']} credit(s)"
        )
    else:
        await update.message.reply_text("❌ You have already checked in today. Please come back tomorrow.")


async def invite_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /invite command."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    bot_username = context.bot.username
    invite_link = f"https://t.me/{bot_username}?start={user_id}"

    await update.message.reply_text(
        f"🎁 Your personal invite link:\n{invite_link}\n\n"
        f"You will receive {INVITE_REWARD} credit(s) for each successful registration."
    )


async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /history command - show the user's recent verifications."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    records = db.get_user_verifications(user_id) or []
    if not records:
        await update.message.reply_text(
            "📭 No verifications yet.\n"
            "Use /verify, /verify2, /verify3, /verify4, /verify5 or /verify6 to start one."
        )
        return

    status_icons = {
        "success": "✅",
        "pending": "⏳",
        "failed": "❌",
    }

    lines = ["🧾 Your recent verifications", ""]
    for record in records[:10]:
        icon = status_icons.get(record.get("status"), "•")
        created = record.get("created_at") or ""
        vtype = record.get("verification_type") or "unknown"
        vid = record.get("verification_id") or ""
        lines.append(
            f"{icon} {created} - {vtype} [{record.get('status', 'unknown')}]\n"
            f"   id: {vid}"
        )

    lines.append("")
    lines.append("Use /check <verification_id> to query the live status.")
    await update.message.reply_text("\n".join(lines))


async def use_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /use command - redeem a key."""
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
            "Usage: /use <key>\n\nExample: /use starter20"
        )
        return

    key_code = context.args[0].strip()
    result = db.use_card_key(key_code, user_id)

    if result is None:
        await update.message.reply_text("Key does not exist. Please check and try again.")
    elif result == -1:
        await update.message.reply_text("This key has reached its maximum number of uses.")
    elif result == -2:
        await update.message.reply_text("This key has expired.")
    elif result == -3:
        await update.message.reply_text("You have already redeemed this key.")
    else:
        user = db.get_user(user_id)
        await update.message.reply_text(
            f"✅ Key redeemed successfully!\n"
            f"Credits added: {result}\n"
            f"Current balance: {user['balance']}"
        )


async def g1_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /g1 command - Google One free trial / SKU tools."""
    if await reject_group_command(update):
        return

    text = (
        "🔥 Google One / Gemini SKU tools (G1 ACQ Plus)\n\n"
        "iOS (Shadowrocket):\n"
        "1. Add this module:\n"
        "https://raw.githubusercontent.com/andreidevs/exabot-verify/main/g1-acq-plus/g1-acq-v8.sgmodule\n\n"
        "2. Enable HTTPS decryption, install & trust the certificate.\n"
        "3. Open https://one.google.com/g1-sku-report to switch SKUs.\n"
        "4. Use Turkey Apple ID for the ~3x discount Ultra plans (check status).\n\n"
        "Android (MuMu + Frida):\n"
        "/g1run email:password:2fa — login then auto-run the stack script\n"
        "/g1promo email:password:2fa [device] [--dry] [--pin <pin>] [--force] — spoof device & activate $0 brand promo (Xiaomi 3m / Pixel 6m)\n"
        "/spoof [device|off] — spoof Android device identity (SpoofingCollection)\n"
        "Scripts are in g1-acq-plus/android-mumu-scripts/\n"
        "- Need MuMu 12 (Root) + Frida 16.x + adb\n"
        "- Run 启动菜单.bat or python g1menu.py\n"
        "- Or python g1stack.py --batch for Pro free trials\n\n"
        "⚠️ Ultra methods currently blocked (Dec 2026). Check original repo.\n"
        "Full docs: https://github.com/Dgkncn/g1-acq-plus"
    )
    await update.message.reply_text(text)
