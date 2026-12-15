# language: Python 3, file: ig_fast_spam.py, target: any OS / Termux, depends: instagrapi>=2.0
# spams an Instagram group DM thread as fast as IG allows — multi-worker, rate-limit aware.
# config via env vars OR CLI args. session persisted to ig_session.json (or SESSION_B64 env).

import base64
import json
import os
import sys
import threading
import time

from instagrapi import Client
from instagrapi.exceptions import (
    ChallengeRequired,
    ClientError,
    DirectThreadNotFound,
    LoginRequired,
    PleaseWaitFewMinutes,
)

# ---------- config (env vars; CLI overrides) ----------
USERNAME     = os.environ.get("IG_USERNAME", "")
PASSWORD     = os.environ.get("IG_PASSWORD", "")
THREAD_ID    = os.environ.get("THREAD_ID", "")        # thread id OR group-name substring
MESSAGE      = os.environ.get("MESSAGE", "")
WORKERS      = int(os.environ.get("WORKERS", "5"))     # parallel senders
INTERVAL     = float(os.environ.get("INTERVAL", "0.2"))  # per-worker delay (sec)
COUNT        = int(os.environ.get("COUNT", "0"))       # 0 = infinite
SESSION_B64  = os.environ.get("SESSION_B64", "")       # optional base64 session (free-tier)
SESSION_FILE = "ig_session.json"

stop_event = threading.Event()
sent_lock = threading.Lock()
sent_total = 0


def apply_cli():
    global USERNAME, PASSWORD, THREAD_ID, MESSAGE, WORKERS, INTERVAL, COUNT
    if len(sys.argv) >= 5:
        USERNAME, PASSWORD, THREAD_ID, MESSAGE = sys.argv[1:5]
        if len(sys.argv) >= 6:
            WORKERS = int(sys.argv[5])
        if len(sys.argv) >= 7:
            INTERVAL = float(sys.argv[6])
        if len(sys.argv) >= 8:
            COUNT = int(sys.argv[7])


def load_session(cl: Client) -> bool:
    if SESSION_B64:
        try:
            cl.set_settings(json.loads(base64.b64decode(SESSION_B64).decode("utf-8")))
            print("[*] session loaded from SESSION_B64")
            return True
        except Exception as e:
            print(f"[!] SESSION_B64 failed: {e}")
    if os.path.exists(SESSION_FILE):
        try:
            cl.load_settings(SESSION_FILE)
            print("[*] session loaded from ig_session.json")
            return True
        except Exception as e:
            print(f"[!] session file failed: {e}")
    return False


def save_session(cl: Client):
    try:
        cl.dump_settings(SESSION_FILE)
    except Exception as e:
        print(f"[!] session save failed: {e}")


def login(cl: Client) -> bool:
    try:
        cl.login(USERNAME, PASSWORD)
        print(f"[*] logged in as @{USERNAME}")
        return True
    except ChallengeRequired:
        print("[x] challenge required — approve in IG app, then re-run")
        return False
    except Exception as e:
        print(f"[x] login failed: {e}")
        return False


def find_thread_id(cl: Client, ref: str) -> str:
    if ref.lstrip("-").isdigit():
        return ref
    for t in cl.direct_threads(amount=30):
        title = getattr(t, "thread_title", "") or ""
        if ref.lower() in title.lower():
            print(f"[*] matched thread '{title}' -> {t.id}")
            return t.id
    raise DirectThreadNotFound(f"no thread matched '{ref}'")


def worker(cl: Client, thread_id: str, wid: int):
    global sent_total
    local = 0
    while not stop_event.is_set():
        if COUNT and sent_total >= COUNT:
            stop_event.set()
            break
        try:
            cl.direct_send(MESSAGE, thread_ids=[thread_id])
            local += 1
            with sent_lock:
                sent_total += 1
                n = sent_total
            print(f"[+] w{wid} sent #{n}")
        except PleaseWaitFewMinutes:
            print(f"[!] w{wid} rate-limited, sleeping 30s")
            time.sleep(30)
            continue
        except DirectThreadNotFound:
            print(f"[x] w{wid} thread gone")
            stop_event.set()
            break
        except (LoginRequired, ClientError) as e:
            print(f"[x] w{wid} send failed: {e}")
        time.sleep(INTERVAL)
    print(f"[*] w{wid} done, local sent: {local}")


def main():
    apply_cli()
    if not USERNAME or not PASSWORD or not THREAD_ID or not MESSAGE:
        print("usage: python ig_fast_spam.py <user> <pass> <thread> <msg> [workers] [interval] [count]")
        print("or set env: IG_USERNAME IG_PASSWORD THREAD_ID MESSAGE WORKERS INTERVAL COUNT")
        return

    primary = Client()
    loaded = load_session(primary)
    if not login(primary, USERNAME, PASSWORD):
        return
    if not loaded:
        save_session(primary)

    try:
        thread_id = find_thread_id(primary, THREAD_ID)
    except Exception as e:
        print(f"[x] {e}")
        return

    rate = WORKERS / INTERVAL if INTERVAL > 0 else WORKERS
    print(f"[*] thread {thread_id} | workers: {WORKERS} | interval: {INTERVAL}s | ~{rate:.1f} msg/sec")

    settings = primary.get_settings()
    clients = [primary]
    for _ in range(WORKERS - 1):
        c = Client()
        c.set_settings(settings)
        clients.append(c)

    threads = []
    for i, c in enumerate(clients):
        t = threading.Thread(target=worker, args=(c, thread_id, i), daemon=True)
        t.start()
        threads.append(t)

    try:
        while any(t.is_alive() for t in threads):
            time.sleep(1)
    except KeyboardInterrupt:
        print("[!] Ctrl-C — stopping")
        stop_event.set()

    for t in threads:
        t.join(timeout=3)

    save_session(primary)
    print(f"[*] done. total sent: {sent_total}")


if __name__ == "__main__":
    main()
