"""Logs in to SchoolSoft (via AcadeMedia's GrandID login) and reads the weekly
lunch menu ("Matsedel v.XX") from the news tab.

Run this file directly to test the login and parsing without Discord:
    .venv\\Scripts\\python schoolsoft.py
"""

from __future__ import annotations

import codecs
import os
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
DAYS = ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag", "Lördag", "Söndag"]
DAY_RE = re.compile(r"^\s*(" + "|".join(DAYS) + r")\b\s*:?\s*(.*)$", re.IGNORECASE)
MENU_TITLE_RE = re.compile(r"matsedel|lunchmeny|meny\s+v", re.IGNORECASE)
WEEK_RE = re.compile(r"\bv(?:ecka|\.)?\s*(\d{1,2})\b", re.IGNORECASE)


class SchoolSoftError(Exception):
    pass


class LoginError(SchoolSoftError):
    pass


@dataclass
class Menu:
    news_id: str
    title: str
    week: int | None
    days: dict[str, list[str]] = field(default_factory=dict)  # "Måndag" -> dishes
    raw_text: str = ""
    published: str = ""


class SchoolSoft:
    def __init__(self, school: str, username: str, password: str):
        self.base = f"https://sms.schoolsoft.se/{school}"
        self.username = username
        self.password = password
        self.session: requests.Session | None = None

    # ---------- login ----------

    def login(self) -> None:
        s = requests.Session()
        s.headers["User-Agent"] = USER_AGENT

        # 1. SchoolSoft sends us to the AcadeMedia (GrandID) login form.
        r = s.get(f"{self.base}/samlLogin.jsp", timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.content, "html.parser")
        pw_input = soup.find("input", {"name": "password"})
        if pw_input is None:
            raise LoginError(f"Could not find the AcadeMedia login form (ended up at {r.url})")
        form = pw_input.find_parent("form")
        data = _form_fields(form)
        data["username"] = self.username
        data["password"] = self.password

        # 2. Submit username + password.
        r = s.post(urljoin(r.url, form.get("action") or r.url), data=data, timeout=30)
        r.raise_for_status()

        # 3. GrandID answers with auto-submitting SAML forms that bring us back
        #    to SchoolSoft. A browser submits them with JavaScript; we do it here.
        for _ in range(6):
            soup = BeautifulSoup(r.content, "html.parser")
            if soup.find("input", {"name": "password"}):
                raise LoginError("AcadeMedia rejected the username or password")
            saml_form = None
            for f in soup.find_all("form"):
                if f.find("input", {"name": re.compile(r"^SAML(Response|Request)$")}):
                    saml_form = f
                    break
            if saml_form is None:
                break
            action = urljoin(r.url, saml_form.get("action") or r.url)
            r = s.post(action, data=_form_fields(saml_form), timeout=30)
            r.raise_for_status()

        self.session = s
        # 4. Make sure we really are logged in.
        self._get_news_page()

    # ---------- news / menu ----------

    def _get_news_page(self) -> BeautifulSoup:
        if self.session is None:
            self.login()
        r = self.session.get(f"{self.base}/jsp/student/right_student_news.jsp?type=1", timeout=30)
        r.raise_for_status()
        if _looks_logged_out(r):
            self.session = None
            raise LoginError(f"Not logged in to SchoolSoft after login (ended up at {r.url})")
        return BeautifulSoup(decode_page(r.content), "html.parser")

    def get_menus(self) -> list[Menu]:
        """All lunch-menu posts currently in the news tab, newest first.

        Logs in automatically if there's no session yet, and logs in again
        once if an existing session has expired."""
        had_session = self.session is not None
        try:
            soup = self._get_news_page()
        except LoginError:
            if not had_session:
                # A fresh login just failed (e.g. wrong password). Don't retry:
                # repeated failed logins can get the AcadeMedia account locked.
                raise
            self.login()
            soup = self._get_news_page()
        return parse_menus(soup)

    def get_current_menu(self, today: date | None = None) -> Menu | None:
        """The menu for this ISO week, or None if it isn't posted yet.

        If none of the menu posts has a week number in its title, the newest
        menu post is returned instead.
        """
        today = today or date.today()
        week = today.isocalendar().week
        menus = self.get_menus()
        for m in menus:
            if m.week == week:
                return m
        if menus and all(m.week is None for m in menus):
            return menus[0]
        return None


# ---------- parsing (kept separate so it can be tested without logging in) ----------

