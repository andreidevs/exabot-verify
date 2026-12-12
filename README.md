# SheerID Auto Verification Telegram Bot

![Stars](https://img.shields.io/github/stars/ExaBot/ExaBot-verify?style=social)
![Forks](https://img.shields.io/github/forks/ExaBot/ExaBot-verify?style=social)
![Issues](https://img.shields.io/github/issues/ExaBot/ExaBot-verify)
![License](https://img.shields.io/github/license/ExaBot/ExaBot-verify)
![Version](https://img.shields.io/badge/version-2.0.0-blue)
![Python](https://img.shields.io/badge/python-3.11+-blue)

> 🤖 Telegram bot for automated SheerID student/teacher verification
>
> Improved based on [@ExaVBot](https://t.me/ExaVBot) GGBond's legacy code

---

## 📋 Project Overview

A Python-based Telegram bot that automates SheerID student/teacher identity verification across multiple platforms. The bot automatically generates identity information, creates verification documents, and submits them to the SheerID platform, greatly simplifying the verification process.

### 🎯 Supported Verification Services

| Command | Service | Type | Status |
|---------|---------|------|--------|
| `/verify` | Gemini One Pro | Teacher Verification | ✅ Complete |
| `/verify2` | ChatGPT Teacher K12 | Teacher Verification | ✅ Complete |
| `/verify3` | Spotify Student | Student Verification | ✅ Complete |
| `/verify4` | Bolt.new Teacher | Teacher Verification | ⛔ Closed (offer ended) |
| `/verify5` | YouTube Premium Student | Student Verification | ✅ Complete |
| `/verify6` | ChatGPT Military | Military Verification | ✅ Complete |
| `/verify7` | Gemini One Pro | Student Verification with your own email inbox | ✅ Complete |

> **⚠️ Important**: SheerID `programId` values are updated periodically. Each platform can be
> updated independently - set `SHEERID_PROGRAM_ID_<PLATFORM>` in `.env` or use the admin
> command `/setprogram` (takes effect immediately). See "Updating programId" below.

### ✨ Core Features

### 🔥 Google One SKU Tools (G1 ACQ Plus)

- Integrated Shadowrocket module and SKU catalog from [g1-acq-plus](https://github.com/Dgkncn/g1-acq-plus)
- Use `/g1` in the bot to get the module link and instructions for unlocking hidden free trial / discount SKUs for Google AI Pro and Ultra
- Files located in `g1-acq-plus/` directory
- **Note**: Ultra methods currently reported blocked; always check the original source for latest status


- 🚀 **Automated Flow**: One-click information generation, document creation, and verification submission
- 🎨 **Smart Generation**: Automatically generates student/teacher ID card PNG images
- 💰 **Credit System**: Check-in, invite, card key redemption and paid credit packages for earning credits
- 💳 **Payment Process**: Buy credit packages with **Telegram Stars (XTR, no provider token)**, Telegram Payments or manual transfers (`/buy`), with idempotent order settlement and Stars refunds
- 🔐 **Secure & Reliable**: MySQL database with environment variable configuration
- ⚡ **Concurrency Control**: Smart management of concurrent requests for stability
- 👥 **Management Features**: Complete user management and credit management system
- 🔐 **CAPTCHA Support**: Manual token or automatic solving (CapSolver, 2captcha, Anti-Captcha, CapMonster) for the SheerID 2026 API
- 🧩 **Per-platform program IDs**: every platform has its own configurable SheerID `programId` (.env or live admin command)
- **CAPTCHA spending limit**: at most one provider task per invocation; a rejection never triggers a second purchase or resubmission
- 🔄 **Graceful Shutdown**: Clean shutdown on SIGINT/SIGTERM signals
- 📊 **Connection Pooling**: MySQL connection pool for better performance
- 🧩 **Modular Design**: Shared base class for all verification modules

### 🆕 What's New in v2.0.0

- Updated all dependencies to latest stable versions (2026)
- Fixed compatibility issues with python-telegram-bot 21.x
- Fixed httpx and Playwright compatibility
- Added CAPTCHA auto-solving fallback (2captcha support)
- Added ChatGPT Military verification module (/verify6)
- Improved error handling and resource management
- Added context manager support for all verifier classes
- Enhanced security with sensitive data masking in logs
- Project renamed from tgbot-verify to ExaBot-verify

### ⭐ What's New in v2.3.0 (Telegram Stars)

- **Telegram Stars (XTR) payments** - `/buy` sends a Stars invoice with
  `currency="XTR"` and **no provider token** (`PAYMENT_PROVIDER=stars`); the digital
  goods rules of Telegram are respected because the goods are sold for Stars
- **Full pre-checkout validation** for both Stars and fiat invoices (order exists,
  belongs to the payer, still pending, provider is an invoice provider, currency `XTR`
  for Stars, amount matches)
- **Settlement exactly once** - the Stars `telegram_payment_charge_id` is stored on the
  order and the `pending -> paid` transition still runs in one transaction, so a
  repeated `successful_payment` grants nothing twice
- **Real Stars refunds** - `/refundorder` claws the credits back and calls
  `refundStarPayment`; `/refundorder <order_id> stars` retries a failed Stars refund
  without touching the credits again (new `payment_orders.refunded_at` column with an
  automatic migration)
- **Stars prices per package** - optional `"stars"` in `PAYMENT_PACKAGES` /
  `/setpackages`, otherwise derived from the fiat price with `PAYMENT_STARS_PER_USD`
- **Admin visibility** - `/paystats` and `/health` report the provider, charge
  currency, Stars readiness and a per-provider/currency order breakdown; `/orders`
  shows the provider and whether the Stars were refunded on Telegram
- **Manual and fiat Telegram Payments keep working unchanged**
- **New mocked test suite** - `tests/test_stars_payments.py` (101 tests: invoice
  payloads, pre-checkout rules, idempotent settlement, Stars refunds, admin alerts,
  admin commands, the `payment_orders` layer, the new column migration and the
  pre-flight script), 373 tests in total

### 💳 What's New in v2.2.0 (payment process)

- **Buy credits** - `/buy` lists credit packages and starts a payment; `/orders` tracks them
- **Two providers** - Telegram Payments (invoices + `pre_checkout_query` validation) or
  manual bank/crypto transfers that the admin settles with `/confirmorder`
- **Idempotent settlement** - the `pending -> paid` transition and the credit grant run in
  one database transaction, so a retried callback or a duplicate confirmation can never
  grant credits twice
- **Safe refunds** - `/refundorder` claws the credits back only when the user still has
  them (never pushes a balance below zero)
- **Live package management** - `/setpackages <json>` / `/resetpackages` (stored in the
  database, active immediately) plus `PAYMENT_PACKAGES` in `.env`
- **Health integration** - `/health` and `/paystats` report the payment provider,
  package source and order totals (provider tokens are never logged or shown)
- **93 new tests** - package parsing/resolution, order lifecycle SQL logic, all payment
  handlers and the bot handler wiring

### 🚀 What's New in v2.1.0 (platform control & CAPTCHA automation)

- **CapSolver integration** (plus Anti-Captcha and CapMonster) - the API key is read from
  `.env` (`CAPSOLVER_API_KEY` or `CAPTCHA_API_KEY`)
- **Per-platform program IDs** - every platform resolves its own `programId`
  (`.env` override, live `/setprogram` command or the shipped default)
- **Live program ID management** - `/programs`, `/setprogram`, `/resetprogram` admin
  commands (changes apply instantly, no restart)
- **Health monitoring** - `/health` reports database, CAPTCHA and concurrency state
- **Automatic CAPTCHA retry** was introduced in this release and has since been removed to prevent duplicate provider charges.
- **Per-platform CAPTCHA settings** - service, API key, site key and page URL can differ
  per platform
- **Concurrency tuning** - `VERIFY_MAX_CONCURRENCY` and `VERIFY_CONCURRENCY_<TYPE>`
- **Verification history** - `/history` for users and `/check <verification_id>` for any platform
- **New test suite** - 175 tests (unit + socket level CAPTCHA integration tests)

### 🐞 What's New in v2.0.1 (bug fixes & hardening)

- Fixed a `NameError` that crashed every standard verification flow (/verify, /verify2, /verify3, /verify5) when recording the result
- Fixed credit accounting: failed balance deductions and duplicate daily check-ins no longer report success (prevents free verifications)
- Blocked self-referral credit farming via `/start <own_user_id>`
- Verifier HTTP clients are now always closed after use (no leaked connections)
- Safer profile updates and broadcast status reporting; DB helpers used instead of raw connections
- `config` is now importable without `BOT_TOKEN` (tests, CLIs); the bot validates it at startup
- Added a regression test suite (`tests/`)

---

## 🛠️ Tech Stack

- **Language**: Python 3.11+
- **Bot Framework**: python-telegram-bot 21.4
- **Database**: MySQL 5.7+
- **Browser Automation**: Playwright
- **HTTP Client**: httpx
- **Image Processing**: Pillow, reportlab, xhtml2pdf
- **Environment Management**: python-dotenv

---

## 🚀 Quick Start

### 1. Clone the Project

```bash
git clone https://github.com/hleliofficiel/ExaBot-verify.git
cd ExaBot-verify
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure Environment Variables

Copy `env.example` to `.env` and fill in the configuration:

```env
BOT_TOKEN=your_bot_token_here
CHANNEL_USERNAME=your_channel
CHANNEL_URL=https://t.me/your_channel
ADMIN_USER_ID=your_admin_id

MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=your_password
MYSQL_DATABASE=exabot_verify
```

### 4. Start the Bot

```bash
python bot.py
```

### 5. Run the Tests (optional)

The test suite runs without a database or Telegram account:

```bash
python -m unittest discover -s tests -t . -v
```

The suite is split into three kinds of tests:

| Kind | What it verifies | Needs network / API key |
|------|------------------|-------------------------|
| Unit tests (`test_captcha_services.py`, ...) | payloads, status handling, error paths with a fake HTTP client | no |
| Integration tests (`test_captcha_integration.py`) | the **real** solver code over **real TCP sockets** against a local server that implements the CapSolver `createTask`/`getTaskResult` contract | no (localhost only) |
| Live smoke test | a real `api.capsolver.com` call | **yes** - API key + internet |

To verify the integration against the **real** service (costs provider balance and
needs outbound network access), use the bundled smoke test:

```bash
# Show the resolved configuration only (no API call, no cost)
python scripts/capsolver_smoke_test.py --platform one --dry-run

# Solve one real CAPTCHA and print the token length (the token itself is truncated)
python scripts/capsolver_smoke_test.py --platform one
```

The script masks the API key, prints the detected task type and exits with
`0` (solved), `1` (failed) or `2` (not configured).

#### Payment tests: what is mocked and what needs real Telegram

The payment suite (`test_payments.py`, `test_payment_database.py`,
`test_payment_commands.py`, `test_stars_payments.py`, `test_bot_registration.py`)
never talks to Telegram, and that is deliberate - a payment test must not move real
money:

| Kind | What it verifies | Needs real Telegram / money |
|------|------------------|-----------------------------|
| Mocked unit tests | package parsing and Stars price derivation, invoice
payloads (currency `XTR`, **no provider token**, integer Star amounts), every
pre-checkout refusal path, settlement exactly once, Stars refund calls
(`refundStarPayment` is a fake bot method here), admin commands, `/health` and
`/paystats` output, the SQL/transaction logic of `payment_orders` with scripted
cursors | no |
| Handler wiring (`test_bot_registration.py`) | that the `pre_checkout_query` and
`successful_payment` handlers and every payment command are registered on a real
`python-telegram-bot` `Application` | no (no network) |
| **Real Telegram verification - not covered by the suite** | an actual Stars
invoice dialog, a real `pre_checkout_query` / `successful_payment` round trip, a real
`refundStarPayment` call and the final Stars/currency prices | **yes** - real bot,
real Telegram account, real Stars balance |

Before you start the bot with `PAYMENT_PROVIDER=stars`, the bundled pre-flight check
prints the resolved provider, the packages with both prices and the exact invoice
payload (it never calls Telegram):

```bash
# whole catalogue
python scripts/stars_smoke_test.py

# a single package
python scripts/stars_smoke_test.py --package starter
```

Exit codes: `0` = configuration looks usable, `1` = Stars is selected but something is
missing, `2` = Stars is not the active provider.

So before going live you have to verify by hand (a Stars payment cannot be simulated
outside Telegram):

1. `/buy <package>` with `PAYMENT_PROVIDER=stars` shows the Stars invoice dialog and
   the number of Stars matches `PAYMENT_PACKAGES`
2. Confirming the payment adds the credits exactly once and `/orders` shows the order
   as `paid` with its Telegram charge id
3. `/refundorder <order_id>` returns the Stars to your test account and removes the
   credits (the order then shows it was refunded on Telegram)
4. Sending `/buy` twice and paying twice creates two separate orders - never a double
   credit on one order

---

## 🐳 Docker Deployment

```bash
cp env.example .env
nano .env
docker-compose up -d
docker-compose logs -f
```

`docker-compose up` starts both the bot and a MySQL 8 container (data is kept in
the `mysql_data` volume). Make sure `.env` defines `BOT_TOKEN`, `ADMIN_USER_ID`
and `MYSQL_PASSWORD`; optionally set `MYSQL_ROOT_PASSWORD` for the database
container. To use an external MySQL server instead, remove the `db` service and
set `MYSQL_HOST` in `.env` to your database host.

Manual build:

```bash
docker build -t exabot-verify .
docker run -d --name exabot-verify --env-file .env -v $(pwd)/logs:/app/logs exabot-verify
```

---

## 📖 Usage Instructions

### User Commands

```
/start              # Start using (register)
/about              # Learn about bot features
/balance            # Check credit balance
/qd                 # Daily check-in (+1 credit)
/invite             # Generate invite link (+2 credits per person)
/use <card key>     # Redeem a card key for credits
/buy [package]      # List credit packages / buy one (Telegram Stars or the
                    # configured provider)
/orders             # Show your payment orders
/verify <url>       # Gemini One Pro verification
/verify2 <url>      # ChatGPT Teacher K12 verification
/verify3 <url>      # Spotify Student verification
/verify4 <url>      # Bolt.new Teacher verification
/verify5 <url>      # YouTube Student Premium verification
/verify6 <url>      # ChatGPT Military verification
/getV4Code <id>     # Fetch Bolt.new verification code
/check <id>         # Check the status of any verification
/g1                 # Google One free trial / SKU tools
/g1run <acc>        # Login into Android emulator then run G1 stack script
/g1promo <acc> [device] [--dry] [--pin <pin>] [--force]  # Spoof device & activate $0 brand promo (Xiaomi/Pixel)
/spoof [device|off] # Spoof Android device identity (SpoofingCollection)
/history            # Show your recent verifications
/help               # View help information
```

### Admin Commands

```
/addbalance <user_id> <amount>               # Add credits to a user
/block <user_id>                             # Block a user
/white <user_id>                             # Unblock a user
/blacklist                                   # View blocked users
/genkey <key> <credits> [uses] [days]        # Generate a redeem key
/listkeys                                    # View redeem key list
/broadcast <text>                            # Broadcast message to all users
/programs                                    # Show program IDs + CAPTCHA status per platform
/health                                      # Database, CAPTCHA and concurrency health
/setprogram <platform> <program_id>          # Update a platform program ID (no restart)
/resetprogram <platform>                     # Remove a program ID override
/cleanhistory [days|all]                     # Delete old verification records (default 30 days)
/confirmorder <order_id> [reference]         # Confirm a manual payment (adds credits)
/cancelorder <order_id>                      # Cancel a pending payment order
/refundorder <order_id> [stars]              # Refund a paid order (claws credits back,
                                             # Stars refunds go through Telegram)
/paystats                                    # Payment provider status + order totals
/setpackages <json>                          # Update the credit packages (no restart)
/resetpackages                               # Restore the default credit packages
```

### Program IDs (per platform)

Every platform (`one`, `k12`, `spotify`, `bolt`, `youtube`, `military`) has its own
SheerID `programId`. The value is resolved in this order:

1. **Runtime override** - `/setprogram <platform> <program_id>` (stored in the database, active immediately)
2. **Environment variable** - `SHEERID_PROGRAM_ID_<PLATFORM>` in `.env`
3. **Default** - the value shipped in `<platform>/config.py`

```env
SHEERID_PROGRAM_ID_ONE=67c8c14f5f17a83b745e3f82
SHEERID_PROGRAM_ID_K12=68d47554aa292d20b9bec8f7
SHEERID_PROGRAM_ID_SPOTIFY=63fd266996552d469aea40e1
SHEERID_PROGRAM_ID_BOLT=68cc6a2e64f55220de204448
SHEERID_PROGRAM_ID_YOUTUBE=633f45d7295c0551ab43b87a
SHEERID_PROGRAM_ID_MILITARY=68d47554aa292d20b9bec8f7
```

Invalid values (anything other than 24 hexadecimal characters) are rejected and the
default is used instead, so a typo can never break a verification flow.
Use `/programs` to check the active ID and its source for every platform.

### 💳 Payment process (buying credits)

Users can buy credit packages in addition to the free credits (check-in, invites,
card keys):

1. `/buy` shows the packages, `/buy <package_id>` starts the payment
2. The bot creates a **pending order** (`PAY-XXXXXXXXXX`) in the database
3. The user pays - with **Telegram Stars**, with Telegram Payments (invoice inside
   the bot) or with a manual bank/crypto transfer
4. The order is settled and the credits are added to the balance

**Providers** (set `PAYMENT_PROVIDER` in `.env`):

| Provider | Flow | Settlement |
|----------|------|------------|
| `stars` | Telegram **Stars** invoice (currency `XTR`, **no provider token**, nothing to configure in @BotFather) | automatic - the `pre_checkout_query` is validated (order exists, belongs to the user, currency `XTR`, Stars amount matches) and the credits are granted from `successful_payment` |
| `telegram` | Telegram Payments invoice (`TELEGRAM_PAYMENT_TOKEN` from @BotFather) | automatic - same validation, fiat currency |
| `manual` (default) | the bot shows `PAYMENT_INSTRUCTIONS` (bank account / crypto wallet) together with the order id | the admin runs `/confirmorder <order_id> [reference]` |
| `disabled` | `/buy` reports that purchasing is off | - |

> **⚖️ Compliance**: Telegram's rules require **digital goods and services to be sold
> for Telegram Stars**. Credits are digital goods, so `PAYMENT_PROVIDER=stars` is the
> only provider that is fully compliant *inside* Telegram. `PAYMENT_PROVIDER=manual`
> is meant for money that the admin collects **outside** the bot (bank transfer,
> crypto) - that flow is between you and your users. Do not sell credits for fiat
> currency inside Telegram with the `telegram` provider.
> Star prices must be positive integers (`XTR` has no decimals), which the package
> validation enforces.

### ⭐ Telegram Stars (XTR)

`PAYMENT_PROVIDER=stars` is the recommended setting for a credits bot. Nothing has to
be created in @BotFather - every bot can charge Stars - and no provider token is
involved.

```env
PAYMENT_PROVIDER=stars
PAYMENT_STARS_PER_USD=50     # used for packages without an explicit "stars" price
```

How it works end to end:

1. `/buy <package>` creates a pending order with `provider='stars'`, `currency='XTR'`
   and `amount` = the number of Stars
2. The bot sends the invoice with `currency="XTR"`, **no provider token**
   (`provider_token=""`, the documented value for Stars) and integer Star prices
3. Telegram shows the Stars confirmation dialog and sends `pre_checkout_query`:
   the order must exist, belong to the payer, still be `pending`, use the `stars`
   provider, be charged in `XTR` and match the stored amount - otherwise it is
   refused with a readable error and no money moves
4. After the user confirms, Telegram sends `successful_payment`. The handler stores
   `telegram_payment_charge_id` as the order reference and runs the same
   `pending -> paid` transaction that grants the credits, so a duplicated update can
   never grant the credits twice
5. `/refundorder <order_id>` claws the credits back **and** calls
   `refundStarPayment`, so the Stars really return to the user. If that call fails
   (network problem, a Stars refund Telegram refuses, an older python-telegram-bot
   without `refundStarPayment`, …) the order stays refunded but the reply tells you to
   retry with `/refundorder <order_id> stars` - that path never touches the credits
   again and only repeats the Telegram refund

Fiat prices and Stars prices live side by side in the package list, so switching the
provider does not change your catalogue. Packages without an explicit `stars` value
get one derived from the fiat price (`PAYMENT_STARS_PER_USD`), and the default
packages ship with fixed Stars prices (50 / 125 / 250).

**Credit packages** are resolved in this order:

1. **Runtime override** - `/setpackages <json>` (stored in the database, active immediately)
2. **Environment variable** - `PAYMENT_PACKAGES` in `.env`
3. **Default** - three built-in packages (starter / basic / pro)

```env
PAYMENT_PACKAGES=[{"id": "starter", "name": "Starter pack", "credits": 5, "price": 100, "stars": 50}, {"id": "basic", "name": "Basic pack", "credits": 15, "price": 250, "stars": 125}, {"id": "pro", "name": "Pro pack", "credits": 40, "price": 500, "stars": 250}]
```

`price` is an integer in the minor unit of `PAYMENT_CURRENCY` (100 = 1.00), exactly
like the Telegram Payments API expects; `stars` is the optional Telegram Stars price
(an integer number of Stars). Invalid entries are dropped, so one typo can never break
the payment flow.

**Money safety rules** (all covered by tests):

- Settling an order and granting its credits happens in **one transaction** - a
  retried provider callback or a duplicate `/confirmorder` can never grant the
  credits twice (the second attempt reports "already paid")
- A paid order can only be settled while it is `pending`; cancelled/refused orders
  can never be settled afterwards
- `/refundorder` removes the granted credits only when the user still has them, so a
  refund never pushes a balance below zero
- Provider tokens are secrets: they are never logged, never stored in the database
  and never shown in bot replies (`/paystats` only reports `set`/`missing`)
- Telegram Stars orders are settled **only** by Telegram: `/confirmorder` warns before
  it touches a Stars order (it stays available as a recovery path when the automatic
  settlement failed) and the Stars money is only refunded through `refundStarPayment`

Use `/orders` (user) and `/paystats` (admin) to follow the order states:
`pending → paid` or `pending → cancelled`, and `paid → refunded`.

### 📱 Android Device Spoofing (`/spoof`) & Brand Promos (`/g1promo`)

When running with the bundled `redroid` Android 11 container (`ANDROID_ADB_HOST`, default `android:5555`), the bot can spoof the device identity and activate $0 OEM Google One promo trials via Frida.

#### Device Spoofing (`/spoof`)

Profiles come from the `spoofing/` git submodule (`SpoofingCollection`, `spoofing/devices.json`):

```bash
git submodule update --init spoofing
```

- `/spoof` — list available profiles and show the current device identity (`ro.product.*`, `ro.build.*`)
- `/spoof <name>` — apply a profile at runtime via `adb shell setprop` (e.g. `/spoof Xiaomi17ProMax` or `/spoof Pixel10ProXL`); original props are snapshotted once to `tmp/spoof-snapshot.json`
- `/spoof off` — restore the snapshotted props and delete the snapshot
- **`SPOOF_DEVICE`** in `.env` — optional profile auto-applied on every bot startup (redroid props are in-memory and reset when the Android container restarts)

#### Brand Promo Activation (`/g1promo`)

```
/g1promo email:password:2fa_secret [device] [--dry] [--pin <pin>] [--force]
```

End-to-end flow:

1. Checks the local per-account ledger (`tmp/g1promo-accounts.json`) so an account that already activated a 1-per-account EFT promo is skipped safely unless `--force` or `--dry` is passed, and acquires the single-device Android container lock to prevent concurrent ADB/Frida collisions
2. Resolves `[device]` (or falls back to `SPOOF_DEVICE`) and applies the spoof profile via `/spoof`
3. Logs the Google account into Android and Google Play Store (`uiautomator`), ensures Google One is installed, and runs `full_prep`
4. Runs `g1-acq-plus/android-mumu-scripts/g1promo.py` over ADB + Frida (`frida==16.5.9` in `requirements.txt`; 17.x removed the Java bridge and is rejected):
   - **Xiaomi / POCO / Redmi / BlackShark / Leitz** → scans 3-month pools (`g1.2tb.ai.3months_eft` + `.1`–`.30`) + `g1.2tb.ai.subs_variant`
   - **Pixel** → scans 6-month pools (`g1.2tb.ai.6months_eft` + `.1`–`.26`) + `g1.2tb.ai.subs_variant`
   - Picks the highest-scoring **$0** offer (brand match > duration > period > pool) and launches single-offer checkout gated by `confirm_zero()` so paid offers are never purchased (passes `--pin` or the account password via `G1_PURCHASE_PASSWORD` if Play asks for purchase verification)
   - Verifies the subscription expiry in Google Play's `library.db` before and after, and records the result in `tmp/g1promo-accounts.json`
   - Pass `--dry` to scan eligible $0 offers without launching checkout
5. **Remote Frida (`G1_FRIDA_REMOTE`)**: for networked redroid/ADB targets, `g1promo.py` and `g1stack.py` automatically create an `adb forward` tunnel to device port `27042` and set `G1_FRIDA_REMOTE=127.0.0.1:<port>` (read by `ultra0_opt._frida_device()`). You can also set `G1_FRIDA_REMOTE=host:port` manually to connect directly to a remote `frida-server`; when unset, local USB Frida is used.

### Usage Flow

1. Visit the corresponding service's verification page and start the verification process
2. Copy the full URL containing `verificationId` from your browser's address bar
3. Send to the bot: `/verify3 https://services.sheerid.com/verify/xxx/?verificationId=yyy`
4. Wait for the bot to automatically process; review usually completes within a few minutes

---

## 📁 Project Structure

```
ExaBot-verify/
├── bot.py                  # Bot main entry point
├── config.py               # Global configuration
├── database_mysql.py       # MySQL database management
├── env.example             # Environment variable template
├── requirements.txt        # Python dependencies
├── Dockerfile              # Docker configuration
├── docker-compose.yml      # Docker Compose configuration
├── handlers/               # Command handlers
│   ├── user_commands.py
│   ├── admin_commands.py
│   ├── payment_commands.py # Payment process (buy, orders, settlement)
│   └── verify_commands.py
├── one/                    # Gemini One Pro module
├── k12/                    # ChatGPT K12 module
├── spotify/                # Spotify Student module
├── youtube/                # YouTube Premium module
├── Boltnew/                # Bolt.new module
├── military/               # ChatGPT Military module
├── scripts/                # Manual tooling (not used by the bot at runtime)
│   ├── capsolver_smoke_test.py  # real API smoke test (costs provider balance)
│   ├── captcha_diagnose.py      # offline CAPTCHA config/response diagnostic
│   └── stars_smoke_test.py      # Telegram Stars pre-flight check (no API calls)
├── tests/                  # Test suite (unittest, no external services needed)
└── utils/                  # Utility functions
    ├── messages.py
    ├── concurrency.py
    ├── checks.py
    ├── platforms.py        # Platform registry (program IDs, CAPTCHA settings)
    ├── captcha_solver.py   # CapSolver / 2captcha / Anti-Captcha / CapMonster
    ├── payments.py         # Payment process (packages, providers, pricing)
    └── sheerid_base.py     # Shared base class for all verifiers
```

---

## ⚙️ Configuration

### Environment Variables

| Variable Name | Required | Description |
|--------------|----------|-------------|
| `BOT_TOKEN` | ✅ | Telegram Bot Token |
| `ADMIN_USER_ID` | ✅ | Admin Telegram User ID |
| `MYSQL_HOST` | ✅ | MySQL host address |
| `MYSQL_USER` | ✅ | MySQL username |
| `MYSQL_PASSWORD` | ✅ | MySQL password |
| `MYSQL_DATABASE` | ✅ | Database name |
| `CHANNEL_USERNAME` | ❌ | Channel username (default: pk_oa) |
| `CHANNEL_URL` | ❌ | Channel link |
| `MYSQL_PORT` | ❌ | MySQL port (default: 3306) |
| `CAPTCHA_SERVICE` | ❌ | `capsolver`, `2captcha`, `anticaptcha`, `capmonster` or empty (manual tokens only) |
| `CAPTCHA_API_KEY` | ❌ | Generic solving API key (fallback for the service specific keys) |
| `CAPSOLVER_API_KEY` | ❌ | CapSolver API key (takes precedence over `CAPTCHA_API_KEY`) |
| `TWOCAPTCHA_API_KEY` | ❌ | 2captcha API key (alias: `CAPTCHA_API_KEY_2CAPTCHA`) |
| `ANTICAPTCHA_API_KEY` | ❌ | Anti-Captcha API key (alias: `CAPTCHA_API_KEY_ANTICAPTCHA`) |
| `CAPMONSTER_API_KEY` | ❌ | CapMonster API key (alias: `CAPTCHA_API_KEY_CAPMONSTER`) |
| `CAPTCHA_SOLVE_TIMEOUT` | ❌ | Max seconds to wait for a solved token (default: 120) |
| `CAPTCHA_SOLVE_INTERVAL` | ❌ | Delay between solver polls in seconds (default: 2) |
| `CAPTCHA_TASK_TYPE` | ❌ | `auto`, `hcaptcha`, `turnstile` or `recaptcha` (default: auto) |
| `CAPTCHA_PAGE_ACTION` | ❌ | reCAPTCHA v3 action name sent to the solver (default: `verify`) |
| `CAPTCHA_TASK_TYPE_<PLATFORM>` | ❌ | Per-platform CAPTCHA type override |
| `CAPTCHA_PAGE_ACTION_<PLATFORM>` | ❌ | Per-platform reCAPTCHA action override |
| `CAPSOLVER_API_BASE` | ❌ | Override the CapSolver API base URL (default: `https://api.capsolver.com`) |
| `CAPTCHA_TASK_EXTRA` | ❌ | JSON object merged into every solver task, e.g. `{"isInvisible": true}` |
| `SHEERID_CAPTCHA_SITEKEY` | ❌ | Site key used for automatic solving |
| `SHEERID_CAPTCHA_PAGE_URL` | ❌ | Page URL used for automatic solving |
| `SHEERID_PROGRAM_ID_<PLATFORM>` | ❌ | Per-platform SheerID program ID override |
| `CAPTCHA_SERVICE_<PLATFORM>` | ❌ | Per-platform solving service override |
| `CAPTCHA_API_KEY_<PLATFORM>` | ❌ | Per-platform solving API key override |
| `SHEERID_CAPTCHA_SITEKEY_<PLATFORM>` | ❌ | Per-platform site key override |
| `VERIFY_MAX_CONCURRENCY` | ❌ | Global concurrency cap (default: auto from CPU/RAM) |
| `VERIFY_CONCURRENCY_<TYPE>` | ❌ | Per verification type concurrency limit |
| `PAYMENT_PROVIDER` | ❌ | `stars` (Telegram Stars, recommended), `telegram`, `manual` (default) or `disabled` |
| `TELEGRAM_PAYMENT_TOKEN` | ❌ | Provider token from @BotFather (required for `telegram`, never for `stars`) |
| `PAYMENT_CURRENCY` | ❌ | Fiat package currency (ISO 4217, default: `USD`); Stars always charge `XTR` |
| `PAYMENT_STARS_PER_USD` | ❌ | Stars per 1 `PAYMENT_CURRENCY` for packages without an explicit `stars` price (default: `50`) |
| `PAYMENT_INSTRUCTIONS` | ❌ | Payment details shown for the manual provider |
| `PAYMENT_PACKAGES` | ❌ | JSON list of credit packages incl. optional `stars` prices (runtime `/setpackages` wins) |
| `ANDROID_ADB_HOST` | ❌ | ADB target of the Android (`redroid`) container (default: `android:5555`) |
| `SPOOF_DEVICE` | ❌ | Device profile from `spoofing/devices.json` auto-applied at bot startup (e.g. `Xiaomi17ProMax`, `Pixel10ProXL`) |
| `G1_FRIDA_REMOTE` | ❌ | Optional `host:port` for remote `frida-server` (auto-configured via `adb forward` by `g1promo.py`) |

### Updating programId

If verification keeps failing, the `programId` may have expired. Update steps:

1. Visit the corresponding service verification page, open browser developer tools (F12) → Network tab
2. Start the verification flow, look for `https://services.sheerid.com/rest/v2/verification/` requests
3. Extract the `programId` from the request (24 hexadecimal characters)

Then update it in one of three ways - no code change required:

| Method | How | When it applies |
|--------|-----|-----------------|
| Live command | `/setprogram spotify <program_id>` | Immediately, stored in the database |
| Environment | `SHEERID_PROGRAM_ID_SPOTIFY=<program_id>` in `.env` | On restart |
| Source default | `spotify/config.py` → `PROGRAM_ID` | On restart |

Platform keys: `one`, `k12`, `spotify`, `bolt`, `youtube`, `military`
(you can also use the command, e.g. `/setprogram /verify3 <program_id>`).

Run `/programs` to see the active ID and its source for every platform.

### Credit Configuration (config.py)

```python
VERIFY_COST = 1        # Credits deducted per verification
CHECKIN_REWARD = 1     # Daily check-in reward
INVITE_REWARD = 2      # Referral reward
REGISTER_REWARD = 1    # Registration bonus
```

### 🔐 CAPTCHA Token (SheerID 2026 Update)

`invalidCaptchaToken` during `collectStudentPersonalInfo` is a rejection by
SheerID, not a solver timeout or an explanation of the underlying reason.
For real verification use the official hosted page. Do not extract a token
from a submitted browser request and send it again. Manual-token inputs are
for program-authorized integrations and test fixtures only.

**Usage with the bot:**

```
/verify <verification_url> <captcha_token>
/verify2 <verification_url> <captcha_token>
/verify3 <verification_url> <captcha_token>
/verify4 <verification_url> <captcha_token>
/verify5 <verification_url> <captcha_token>
/verify6 <verification_url> <captcha_token>
```

If no captcha token is provided, credits will be refunded automatically on failure.

### 🤖 Automatic CAPTCHA Solving (Optional Fallback)

The bot can automatically solve CAPTCHA challenges with a third-party solving service.
Supported services: **CapSolver** (`capsolver`), **2captcha**, **Anti-Captcha** and
**CapMonster**. This is optional — if not configured, users must provide a manual token.

**To enable automatic CAPTCHA solving (CapSolver example):**

1. Add these variables to your `.env` file:

```env
CAPTCHA_SERVICE=capsolver
CAPSOLVER_API_KEY=your_capsolver_api_key_here
CAPTCHA_SOLVE_TIMEOUT=120
CAPTCHA_SOLVE_INTERVAL=2
CAPTCHA_TASK_TYPE=auto
SHEERID_CAPTCHA_SITEKEY=your_sheerid_hcaptcha_sitekey_here
SHEERID_CAPTCHA_PAGE_URL=https://services.sheerid.com/verify/
```

2. Get your API key from [capsolver.com](https://capsolver.com)
   (or 2captcha.com / anti-captcha.com / capmonster.cloud)
3. Get the SheerID hCaptcha/Turnstile sitekey from the verification page DevTools

`CAPTCHA_API_KEY` is used as a fallback when no service specific key is set, and
`CAPTCHA_TASK_TYPE=auto` detects hCaptcha / Cloudflare Turnstile / reCAPTCHA v3 from
the site key automatically.

**Service API key variables:** each service has its own variable, checked in this order:
`CAPTCHA_API_KEY_<PLATFORM>` → `CAPTCHA_API_KEY_<SERVICE>` → `CAPSOLVER_API_KEY` /
`TWOCAPTCHA_API_KEY` / `ANTICAPTCHA_API_KEY` / `CAPMONSTER_API_KEY` → `CAPTCHA_API_KEY`.

**What is sent to CapSolver** (`POST https://api.capsolver.com/createTask`, then
`POST https://api.capsolver.com/getTaskResult` polling every `CAPTCHA_SOLVE_INTERVAL`
seconds until `CAPTCHA_SOLVE_TIMEOUT`):

| CAPTCHA type | CapSolver task |
|--------------|----------------|
| hCaptcha | `HCaptchaTaskProxyLess` |
| Cloudflare Turnstile | `AntiTurnstileTaskProxyLess` |
| reCAPTCHA v3 | `ReCaptchaV3TaskProxyLess` (+ `pageAction`) |

**Per-platform overrides** (each platform can use a different service, key or site key):

```env
CAPTCHA_SERVICE_SPOTIFY=capsolver
CAPTCHA_API_KEY_SPOTIFY=your_key_here
SHEERID_CAPTCHA_SITEKEY_YOUTUBE=your_sitekey
SHEERID_CAPTCHA_PAGE_URL_SPOTIFY=https://services.sheerid.com/verify/spotify-student/
CAPTCHA_TASK_TYPE_SPOTIFY=turnstile
CAPTCHA_PAGE_ACTION_SPOTIFY=submit
```

**How it works:**
- If a user provides a manual CAPTCHA token as the 2nd argument, it is used directly.
- If no manual token is provided, the bot attempts automatic solving via the configured service.
- A SheerID rejection (`invalidCaptchaToken`) stops the attempt. No replacement
  task is purchased. Polling the original task is not another task. Starting a
  new command can incur another charge.
- Automatic solving typically takes 30-120 seconds.
- Bot credits are separate from provider fees. A bot refund does not refund a
  solver task. The verification log records CapSolver create requests, task ID
  if known, and numeric provider-reported cost if available. Missing cost means
  unknown (not zero); use the provider's billing record for settlement.
- API keys are only read from the environment: they are never written to the database,
  never printed in logs and never echoed back to Telegram users (`/programs` only reports
  `api key: set|missing`).

**Error handling:** `errorId != 0` answers are logged with their `errorCode` /
`errorDescription` and abort the attempt (no retry, so a bad key or an empty balance is
not hammered). Network errors, HTTP 429 and 5xx answers while polling are retried up to
3 times in a row (`max_transient_errors`) because the task was already paid for. A
non-JSON answer, an unknown `status` or a `ready` status without a token is treated as a
failure. Every failure returns `None`, so the caller refunds the user's credit.

**A solver token is not a successful verification.** The solver and SheerID are two
separate stages:

1. `createTask` / `getTaskResult` returning `status=ready` only means the provider
   produced a token. The bot logs `returned a solved token`, not `verification
   succeeded`, and records the outcome in `solver.last_solve` (`status`,
   `task_type`, `provider_status`, `task_id`, `error` - never the API key).
2. The verifier infers acceptance of the submitted step only from an error-free
   2xx SheerID response advancing to a recognized next step. This is not proof
   of eligibility. Document submission requires confirmation; `pending` is not
   approval, and only `success` confirms final approval.

SheerID does not always answer CAPTCHA rejection with `currentStep == "error"`.
The observed production failure keeps `currentStep` at `collectStudentPersonalInfo`
and returns `errorIds: ["invalidCaptchaToken"]`:

```json
{
  "verificationId": "6b17eb4346e74774b0ab26d0",
  "currentStep": "collectStudentPersonalInfo",
  "errorIds": ["invalidCaptchaToken"],
  "submissionUrl": "https://services.sheerid.com/rest/v2/verification/6b17eb4346e74774b0ab26d0/step/collectStudentPersonalInfo"
}
```

The base verifier therefore detects CAPTCHA errors from `errorIds` (case-insensitive)
rather than `currentStep`. It reports the rejection with the token source and
solver state for this invocation and stops without retrying. For the incident
findings and validation limits, see [the CAPTCHA review](docs/captcha-review.md).

**Diagnose a failure without spending solver balance:**

```bash
# Effective per-platform settings, provider task name, key source, readiness
python scripts/captcha_diagnose.py --platform spotify --check-config

# Explain a saved SheerID response (the 400 body from the log)
python scripts/captcha_diagnose.py --response response.json --http-status 400

# Built-in regression check for the production failure shape
python scripts/captcha_diagnose.py --self-test

# Optionally call the real solver API (costs balance, token is never printed)
python scripts/captcha_diagnose.py --platform spotify --solve
```

Exit codes: `0` = no CAPTCHA problem detected, `1` = not configured or SheerID
rejected the token, `2` = invalid input.

**Provider specific options:** `CAPTCHA_TASK_EXTRA` is a JSON object merged into every
task payload (mandatory fields always win), e.g. `CAPTCHA_TASK_EXTRA={"isInvisible": true}`
for an invisible hCaptcha widget. Invalid JSON is ignored with a warning, so a typo can
never break verification.

**Endpoints used:** `POST https://api.capsolver.com/createTask` and
`POST https://api.capsolver.com/getTaskResult` (the base URL can be overridden with
`CAPSOLVER_API_BASE`). The API key travels only in the request body (`clientKey`), never
in a URL, a log line or a Telegram message.

**Concurrency tuning (optional):**

```env
VERIFY_MAX_CONCURRENCY=20          # global cap
VERIFY_CONCURRENCY_SPOTIFY_STUDENT=4  # per verification type
```

---

## 🤝 Contact & Collaboration

- 📢 **Telegram Channel**: [@hleliofficiel](https://t.me/hleliofficiel)
- 📧 **Email**: 
- 🐛 **Issue Reports**: [GitHub Issues](https://github.com/hleliofficiel/ExaBot-verify/issues)

Welcome to collaborate and communicate. Please contact via the above methods if interested.

---

## 🛠️ Secondary Development

Secondary development based on this project is welcome. Please follow these rules:

- Keep the original repository address and author information
- Respect the license terms in [LICENSE](LICENSE) (ExaBot Restricted License — personal, non-commercial use; no redistribution or commercial use without prior written consent)
- Personal use is free; commercial use please optimize independently and bear corresponding responsibility

---

## 📜 License

This project is licensed under the [ExaBot Restricted License](LICENSE).

Permission is granted solely for personal, non-commercial use (copying,
modification and running it in your own environment). Redistribution,
commercial use or public sharing without prior written consent from the
author is prohibited. See the [LICENSE](LICENSE) file for the full terms.

---

## 🙏 Acknowledgments

- Thanks to [@ExaVBot](https://t.me/ExaVBot) GGBond for providing the legacy code base
- Thanks to all developers who have contributed to this project

---

## 📊 Project Statistics

[![Star History Chart](https://api.star-history.com/svg?repos=ExaBot/ExaBot-verify&type=Date)](https://star-history.com/#ExaBot/ExaBot-verify&Date)

---

<p align="center">
  <strong>⭐ If this project helps you, please give it a Star to support!</strong>
</p>

<p align="center">
  Made with ❤️ by <a href="https://github.com/hleliofficiel">ExaBot</a>
</p>

---

## ⚠️ Disclaimer & Liability

**The author makes no warranties** regarding the suitability of this
software for any purpose, and is not liable for any direct, indirect,
incidental, special, exemplary, or consequential damages, including but
not limited to loss of use, data, or profits; or business interruption,
however caused and on any theory of liability, whether in contract,
strict liability, or tort (including negligence or otherwise), arising
in any way out of the use of this software, even if advised of the
possibility of such damage.

By using this software, the user accepts full responsibility for any
misuse, legal consequences, or damages arising from its operation. The
author is not responsible for any harm resulting from the software's
use, misuse, or integration into other systems. The license prohibits
redistribution, commercial use, or public sharing of this software in
any form or medium, without prior written consent from the author.
