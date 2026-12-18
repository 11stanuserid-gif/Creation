"""bot.py — Telegram bot (admin panel + user panel).

Admin ke paas: status, run start/stop, accounts zip, settings panel link,
user-panel ON/OFF, connection tests.
Users ke paas (jab admin ON kare): order request bhejna -> admin ko aata hai.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import zipfile

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

from . import db, runner, settings

log = logging.getLogger("bot")


class Ask(StatesGroup):
    run_count = State()
    user_order = State()
    broadcast = State()


def _is_admin(uid: int | None) -> bool:
    return uid is not None and settings.is_admin(uid)


def admin_kb() -> InlineKeyboardMarkup:
    up = "ON" if settings.get_bool("user_panel_enabled") else "OFF"
    kb = [
        [InlineKeyboardButton(text="📊 Status", callback_data="a:status"),
         InlineKeyboardButton(text="📁 Accounts", callback_data="a:accounts")],
        [InlineKeyboardButton(text="▶️ Run", callback_data="a:run"),
         InlineKeyboardButton(text="⏹ Stop", callback_data="a:stop")],
        [InlineKeyboardButton(text="🧪 Test all", callback_data="a:test"),
         InlineKeyboardButton(text=f"👥 User panel: {up}", callback_data="a:toggle")],
        [InlineKeyboardButton(text="⚙️ Open web panel", url=panel_url() or "https://t.me")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=kb)


def user_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 New account request", callback_data="u:order")],
        [InlineKeyboardButton(text="ℹ️ Help", callback_data="u:help")],
    ])


def panel_url() -> str:
    u = settings.get("public_url").strip().rstrip("/")
    return f"{u}" if u else ""


def admin_home_text() -> str:
    st = runner.status()
    s = db.stats()
    up = "ON" if settings.get_bool("user_panel_enabled") else "OFF"
    return (
        f"🤖 <b>{settings.get('brand_name')}</b> — Admin Panel\n\n"
        f"👤 Accounts: <b>{s['total']}</b> (active {s['active']})\n"
        f"⚡ Run: <b>{st['status']}</b> · #{st['run_id'] or '-'} · "
        f"{st['ok']} OK / {st['failed']} fail / {st['total']} total\n"
        f"👥 User panel: <b>{up}</b>\n"
        f"🔌 CDP: {'set' if settings.get('cdp_url') else 'local'} · "
        f"Proxy: {len([x for x in settings.get('proxy_list').splitlines() if x.strip()])}\n"
    )


def user_home_text() -> str:
    if not settings.get_bool("user_panel_enabled"):
        return "⛔️ Service abhi band hai. Thodi der baad try karo."
    return (f"👋 Welcome to <b>{settings.get('brand_name')}</b>\n\n"
            "Yahan se naya account request kar sakte ho. "
            "Request admin ke paas jayegi, approve hone par account mil jayega.")


def register(dp: Dispatcher) -> None:

    @dp.message(Command("start"))
    async def cmd_start(m: Message, state: FSMContext):
        await state.clear()
        if _is_admin(m.from_user.id):
            await m.answer(admin_home_text(), reply_markup=admin_kb(),
                           parse_mode=ParseMode.HTML)
        else:
            await m.answer(user_home_text(), reply_markup=user_kb(),
                           parse_mode=ParseMode.HTML)

    @dp.message(Command("admin"))
    async def cmd_admin(m: Message, state: FSMContext):
        if not _is_admin(m.from_user.id):
            await m.answer("Ye command sirf admin ke liye hai.")
            return
        await state.clear()
        await m.answer(admin_home_text(), reply_markup=admin_kb(),
                       parse_mode=ParseMode.HTML)

    @dp.message(Command("status"))
    async def cmd_status(m: Message):
        if not _is_admin(m.from_user.id):
            return
        await m.answer(admin_home_text(), parse_mode=ParseMode.HTML)

    @dp.message(Command("id"))
    async def cmd_id(m: Message):
        await m.answer(f"Your Telegram ID: <code>{m.from_user.id}</code>",
                       parse_mode=ParseMode.HTML)

    # ------------------------------------------------------------ callbacks
    @dp.callback_query(F.data == "a:status")
    async def cb_status(c: CallbackQuery):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        await c.message.edit_text(admin_home_text(), reply_markup=admin_kb(),
                                  parse_mode=ParseMode.HTML)
        await c.answer()

    @dp.callback_query(F.data == "a:accounts")
    async def cb_accounts(c: CallbackQuery):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        accs = db.list_accounts(20)
        if not accs:
            await c.answer("Abhi koi account nahi bana.", show_alert=True)
            return
        lines = [f"📁 <b>Last {len(accs)} accounts</b>\n"]
        for a in accs:
            mark = "✅" if a["status"] == "active" else "⚠️"
            lines.append(f"{mark} <code>{a['email'] or '-'}</code>")
        await c.message.answer("\n".join(lines), parse_mode=ParseMode.HTML)
        await c.answer()

    @dp.callback_query(F.data == "a:run")
    async def cb_run(c: CallbackQuery, state: FSMContext):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        await state.set_state(Ask.run_count)
        await c.message.answer(
            f"Kitne accounts banane hain? Number bhejo (1–200). "
            f"Default: {settings.get_int('run_total', 10)}")
        await c.answer()

    @dp.message(Ask.run_count)
    async def got_run_count(m: Message, state: FSMContext):
        if not _is_admin(m.from_user.id):
            return
        await state.clear()
        try:
            n = max(1, min(200, int(m.text.strip())))
        except Exception:  # noqa: BLE001
            await m.answer("Number daalo, jaise 5")
            return
        ok, msg = runner.start(n)
        await m.answer(("✅ " if ok else "⚠️ ") + msg)

    @dp.callback_query(F.data == "a:stop")
    async def cb_stop(c: CallbackQuery):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        await c.message.answer(runner.stop(force=True))
        await c.answer()

    @dp.callback_query(F.data == "a:toggle")
    async def cb_toggle(c: CallbackQuery):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        new = "0" if settings.get_bool("user_panel_enabled") else "1"
        db.sset("user_panel_enabled", new)
        db.event("info", "bot", f"user panel → {'ON' if new == '1' else 'OFF'}")
        await c.message.edit_text(admin_home_text(), reply_markup=admin_kb(),
                                  parse_mode=ParseMode.HTML)
        await c.answer(f"User panel {'ON' if new == '1' else 'OFF'}")

    @dp.callback_query(F.data == "a:test")
    async def cb_test(c: CallbackQuery):
        if not _is_admin(c.from_user.id):
            await c.answer("Admin only", show_alert=True)
            return
        await c.answer("Testing...")
        await c.message.answer("🧪 Tests chalu...")
        from . import panel as _panel

        res = []
        try:
            res.append("Proxy: " + (await _panel._proxy_test()))
        except Exception as e:  # noqa: BLE001
            res.append(f"Proxy: FAIL {e}")
        for name, fn in (("Captcha", _panel._captcha_test),
                         ("IMAP", _panel._mail_test),
                         ("CDP", _panel._cdp_test),
                         ("Target", _panel._target_test)):
            try:
                res.append(f"{name}: {await asyncio.to_thread(fn)}")
            except Exception as e:  # noqa: BLE001
                res.append(f"{name}: FAIL {e}")
        await c.message.answer("<b>Test results</b>\n<pre>" +
                               "\n".join(r.replace("<", "&lt;") for r in res) + "</pre>",
                               parse_mode=ParseMode.HTML)

    # --------------------------------------------------------------- users
    @dp.callback_query(F.data == "u:order")
    async def cb_order(c: CallbackQuery, state: FSMContext):
        if not settings.get_bool("user_panel_enabled"):
            await c.answer("Service band hai", show_alert=True)
            return
        await state.set_state(Ask.user_order)
        await c.message.answer("Kitne accounts chahiye? Number bhejo (1–20)")
        await c.answer()

    @dp.message(Ask.user_order)
    async def got_order(m: Message, state: FSMContext):
        await state.clear()
        try:
            n = max(1, min(20, int(m.text.strip())))
        except Exception:  # noqa: BLE001
            await m.answer("Number daalo, jaise 2")
            return
        db.event("info", "order", f"user {m.from_user.id} (@{m.from_user.username or '-'}) "
                                  f"requested {n} accounts")
        await m.answer(f"✅ Request bhej di ({n} accounts). Admin approve karega.")
        notify = (f"🔔 <b>New request</b>\nUser: <code>{m.from_user.id}</code> "
                  f"(@{m.from_user.username or '-'})\nCount: <b>{n}</b>")
        for aid in settings.admin_id_list():
            try:
                await m.bot.send_message(aid, notify, parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                pass

    @dp.callback_query(F.data == "u:help")
    async def cb_help(c: CallbackQuery):
        await c.message.answer(user_home_text(), parse_mode=ParseMode.HTML)
        await c.answer()


def make_bot(token: str) -> tuple[Bot, Dispatcher]:
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    register(dp)
    return bot, dp


async def run_polling(stop_event: asyncio.Event) -> None:
    """Bot ko chalao; token badal jaye to khud restart ho jayega."""
    current_token = ""
    bot: Bot | None = None
    dp: Dispatcher | None = None
    task: asyncio.Task | None = None

    while not stop_event.is_set():
        # watchdog: polling task mar gaya (network blip / bad token) to dobara uthao
        if task is not None and task.done() and current_token:
            err = ""
            try:
                exc = task.exception()
                err = f"{type(exc).__name__}: {exc}" if exc else "stopped"
            except Exception as e:  # noqa: BLE001
                err = str(e)
            log.error("bot polling died (%s) — 15s baad retry", err)
            db.event("warn", "bot", f"polling died: {err}"[:300])
            if bot:
                try:
                    await bot.session.close()
                except Exception:  # noqa: BLE001
                    pass
            current_token = ""
            task = None
            await asyncio.sleep(15)

        token = settings.get("bot_token").strip()
        if token and token != current_token:
            # restart with new token
            if task:
                task.cancel()
                try:
                    await task
                except Exception:  # noqa: BLE001
                    pass
            if bot:
                try:
                    await bot.session.close()
                except Exception:  # noqa: BLE001
                    pass
            current_token = token
            try:
                bot, dp = make_bot(token)
                task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
                log.info("bot polling started")
                db.event("info", "bot", "bot polling started")
            except Exception as e:  # noqa: BLE001
                log.error("bot start fail: %s", e)
                current_token = ""
        await asyncio.sleep(5)
