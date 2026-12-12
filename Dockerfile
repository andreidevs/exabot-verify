FROM python:3.12-slim

WORKDIR /app

# Chromium system libraries. This list matches the error from
# `playwright install chromium` on Debian 12.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libnss3 \
    libgbm1 \
    libasound2 \
    libx11-6 \
    libxcomposite1 \
    libxdamage1 \
    libxext6 \
    libxfixes3 \
    libxrandr2 \
    libxkbcommon0 \
    libpango-1.0-0 \
    libcairo2 \
    libdbus-1-3 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libatspi2.0-0 \
    procps \
    xvfb \
    xauth \
    android-tools-adb \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt frida==16.5.9

# Установка Chromium для Playwright.
RUN playwright install chromium

# Установка Google Chrome (channel="chrome") с актуальными зависимостями Debian.
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates fonts-liberation \
    && curl -fsSL https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /tmp/chrome.deb \
    && apt-get install -y --no-install-recommends /tmp/chrome.deb \
    && rm -rf /tmp/chrome.deb /var/lib/apt/lists/*

COPY . .

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DISPLAY=:99

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD pgrep -f "^python.*bot.py" || exit 1

CMD ["sh", "-c", "rm -f /tmp/.X99-lock && Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp & (adb start-server >/dev/null 2>&1 && for i in 1 2 3 4 5 6 7 8 9 10 11 12; do adb connect \"${ANDROID_ADB_HOST:-android:5555}\" 2>/dev/null | grep -qi connected && break; sleep 5; done) & exec python -u bot.py"]
