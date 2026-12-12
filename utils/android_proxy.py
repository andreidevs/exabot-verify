"""Local auth-stripping HTTP/CONNECT proxy relay for the Android (redroid) container.

Android's `settings put global http_proxy` does not support upstream proxy
authentication (`407 Proxy Authentication Required`). This module runs a tiny
TCP/HTTP-CONNECT relay inside the bot container that accepts unauthenticated
connections from `redroid`, injects the Decodo/upstream `Proxy-Authorization`
header for the requested country (`-country-<cc>`), and forwards traffic cleanly.
UDP/443 (QUIC) is blocked on the Android container while the proxy is active so
Google Play / Cronet cannot bypass the HTTP proxy over QUIC.
"""
import base64
import logging
import os
import re
import socket
import threading
import uuid
from typing import Optional, Tuple

from utils.android_google_login import _adb, ensure_adb_connected
from utils.proxy_session import _split

logger = logging.getLogger(__name__)

RELAY_PORT = int(os.environ.get("ANDROID_PROXY_RELAY_PORT", "18080"))


def build_country_proxy_url(
    country: str,
    base_proxy: Optional[str] = None,
    session_id: Optional[str] = None,
) -> str:
    """Build a sticky upstream proxy URL targeted at 2-letter `country` (e.g. 'kz', 'us')."""
    base = (base_proxy if base_proxy is not None else os.environ.get("SHEERID_PROXY") or "").strip()
    if not base:
        raise RuntimeError("SHEERID_PROXY is not configured")
    cc = re.sub(r"[^a-zA-Z]", "", (country or "").strip()).lower()[:2]
    if len(cc) != 2:
        raise RuntimeError(f"invalid 2-letter proxy country code: {country!r}")

    scheme, username, password, host = _split(base)
    tok = (session_id or uuid.uuid4().hex)[:16]

    if "gate.decodo.com" in host.lower():
        if not username.startswith("user-"):
            username = f"user-{username}"
        if "-country-" in username:
            username = re.sub(r"-country-[A-Za-z0-9_]+", f"-country-{cc}", username)
        else:
            username = f"{username}-country-{cc}"
        username = re.sub(r"-state-[A-Za-z0-9_]+", "", username)
        if "-session-" in username:
            username = re.sub(r"-session-[A-Za-z0-9_]+", f"-session-{tok}", username)
        else:
            username = f"{username}-session-{tok}"
        if "-sessionduration-" not in username:
            username = f"{username}-sessionduration-10"
        auth = f"{username}:{password}" if password else username
        return f"{scheme}://{auth}@{host}"

    if "brd.superproxy.io" in host.lower() or "brd-customer" in username.lower():
        for suffix in ("-session-", "-country-", "-state-"):
            idx = username.find(suffix)
            if idx != -1:
                username = username[:idx]
        username = f"{username}-session-{tok}-country-{cc}"
        auth = f"{username}:{password}" if password else username
        return f"{scheme}://{auth}@{host}"

    return base


def _parse_upstream(url: str) -> Tuple[str, int, Optional[str]]:
    scheme, username, password, hostport = _split(url)
    if ":" in hostport:
        host, port_s = hostport.rsplit(":", 1)
        port = int(port_s)
    else:
        host, port = hostport, 8080
    auth_header = None
    if username or password:
        raw = f"{username}:{password}".encode("utf-8")
        auth_header = "Basic " + base64.b64encode(raw).decode("ascii")
    return host, port, auth_header


def _pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            chunk = src.recv(65536)
            if not chunk:
                break
            dst.sendall(chunk)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _inject_proxy_auth(head: bytes, auth_header: Optional[str]) -> bytes:
    """Inject Proxy-Authorization header into an HTTP request / CONNECT header block."""
    if not auth_header:
        return head
    lines = head.split(b"\r\n")
    filtered = [
        ln for ln in lines
        if not ln.lower().startswith(b"proxy-authorization:")
    ]
    if len(filtered) >= 1:
        filtered.insert(1, f"Proxy-Authorization: {auth_header}".encode("ascii"))
    return b"\r\n".join(filtered)


