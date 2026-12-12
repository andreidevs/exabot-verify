"""Message Templates"""
import random
from typing import Sequence

from config import CHANNEL_URL, HELP_NOTION_URL, INVITE_REWARD, REGISTER_REWARD, VERIFY_COST, CHECKIN_REWARD


def pick(options: Sequence[str]) -> str:
    """Return one of several wordings, so repeated states do not repeat."""
    return random.choice(tuple(options))


def get_welcome_message(full_name: str, invited_by: bool = False) -> str:
    """Build the /start welcome message."""
    msg = (
        f"🎉 Welcome, {full_name}!\n"
        "━━━━━━━━━━━━━━\n"
        f"✅ Account ready — {REGISTER_REWARD} credit(s) added.\n"
    )
    if invited_by:
        msg += (
            "🎁 You joined via an invite link — "
            f"your referrer received {INVITE_REWARD} credit(s).\n"
        )

    msg += (
        "\n🚀 Quick start\n"
        "• /about — what this bot does\n"
        "• /balance — credits left\n"
        "• /help — every command\n"
        "\n💳 Earn more credits\n"
        "• /qd — daily check-in\n"
        "• /invite — invite friends\n"
        f"\n📣 Channel: {CHANNEL_URL}"
    )
    return msg


def get_about_message() -> str:
    """Build the /about message."""
    return (
        "🤖 SheerID Verification Bot\n"
        "━━━━━━━━━━━━━━\n"
        "Automated SheerID checks for students, teachers and military.\n"
        "\n"
        "🎓 Platforms\n"
        "• Gemini One Pro — /verify\n"
        "• ChatGPT Teacher K12 — /verify2\n"
        "• Spotify Student — /verify3\n"
        "• Bolt.new Teacher — /verify4 (closed)\n"
        "• YouTube Student Premium — /verify5\n"
        "• ChatGPT Military — /verify6\n"
        "• Gemini One Pro with your own email — /verify7\n"
        "\n"
        "💳 Credits\n"
        f"• Sign up: +{REGISTER_REWARD}\n"
        f"• Daily check-in: +{CHECKIN_REWARD}\n"
        f"• Referral: +{INVITE_REWARD} per friend\n"
        "• /use <key> to redeem, /buy to purchase\n"
        f"\n📣 Channel: {CHANNEL_URL}"
        "\n\n📖 /help lists every command."
    )


def get_help_message(is_admin: bool = False) -> str:
    """Build the /help message."""
    msg = (
        "📖 SheerID Verification Bot — Help\n"
        "━━━━━━━━━━━━━━\n"
        "👤 ACCOUNT\n"
        "/start — create your account\n"
        "/about — what this bot does\n"
        "/balance — credits left\n"
        "/history — your recent runs\n"
        f"/qd — daily check-in (+{CHECKIN_REWARD})\n"
        f"/invite — referral link (+{INVITE_REWARD} per friend)\n"
        "/use <key> — redeem a code\n"
        "/buy [package] — credit packages\n"
        "/orders — your payment orders\n"
        "/g1 — Google One free trial / SKU tools (Shadowrocket)\n"
        "/g1run email:password:2fa — login into Android emulator then run G1 script\n"
        "/g1script [batch|dry] — run G1 Frida script on the account already logged in on MuMu\n"
        "/g1login email:password:2fa — login into Docker Android emulator then run G1 script\n"
        "/g1promo email:password:2fa [device] [--dry] [--pin <pin>] [--force] — spoof device & activate $0 brand promo (Xiaomi/Pixel)\n"
        "/spoof [device|off] — spoof the Android device identity (SpoofingCollection)\n"
        "\n🎓 VERIFICATIONS\n"
        f"/verify <url> — Gemini One Pro (-{VERIFY_COST})\n"
        f"/verify2 <url> — ChatGPT Teacher K12 (-{VERIFY_COST})\n"
        f"/verify3 <url> — Spotify Student (-{VERIFY_COST})\n"
        "/verify4 <url> — Bolt.new Teacher (closed)\n"
        f"/verify5 <url> — YouTube Student Premium (-{VERIFY_COST})\n"
        f"/verify6 <url> — ChatGPT Military (-{VERIFY_COST})\n"
        "/verify7 <url> — Gemini One Pro with your own email (-2);\n"
        "   the bot asks for the name, the address and the SheerID code\n"
        "\n🔧 TOOLS\n"
        "/getV4Code <id> — Bolt.new verification code\n"
        "/check <id> — status of any verification\n"
        "/help — this screen\n"
        f"📚 Troubleshooting guide: {HELP_NOTION_URL}\n"
    )

    if is_admin:
        msg += (
            "\n🛠 ADMIN\n"
            "/addbalance <user_id> <amount> — add credits\n"
            "/block <user_id> — block a user\n"
            "/white <user_id> — unblock a user\n"
            "/blacklist — blocked users\n"
            "/genkey <key> <credits> [max_uses] [expire_days] — new key\n"
            "/listkeys — all keys\n"
            "/broadcast <text> — message every user\n"
            "/programs — program IDs and CAPTCHA state\n"
            "/health — database, CAPTCHA, concurrency\n"
            "/setprogram <platform> <program_id> — set an ID\n"
            "/resetprogram <platform> — drop an override\n"
            "/cleanhistory [days|all] — old records\n"
            "/confirmorder <order_id> [reference] — confirm a payment\n"
            "/cancelorder <order_id> — cancel a pending order\n"
            "/refundorder <order_id> [stars] — refund a paid order "
            "(Stars are refunded by Telegram)\n"
            "/paystats — payment totals\n"
            "/setpackages <json> — edit the packages\n"
            "/resetpackages — default packages\n"
        )

    return msg


def get_insufficient_balance_message(current_balance: int) -> str:
    """Build the insufficient credits message."""
    return (
        "💳 Insufficient credits\n"
        "━━━━━━━━━━━━━━\n"
        f"Need: {VERIFY_COST}   Balance: {current_balance}\n"
        "\n➕ Get more\n"
        "• /qd — daily check-in\n"
        "• /invite — invite friends\n"
        "• /use <key> — redeem a code\n"
        "• /buy — credit packages\n"
        "\nNo credit was taken."
    )


def get_verify_usage_message(command: str, service_name: str) -> str:
    """Build usage instructions for a verification command."""
    return (
        f"📘 {command} — {service_name}\n"
        "━━━━━━━━━━━━━━\n"
        f"Usage: {command} <SheerID URL> [captcha_token]\n"
        "\n📋 Example\n"
        f"{command} https://services.sheerid.com/verify/xxx/?verificationId=xxx\n"
        "\n🔗 Get the URL\n"
        f"1. Open the {service_name} verification page\n"
        "2. Start the verification flow\n"
        "3. Copy the full URL from the address bar\n"
        f"4. Send it with {command}\n"
        "\n⚠️ A CAPTCHA rejection stops the attempt. Continue on the official\n"
        "page; never copy or reuse a token from a submitted request.\n"
        "\n🧪 Authorized test input\n"
        f"{command} <verification_url> <captcha_token>"
    )
