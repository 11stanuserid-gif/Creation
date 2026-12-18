"""net.py — sandbox/egress abstraction.

Bahut se environments me direct DNS/TCP egress band hota hai: sirf ek local
HTTP proxy gateway (CONNECT) available hota hai. Us case me:

  * httpx -> proxy=gateway
  * IMAP/TLS sockets -> gateway ke through CONNECT karke tunnel
  * residential proxy -> gateway ke through CONNECT karke *proxy* tak, phir
    us proxy se target tak (chaining). httpx chaining support nahi karta,
    isliye `chain_get()` / `chain_connect()` yahan diye hain.

Agar gateway na mile to sab kuch normal (direct) mode me chalta hai —
isliye ye code laptop pe bhi bina change chalega.

Env / config:
  GATEWAY_URL   e.g. http://127.0.0.1:19995
  (config.yaml -> net.gateway)
"""

from __future__ import annotations

import asyncio
import base64
import imaplib
import os
import re
import socket
import ssl
from urllib.parse import urlparse

DEFAULT_GATEWAY = "http://127.0.0.1:19995"

_state: dict = {"gw": None, "probed": False}


# ------------------------------------------------------------- gateway
def _candidates() -> list[str]:
    out = []
    for key in ("GATEWAY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = (os.getenv(key) or "").strip()
        if v and "://" in v:
            out.append(v)
    out.append(DEFAULT_GATEWAY)
    # env me user:pass ho sakta hai -> gateway ke liye strip karo (wo auth local nahi chahiye)
    clean = []
    for u in out:
        p = urlparse(u)
        if p.hostname in ("127.0.0.1", "localhost") and p.port:
            clean.append(f"http://{p.hostname}:{p.port}")
        else:
            clean.append(u)
    return list(dict.fromkeys(clean))


def _probe(url: str, timeout: float = 1.5) -> bool:
    p = urlparse(url)
    if not p.hostname or not p.port:
        return False
    try:
        s = socket.create_connection((p.hostname, p.port), timeout=timeout)
        s.close()
        return True
    except OSError:
        return False


def gateway() -> str | None:
    """Reachable gateway URL, ya None (= direct internet)."""
    if _state["probed"]:
        return _state["gw"]
    for cand in _candidates():
        if _probe(cand):
            _state["gw"] = cand
            break
    _state["probed"] = True
    return _state["gw"]


def set_gateway(url: str | None) -> None:
    _state["gw"] = url or None
    _state["probed"] = True


def _gw_hostport() -> tuple[str, int] | None:
    gw = gateway()
    if not gw:
        return None
    p = urlparse(gw)
    return (p.hostname or "127.0.0.1", p.port or 8080)


# --------------------------------------------------------------- dial
def dial(host: str, port: int, timeout: float = 25.0,
         direct: bool = False) -> socket.socket:
    """host:port se plain TCP socket — gateway ke through agar zaroori ho.

    direct=True => gateway bypass (localhost upstream ke liye zaroori).
    """
    hp = None if direct or host in ("127.0.0.1", "localhost") else _gw_hostport()
    if not hp:
        return socket.create_connection((host, port), timeout=timeout)

    s = socket.create_connection(hp, timeout=timeout)
    try:
        s.sendall(
            f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode()
        )
        buf = b""
        while not buf.endswith(b"\r\n\r\n"):
            ch = s.recv(1)
            if not ch:
                raise ConnectionError(f"gateway ne {host}:{port} pe connection band kar diya")
            buf += ch
            if len(buf) > 8192:
                raise ConnectionError("gateway response bahut bada")
        status = buf.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 200 " not in status:
            raise ConnectionError(f"gateway CONNECT reject: {status}")
        return s
    except Exception:
        s.close()
        raise


def dial_tls(host: str, port: int = 443, timeout: float = 25.0,
             verify: bool = True) -> ssl.SSLSocket:
    sock = dial(host, port, timeout=timeout)
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        return ctx.wrap_socket(sock, server_hostname=host)
    except Exception:
        sock.close()
        raise


# ------------------------------------------------------------ httpx
def httpx_kwargs(**extra) -> dict:
    """httpx.AsyncClient ke liye kwargs jo gateway respect kare."""
    kw: dict = {"timeout": 45.0}
    gw = gateway()
    if gw:
        kw["proxy"] = gw
    kw.update(extra)
    return kw


def client(**extra):
    """httpx.AsyncClient jo gateway ke through jata hai."""
    import httpx

    return httpx.AsyncClient(**httpx_kwargs(**extra))


# --------------------------------------------------- proxy chaining
def _split_proxy(proxy_url: str) -> dict:
    u = urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
    return {
        "scheme": (u.scheme or "http").lower(),
        "host": u.hostname or "",
        "port": u.port or (443 if (u.scheme or "").lower() == "https" else 8080),
        "user": u.username or "",
        "pass": u.password or "",
    }


def chain_connect(proxy_url: str, host: str, port: int = 443,
                  timeout: float = 30.0, verify: bool = True) -> ssl.SSLSocket:
    """gateway -> residential proxy -> target, TLS-wrapped socket lauta do.

    Proxy tak plaintext CONNECT pehle try karte hain (proxyrise / smartproxy isi
    tarah kaam karte hain, chahe port 443 ho). Agar proxy TLS maangta hai
    (brightdata style) to SSL alert pe automatic TLS retry ho jata hai.
    """
    p = _split_proxy(proxy_url)
    if not p["host"]:
        raise ValueError(f"bad proxy url: {proxy_url[:40]}")

    tls_first = p["scheme"] == "https"
    order = [True, False] if tls_first else [False, True]

    last: Exception | None = None
    for i, tls_proxy in enumerate(order):
        try:
            return _chain_connect_once(p, host, port, timeout, verify, tls_proxy)
        except (ssl.SSLError, ConnectionResetError, ConnectionAbortedError) as e:
            last = e
            if i == 0 and not tls_first:
                continue  # plaintext fail -> TLS se ek baar retry
            raise
    raise last or ConnectionError("proxy connect fail")


def _chain_connect_once(p: dict, host: str, port: int, timeout: float,
                        verify: bool, tls_proxy: bool) -> ssl.SSLSocket:
    sock = dial(p["host"], p["port"], timeout=timeout)
    try:
        if tls_proxy:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock, server_hostname=p["host"])

        auth = ""
        if p["user"]:
            tok = base64.b64encode(f"{p['user']}:{p['pass']}".encode()).decode()
            auth = f"Proxy-Authorization: Basic {tok}\r\n"

        sock.sendall(
            (f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
             f"{auth}User-Agent: curl/8.5.0\r\n\r\n").encode()
        )
        buf = b""
        while not buf.endswith(b"\r\n\r\n"):
            ch = sock.recv(1)
            if not ch:
                raise ConnectionError("proxy ne CONNECT pe connection band kar diya")
            buf += ch
            if len(buf) > 16384:
                raise ConnectionError("proxy response bahut bada")
        status = buf.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 200 " not in status:
            raise ConnectionError(f"proxy CONNECT reject: {status}")

        ctx2 = ssl.create_default_context()
        if not verify:
            ctx2.check_hostname = False
            ctx2.verify_mode = ssl.CERT_NONE
        return ctx2.wrap_socket(sock, server_hostname=host)
    except Exception:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def chain_get(proxy_url: str, url: str, timeout: float = 30.0,
              headers: dict | None = None) -> tuple[int, str]:
    """proxy ke through ek GET — (status, body)."""
    u = urlparse(url)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    sock = chain_connect(proxy_url, host, port, timeout=timeout)
    try:
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        hdrs = {
            "Host": host,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/133.0.0.0 Safari/537.36",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "close",
        }
        hdrs.update(headers or {})
        req = f"GET {path} HTTP/1.1\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        sock.sendall(req.encode())

        raw = b""
        sock.settimeout(timeout)
        while True:
            chunk = sock.recv(8192)
            if not chunk:
                break
            raw += chunk
            if len(raw) > 2_000_000:
                break
        head, _, body = raw.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode(errors="replace")
        m = re.search(r"\s(\d{3})\s", status_line + " ")
        code = int(m.group(1)) if m else 0
        # chunked encoding hatao (simple case)
        if b"transfer-encoding: chunked" in head.lower():
            out, rest = [], body
            while rest:
                ln, _, rest = rest.partition(b"\r\n")
                try:
                    n = int(ln.strip() or b"0", 16)
                except ValueError:
                    break
                if n == 0:
                    break
                out.append(rest[:n])
                rest = rest[n + 2:]
            body = b"".join(out)
        return code, body.decode("utf-8", "replace")
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


async def chain_get_async(proxy_url: str, url: str, timeout: float = 30.0,
                          headers: dict | None = None) -> tuple[int, str]:
    return await asyncio.to_thread(chain_get, proxy_url, url, timeout, headers)


# ------------------------------------------------------------- IMAP
class GatewayIMAP4SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL jo gateway ke through connect karta hai."""

    def _create_socket(self, timeout=None):  # type: ignore[override]
        sock = dial(self.host, self.port, timeout=float(timeout or 30))
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def imap_connect(host: str, port: int = 993, timeout: float = 30.0):
    if _gw_hostport():
        return GatewayIMAP4SSL(host, port, timeout=timeout)
    return imaplib.IMAP4_SSL(host, port, timeout=timeout)


# ------------------------------------------------------------- util
def describe() -> str:
    gw = gateway()
    return f"gateway={gw}" if gw else "direct egress"
