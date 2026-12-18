"""chain_proxy.py — local HTTP proxy jo upstream residential proxy ko chain karta hai.

Problem: is environment me direct TCP egress nahi hai — sirf ek local gateway
(HTTP CONNECT) available hai. Chromium ek hi proxy set kar sakta hai, isliye
chain karna possible nahi hota:

    Chromium --> 127.0.0.1:PORT [ye file] --> gateway --> residential proxy --> site

Chromium ko bas local proxy dikhta hai; asli IP residential proxy ka hota hai.

Usage:
    from muse.chain_proxy import start
    url, stop = await start("http://user:pass@proxy-provider.example.com:443")
    ... browser proxy = url ...
    await stop()
"""

from __future__ import annotations

import asyncio
import base64
from urllib.parse import urlparse

from . import logger, net

log = logger.get("chain")


def _split(proxy_url: str) -> dict:
    u = urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
    return {
        "scheme": (u.scheme or "http").lower(),
        "host": u.hostname or "",
        "port": u.port or (443 if (u.scheme or "").lower() == "https" else 8080),
        "auth": (base64.b64encode(f"{u.username}:{u.password}".encode()).decode()
                 if u.username else ""),
    }


async def _open_upstream(up: dict) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Gateway ke through upstream proxy tak TCP (TLS agar port 443)."""
    import ssl

    loop = asyncio.get_running_loop()
    sock = await loop.run_in_executor(
        None, lambda: net.dial(up["host"], up["port"], timeout=30,
                                direct=(up["host"] in ("127.0.0.1", "localhost"))))
    # proyxrise 443 pe plaintext CONNECT bolta hai -> enc sirf scheme se
    if up["scheme"] == "https":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        sock = await loop.run_in_executor(
            None, lambda: ctx.wrap_socket(sock, server_hostname=up["host"]))
    sock.setblocking(False)
    return await asyncio.open_connection(sock=sock)


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            dst.write(chunk)
            await dst.drain()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            if dst.can_write_eof():
                dst.write_eof()
        except Exception:  # noqa: BLE001
            pass


def _make_handler(up: dict):
    async def _connect_retry(up, host, port, up_r, up_w, attempts=3):
        req = (f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n")
        if up["auth"]:
            req += f"Proxy-Authorization: Basic {up['auth']}\r\n"
        req += "\r\n"
        status = ""
        for i in range(attempts):
            try:
                up_w.write(req.encode())
                await up_w.drain()
                resp = await asyncio.wait_for(up_r.readuntil(b"\r\n\r\n"), timeout=40)
                status = resp.split(b"\r\n", 1)[0].decode(errors="replace")
                if " 200 " in status:
                    return resp, status, up_r, up_w
            except Exception as e:  # noqa: BLE001
                log.debug("connect try %s fail: %s", i + 1, e)
            if i < attempts - 1:
                for w in (up_w,):
                    try:
                        w.close()
                    except Exception:  # noqa: BLE001
                        pass
                await asyncio.sleep(0.4 * (i + 1))
                up_r, up_w = await _open_upstream(up)
        return resp, status, up_r, up_w

    async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        up_w = None
        try:
            head = await asyncio.wait_for(cr.readuntil(b"\r\n\r\n"), timeout=30)
            first = head.split(b"\r\n", 1)[0].decode(errors="replace")
            parts = first.split()
            if len(parts) < 2:
                cw.close()
                return
            method, target = parts[0], parts[1]

            up_r, up_w = await _open_upstream(up)

            if method.upper() == "CONNECT":
                host, _, port = target.partition(":")
                port = port or "443"
                # upstream kabhi kabhi 502 deta hai (session concurrency) ->
                # 2 baar retry, chhoti backoff ke saath
                resp, status, up_r, up_w = await _connect_retry(
                    up, host, port, up_r, up_w, attempts=3)
                if " 200 " not in status:
                    cw.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    await cw.drain()
                    log.warning("upstream reject: %s", status)
                    return
                cw.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await cw.drain()
            else:
                # plain HTTP: absolute-URI request upstream proxy ko as-is bhejo
                lines = head.split(b"\r\n")
                hdrs = [ln for ln in lines[1:] if ln
                        and not ln.lower().startswith(b"proxy-authorization:")]
                if up["auth"]:
                    hdrs.insert(0, f"Proxy-Authorization: Basic {up['auth']}".encode())
                up_w.write(lines[0] + b"\r\n" + b"\r\n".join(hdrs) + b"\r\n\r\n")
                await up_w.drain()

            await asyncio.gather(_pipe(cr, up_w), _pipe(up_r, cw))
        except Exception as e:  # noqa: BLE001
            log.debug("chain conn error: %s", e)
        finally:
            for w in (cw, up_w):
                try:
                    if w:
                        w.close()
                except Exception:  # noqa: BLE001
                    pass

    return handle


async def start(upstream_url: str, port: int = 0) -> tuple[str, callable]:
    """Local chaining proxy chalu karo. (proxy_url, stop_fn) lauta do."""
    up = _split(upstream_url)
    if not up["host"]:
        raise ValueError("upstream proxy url galat hai")

    server = await asyncio.start_server(_make_handler(up), "127.0.0.1", port)
    actual = server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{actual}"
    log.info("chain proxy %s -> %s:%s", url, up["host"], up["port"])

    async def stop() -> None:
        server.close()
        try:
            await server.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    return url, stop