class AuthStripProxyRelay:
    """Single-port local HTTP/CONNECT relay whose upstream target can be swapped live."""

    def __init__(self, bind_host: str = "0.0.0.0", port: int = RELAY_PORT):
        self.bind_host = bind_host
        self.port = port
        self._lock = threading.Lock()
        self._upstream: Optional[Tuple[str, int, Optional[str]]] = None
        self._server: Optional[socket.socket] = None
        self._running = False
        self.connection_count = 0

    def set_upstream(self, proxy_url: str) -> None:
        parsed = _parse_upstream(proxy_url)
        with self._lock:
            self._upstream = parsed
            self.connection_count = 0

    def ensure_started(self) -> int:
        with self._lock:
            if self._running and self._server is not None:
                return self.port
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((self.bind_host, self.port))
            srv.listen(128)
            self.port = srv.getsockname()[1]
            self._server = srv
            self._running = True
            t = threading.Thread(target=self._accept_loop, name="android-proxy-relay", daemon=True)
            t.start()
            return self.port

    def stop(self) -> None:
        with self._lock:
            self._running = False
            srv = self._server
            self._server = None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass

    def _accept_loop(self) -> None:
        while self._running:
            srv = self._server
            if srv is None:
                break
            try:
                client, _ = srv.accept()
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(client,), daemon=True)
            t.start()

    def _handle_client(self, client: socket.socket) -> None:
        upstream_sock: Optional[socket.socket] = None
        try:
            client.settimeout(30)
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = client.recv(8192)
                if not chunk:
                    return
                buf += chunk
            sep = buf.find(b"\r\n\r\n")
            if sep < 0:
                return
            head, rest = buf[:sep], buf[sep + 4:]
            with self._lock:
                up = self._upstream
                self.connection_count += 1
                cnt = self.connection_count
            if cnt <= 5 or cnt % 25 == 0:
                first_line = head.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
                logger.info("Android proxy relay #%d: %s", cnt, first_line[:120])
            if not up:
                client.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
                return
            up_host, up_port, auth_header = up
            upstream_sock = socket.create_connection((up_host, up_port), timeout=25)
            upstream_sock.settimeout(None)
            client.settimeout(None)
            out_head = _inject_proxy_auth(head, auth_header)
            upstream_sock.sendall(out_head + b"\r\n\r\n" + rest)

            t1 = threading.Thread(target=_pipe, args=(client, upstream_sock), daemon=True)
            t2 = threading.Thread(target=_pipe, args=(upstream_sock, client), daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
        except Exception:
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (client, upstream_sock):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass


_RELAY = AuthStripProxyRelay()


def _container_ip() -> str:
    override = (os.environ.get("ANDROID_PROXY_RELAY_HOST") or "").strip()
    if override:
        return override
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "exabot"


def enable_android_proxy(
    country: str,
    target: Optional[str] = None,
    base_proxy: Optional[str] = None,
) -> dict:
    """Route the Android container through a Decodo/upstream proxy for `country`."""
    proxy_url = build_country_proxy_url(country, base_proxy=base_proxy)
    _RELAY.set_upstream(proxy_url)
    port = _RELAY.ensure_started()
    relay_addr = f"{_container_ip()}:{port}"

    serial = ensure_adb_connected(target=target)
    if not serial:
        raise RuntimeError("no Android device connected (check ANDROID_ADB_HOST)")

    # Set global HTTP proxy and drop UDP/443 so Play/Cronet cannot bypass via QUIC.
    _adb("-s", serial, "shell", f"settings put global http_proxy {relay_addr}", timeout=15)
    _adb(
        "-s", serial, "shell",
        "iptables -C OUTPUT -p udp --dport 443 -j DROP 2>/dev/null || "
        "iptables -I OUTPUT -p udp --dport 443 -j DROP",
        timeout=15,
    )

    # Clear Play Store cache if finsky.xml has a different play-country cached (e.g. DE vs KZ).
    cc_upper = country.strip().upper()[:2]
    try:
        chk = _adb(
            "-s", serial, "shell",
            "grep -i 'account-play-country' /data/data/com.android.vending/shared_prefs/finsky.xml 2>/dev/null || true",
            timeout=15,
        )
        cached = re.findall(r">([A-Z]{2})<", chk.stdout or "")
        if cached and any(c != cc_upper for c in cached):
            logger.info("Play Store cached country %s != %s, clearing com.android.vending", cached, cc_upper)
            _adb("-s", serial, "shell", "pm clear com.android.vending", timeout=20)
    except Exception as exc:
        logger.warning("Play country cache check skipped: %s", exc)

    logger.info("Android proxy enabled: country=%s via relay %s on %s", cc_upper, relay_addr, serial)
    return {
        "country": cc_upper.lower(),
        "relay": relay_addr,
        "serial": serial,
    }


def disable_android_proxy(target: Optional[str] = None) -> None:
    """Clear Android's global HTTP proxy and remove the UDP/443 QUIC block."""
    serial = ensure_adb_connected(target=target)
    if not serial:
        return
    try:
        _adb("-s", serial, "shell", "settings put global http_proxy :0", timeout=15)
        _adb(
            "-s", serial, "shell",
            "iptables -D OUTPUT -p udp --dport 443 -j DROP 2>/dev/null || true",
            timeout=15,
        )
    except Exception as exc:
        logger.warning("Failed to clear Android proxy: %s", exc)
