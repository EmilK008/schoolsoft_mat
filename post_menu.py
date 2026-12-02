"""Posts this week's SchoolSoft lunch menu to one or more Discord webhooks.

Runs once and exits, so Windows Task Scheduler can start it on a schedule.
Each webhook gets the menu at most once per week: state.json remembers which
webhooks have been posted to, so if one fails, the next run retries only that one.

    .venv\\Scripts\\python post_menu.py           post to every webhook that hasn't got this week's menu yet
    .venv\\Scripts\\python post_menu.py --test    only print what would be posted
    .venv\\Scripts\\python post_menu.py --force   post to all webhooks, even ones already posted to this week
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

import schoolsoft

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"
LOG_FILE = HERE / "post_menu.log"
TZ = ZoneInfo("Europe/Stockholm")
ORANGE = 0xE67E22
WEBHOOK_ID_RE = re.compile(r"/api/webhooks/(\d+)/")

log = logging.getLogger("matsedel")


def webhook_urls() -> list[str]:
    """DISCORD_WEBHOOK_URL may hold several URLs, separated by commas,
    spaces or new lines."""
    raw = os.getenv("DISCORD_WEBHOOK_URL", "")
    urls = [u.strip() for u in re.split(r"[,\s]+", raw) if u.strip()]
    return list(dict.fromkeys(urls))  # drop duplicates, keep order


def webhook_key(url: str) -> str:
    """A stable name for a webhook that doesn't contain its secret token:
    the webhook's id from the URL."""
    m = WEBHOOK_ID_RE.search(url)
    return m.group(1) if m else hashlib.sha256(url.encode()).hexdigest()[:16]


def load_state(week_key: str, urls: list[str]) -> set[str]:
    """Keys of the webhooks that already got this week's menu."""
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()
    if state.get("week") == week_key:
        return set(state.get("posted_to", []))
    # Older single-webhook state.json: that week went to the first webhook.
    if state.get("posted_week") == week_key and urls:
        return {webhook_key(urls[0])}
    return set()


def save_state(week_key: str, posted_to: set[str]) -> None:
    STATE_FILE.write_text(
        json.dumps({"week": week_key, "posted_to": sorted(posted_to)}, indent=2), encoding="utf-8"
    )


def build_payload(menu: schoolsoft.Menu, week: int) -> dict:
    embed: dict = {
        "title": f"🍽️ Matsedel vecka {menu.week or week}",
        "color": ORANGE,
        "footer": {"text": f"Från SchoolSoft · {menu.title}"},
    }
    if menu.days:
        embed["fields"] = [
            {"name": day, "value": ("\n".join(f"• {d}" for d in dishes) or "—")[:1024], "inline": False}
            for day, dishes in menu.days.items()
        ]
    else:  # couldn't split it by day: show the post as it is
        embed["description"] = menu.raw_text[:4000] or "(tomt inlägg)"
    return {"username": "Matsedel", "embeds": [embed]}


def send_webhook(url: str, payload: dict) -> None:
    for _ in range(3):
        r = requests.post(url, json=payload, timeout=30)
        if r.status_code == 429:  # rate limited: wait as long as Discord asks, then retry
            try:
                wait = float(r.json().get("retry_after", 2))
            except ValueError:
                wait = 2.0
            time.sleep(min(wait, 30))
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"Discord rejected the post ({r.status_code}): {r.text[:300]}")
        return
    raise RuntimeError("Discord kept rate-limiting the post")


def run(test: bool = False, force: bool = False, now: datetime | None = None) -> int:
    now = now or datetime.now(TZ)
    year, week, _ = now.isocalendar()
    week_key = f"{year}-{week}"

    urls = webhook_urls()
    if not urls and not test:
        raise SystemExit("Set DISCORD_WEBHOOK_URL in .env (see .env.example)")

    posted_to = set() if force else load_state(week_key, urls)
    todo = [u for u in urls if webhook_key(u) not in posted_to]
    if not todo and not test:
        log.info("Week %s is already posted to all %d webhook(s); nothing to do", week, len(urls))
        return 0

    menu = schoolsoft.from_env().get_current_menu(now.date())
    if menu is None:
        log.info("The menu for week %s isn't on SchoolSoft yet", week)
        return 1 if test else 0

    payload = build_payload(menu, week)
    if test:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print(f"\n(--test: nothing was posted. Would post to {len(todo)} of {len(urls)} webhook(s).)")
        return 0

    failed = 0
    for url in todo:
        key = webhook_key(url)
        try:
            send_webhook(url, payload)
        except Exception as e:
            failed += 1
            log.error("Webhook %s: %s", key, e)
            continue
        posted_to.add(key)
        save_state(week_key, posted_to)  # save after each one, so a crash never causes a double post
        log.info("Webhook %s: posted %s", key, menu.title)

    if failed:
        log.error("%d of %d webhook(s) failed; the next run will retry them", failed, len(todo))
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--test", action="store_true", help="print the message instead of posting it")
    parser.add_argument("--force", action="store_true", help="post to all webhooks, even ones already posted to this week")
    args = parser.parse_args()

    handlers: list[logging.Handler] = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
    if sys.stdout is not None:  # pythonw.exe (used by the scheduled task) has no console
        sys.stdout.reconfigure(encoding="utf-8")
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)

    load_dotenv(HERE / ".env")
    try:
        sys.exit(run(test=args.test, force=args.force))
    except SystemExit as e:
        if isinstance(e.code, str):  # a config error message: make sure it reaches the log
            log.error(e.code)
            sys.exit(1)
        raise
    except Exception:
        log.exception("Failed to post the menu")
        sys.exit(1)


if __name__ == "__main__":
    main()
