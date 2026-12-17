from __future__ import annotations

import asyncio
import getpass
from pathlib import Path

from .config import Config, prepare_session_db
from .session import BusySQLiteSession


async def login(cfg: Config, use_qr: bool = True) -> None:
    from telethon import TelegramClient

    prepare_session_db(cfg.session_path)
    client = TelegramClient(
        BusySQLiteSession(str(cfg.session_path)), cfg.api_id, cfg.api_hash, use_ipv6=cfg.ipv6
    )
    try:
        await client.connect()
    except (ConnectionError, OSError, asyncio.TimeoutError):
        client = TelegramClient(
            BusySQLiteSession(str(cfg.session_path)), cfg.api_id, cfg.api_hash, use_ipv6=True
        )
        await client.connect()
    try:
        if await client.is_user_authorized():
            print("Вход уже выполнен, сессия активна.")
            return
        if use_qr:
            await _login_qr(client)
        else:
            await _login_phone(client)
        me = await client.get_me()
        username = f"@{me.username}" if me.username else me.first_name
        print(f"Вход выполнен: {username} (id {me.id})")
    finally:
        await client.disconnect()


async def _login_qr(client) -> None:
    from telethon.errors import SessionPasswordNeededError

    print("Telegram → Настройки → Устройства → Подключить устройство")
    print("Наведите камеру на QR-код ниже:\n")
    for attempt in range(6):
        qr = await client.qr_login()
        _print_qr(qr.url)
        try:
            await qr.wait(timeout=60)
            return
        except asyncio.TimeoutError:
            print("QR-код истёк, обновляю…\n")
        except SessionPasswordNeededError:
            await _ask_password(client)
            return
    raise RuntimeError("Не удалось войти по QR-коду. Попробуйте: python -m tgdisk login --phone")


async def _login_phone(client) -> None:
    from telethon.errors import SessionPasswordNeededError

    phone = input("Номер телефона в формате +79001234567: ").strip()
    await client.send_code_request(phone)
    code = input("Код из Telegram: ").strip()
    try:
        await client.sign_in(phone=phone, code=code)
    except SessionPasswordNeededError:
        await _ask_password(client)


async def _ask_password(client) -> None:
    password = getpass.getpass("Пароль двухфакторной аутентификации: ")
    await client.sign_in(password=password)


def _print_qr(url: str) -> None:
    try:
        import qrcode
    except ImportError:
        print(f"Ссылка для входа: {url}")
        return
    code = qrcode.QRCode(border=1)
    code.add_data(url)
    code.make(fit=True)
    code.print_ascii(invert=True)