def parse_menus(soup: BeautifulSoup) -> list[Menu]:
    menus = []
    for group in soup.select("div.accordion-group"):
        # The id looks like "accordion-group149829" or "accordion-groupacc-item-149829"
        # depending on how SchoolSoft renders the page; keep only the number.
        id_match = re.search(r"(\d+)$", group.get("id") or "")
        news_id = id_match.group(1) if id_match else (group.get("id") or "")
        title = _title(group)
        if not MENU_TITLE_RE.search(title):
            continue
        week_match = WEEK_RE.search(title)
        body = group.select_one(".accordion_inner_left")
        lines = _body_lines(body) if body else []
        date_el = group.select_one(".accordion-heading-date-wide, .accordion-heading-date")
        menus.append(
            Menu(
                news_id=news_id,
                title=title,
                week=int(week_match.group(1)) if week_match else None,
                days=_group_by_day(lines),
                raw_text="\n".join(lines),
                published=date_el.get_text(strip=True) if date_el else "",
            )
        )
    return menus


def _title(group) -> str:
    heading = group.select_one(".accordion-heading") or group
    name = heading.select_one("span[id^=name]")
    if name and name.get_text(strip=True):
        return name.get_text(" ", strip=True)
    left = heading.select_one(".accordion-heading-left")
    if left is None:
        return ""
    left = BeautifulSoup(str(left), "html.parser")  # copy, so we can edit it
    for preview in left.select(".preview-block"):  # the "Måndag: Kyckling..." teaser
        preview.decompose()
    return left.get_text(" ", strip=True)


def _body_lines(body) -> list[str]:
    body = BeautifulSoup(str(body), "html.parser")  # copy, so we can edit it
    for junk in body.select("form, .printicon, script, style"):
        junk.decompose()
    for br in body.find_all("br"):
        br.replace_with("\n")
    lines = []
    for block in body.find_all(["p", "li", "h1", "h2", "h3", "h4", "div"]):
        if block.find(["p", "li", "div"]):  # only leaf blocks, to avoid duplicates
            continue
        for line in block.get_text().split("\n"):
            line = line.replace("\xa0", " ").strip()
            if line:
                lines.append(line)
    return lines


def _group_by_day(lines: list[str]) -> dict[str, list[str]]:
    days: dict[str, list[str]] = {}
    current = None
    for line in lines:
        m = DAY_RE.match(line)
        if m:
            current = m.group(1).capitalize()
            days.setdefault(current, [])
            rest = m.group(2).strip()
            if rest:
                days[current].append(rest)
        elif current:
            days[current].append(line)
    return days


def _form_fields(form) -> dict[str, str]:
    return {
        i["name"]: i.get("value", "")
        for i in form.find_all("input")
        if i.get("name") and i.get("type", "text") not in ("submit", "button", "image")
    }


def _looks_logged_out(r: requests.Response) -> bool:
    # Logged-out requests get redirected to a tiny page that bounces to Login.jsp.
    # (Don't just search the page for "Login.jsp": logged-in pages mention it too.)
    return "redirect_login" in r.url or "Login.jsp" in r.url or b"ERR_Not_Logged_In" in r.content


def _latin1_fallback(err: UnicodeDecodeError):
    return err.object[err.start:err.end].decode("latin-1"), err.end


codecs.register_error("latin1_fallback", _latin1_fallback)


def decode_page(content: bytes) -> str:
    """SchoolSoft says ISO-8859-1 but mixes encodings: post bodies are UTF-8,
    while titles and labels are Latin-1. Decode as UTF-8 and fall back to
    Latin-1 for the bytes that aren't valid UTF-8, so å/ä/ö survive in both."""
    return content.decode("utf-8", errors="latin1_fallback")


def from_env() -> SchoolSoft:
    from pathlib import Path

    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().with_name(".env"))
    missing = [k for k in ("SCHOOLSOFT_USERNAME", "SCHOOLSOFT_PASSWORD") if not os.getenv(k)]
    if missing:
        raise SystemExit(f"Missing in .env: {', '.join(missing)}")
    return SchoolSoft(
        school=os.getenv("SCHOOLSOFT_SCHOOL", "nti"),
        username=os.environ["SCHOOLSOFT_USERNAME"],
        password=os.environ["SCHOOLSOFT_PASSWORD"],
    )


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    ss = from_env()
    print("Logging in...")
    ss.login()
    print("Logged in. Lunch-menu posts found in the news tab:")
    menus = ss.get_menus()
    if not menus:
        print("  (none)")
    for m in menus:
        print(f"\n== {m.title}  (week {m.week}, published {m.published}, id {m.news_id})")
        if m.days:
            for day, dishes in m.days.items():
                print(f"  {day}:")
                for d in dishes:
                    print(f"    - {d}")
        else:
            print(m.raw_text)
    current = ss.get_current_menu()
    print(f"\nThis week's menu (week {date.today().isocalendar().week}):",
          current.title if current else "not posted yet")
