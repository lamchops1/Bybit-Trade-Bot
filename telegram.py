import os
import time
import requests
import threading
import subprocess

from bybit_helpers import *

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

BASE_URL = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

pending_close = {}

shutdown_requested = threading.Event()
telegram_thread = None


def send(message, chat_id=None):
    try:
        url = f"{BASE_URL}/sendMessage"

        response = requests.post(url,
                                 json={
                                     "chat_id": chat_id or TELEGRAM_CHAT_ID,
                                     "text": message
                                 },
                                 timeout=(3, 5))

        response.raise_for_status()
        return response.json().get("ok", False)

    except requests.exceptions.RequestException as e:
        print(f"Telegram send error: {e}")
        return False


def restart_bot(chat_id):
    try:
        send("Restarting Bybit Trade Bot...", chat_id)

        subprocess.Popen(
            ["sudo", "-n", "/usr/bin/systemctl", "restart", "bybitbot"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True)

    except Exception as e:
        print(f"Bot restart error: {e}")
        send(f"Failed to restart bot!", chat_id)


def handle_message(bybit_session, message, chat_id):
    command = message.strip().split()[0].lower().split("@")[0]

    if command.startswith("/") and chat_id in pending_close:
        symbol = command[1:].upper()

        if symbol not in pending_close[chat_id]:
            pending_close.pop(chat_id, None)

    if command == "/summary":
        summary = get_live_summary(bybit_session)
        send(f"Your account summary:\n\n{summary}\n\n", chat_id)

    elif command == "/positions":
        positions = get_live_positions(bybit_session)
        send(f"Your positions:\n\n{positions}\n\n", chat_id)

    elif command == "/close":
        positions = get_live_open_positions(bybit_session)
        if not positions:
            pending_close.pop(chat_id, None)
            send("You have no open positions to close.", chat_id)
            return
        pending_close[chat_id] = set(positions)
        close_message = "Current open positions to close:\n\n"

        for position in positions:
            close_message += f"Close {position} - with /{position.lower()}\n\n"

        send(close_message, chat_id)

    elif command == "/online":
        online_check = []
        for thread in ["Server", "Price Tracker", "Position Manager", "Bot"]:
            if thread not in reporter or time.time() - reporter[thread] > 20:
                online_check.append(f"{thread} is OFFLINE! ❌\n\n")
            else:
                online_check.append(f"{thread} is ONLINE ✔️\n\n")
        send("".join(online_check), chat_id)

    elif command == "/restart":
        restart_bot(chat_id)

    elif command.startswith("/") and chat_id in pending_close:
        symbol = command[1:].upper()

        if symbol in pending_close[chat_id]:
            close_live_position(bybit_session, symbol)
            pending_close[chat_id].discard(symbol)

        if not pending_close[chat_id]:
            pending_close.pop(chat_id, None)

    elif command == "/help":
        help_message = ("Available commands:\n\n"
                        "/summary - Get a live account summary\n"
                        "/positions - Get details of your open positions\n"
                        "/close - Manually close a position\n"
                        "/online - Check if your bot is online\n"
                        "/restart - Restart the trading bot")

        send(help_message, chat_id)

    else:
        send("Unknown command. Type /help to see available commands.", chat_id)


def register_commands():
    commands = [
        {
            "command": "summary",
            "description": "Summary of your account"
        },
        {
            "command": "positions",
            "description": "Status of your positions"
        },
        {
            "command": "close",
            "description": "Manually close a position"
        },
        {
            "command": "online",
            "description": "Check if tradebot is online"
        },
        {
            "command": "restart",
            "description": "Restart the tradebot"
        },
        {
            "command": "help",
            "description": "Show available commands"
        },
    ]

    try:
        response = requests.post(f"{BASE_URL}/setMyCommands",
                                 json={"commands": commands},
                                 timeout=(3, 5))

        response.raise_for_status()

    except requests.exceptions.RequestException as e:
        print(f"Command registration error: {e}")


def start(bybit_session):
    global telegram_thread
    shutdown_requested.clear()

    telegram_thread = threading.Thread(target=telegram_server,
                                       args=(bybit_session, ),
                                       name="TelegramServer",
                                       daemon=True)
    telegram_thread.start()
    print("Telegram server started")


def telegram_server(bybit_session):
    offset = None
    register_commands()
    while not shutdown_requested.is_set():
        try:
            response = requests.get(f"{BASE_URL}/getUpdates",
                                    params={
                                        "offset": offset,
                                        "timeout": 5
                                    },
                                    timeout=(5, 10))

            response.raise_for_status()
            updates = response.json().get("result", [])

            for update in updates:

                if shutdown_requested.is_set():
                    break

                offset = update["update_id"] + 1
                message = update.get("message", {})
                text = message.get("text")
                chat_id = message.get("chat", {}).get("id")

                if text and chat_id and text.startswith("/"):
                    handle_message(bybit_session, text, chat_id)

        except requests.exceptions.RequestException as e:
            print(f"Telegram polling error: {e}")
            shutdown_requested.wait(5)


def stop():
    global telegram_thread
    shutdown_requested.set()
    telegram_thread.join(timeout=10)
    print("Telegram server successfully shutdown")
    telegram_thread = None
