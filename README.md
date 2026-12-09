# Matsedel → Discord

Logs in to SchoolSoft (NTI Gymnasiet, via the AcadeMedia login), finds the
**"Matsedel v.XX"** post in the news tab and posts the week's lunch menu to one or more
Discord channels (in as many servers as you like) through webhooks.

Windows Task Scheduler runs it on weekdays at 07:00, 09:00, 11:00 and 13:00. It posts
the first time it finds this week's menu (normally Monday 07:00) and skips every
later run that week, so a menu posted late, or a PC that was off at 07:00, is caught
by the next run.

## 1. Create the webhook

In Discord: right-click the channel → **Edit Channel** → **Integrations** → **Webhooks**
→ **New Webhook** → **Copy Webhook URL**. (You need the *Manage Webhooks* permission on
the server.)

## 2. Configure

Copy `.env.example` to `.env` and fill it in:

```
SCHOOLSOFT_USERNAME=fornamn.efternamn
SCHOOLSOFT_PASSWORD=your AcadeMedia password
SCHOOLSOFT_SCHOOL=nti
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
```

`.env` holds your password and the webhook URL (anyone with the URL can post in your
channel). Never commit it or share it; it's already in `.gitignore`.

### More than one server or channel

Create a webhook in each channel and put all the URLs on the same line, separated by
commas:

```
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/111/aaa,https://discord.com/api/webhooks/222/bbb
```

Each webhook gets the menu once per week. If one fails (for example the webhook was
deleted), the others still get it, the error goes to `post_menu.log`, and the next
scheduled run retries only the one that failed. If you add a new webhook in the middle
of the week, the next run posts this week's menu to just that one.

## 3. Test it

Run these from `C:\schoolsoft_mat`, one at a time:

1. **Login + reading the menu** (nothing goes to Discord):
   ```powershell
   .venv\Scripts\python schoolsoft.py
   ```
   Should print "Logged in" and the week's menu split per day.

2. **Preview the Discord message** (still nothing posted):
   ```powershell
   .venv\Scripts\python post_menu.py --test
   ```

3. **Post it for real:**
   ```powershell
   .venv\Scripts\python post_menu.py --force
   ```
   The menu should show up in every channel. (`--force` posts to all webhooks even if
   this week was already posted, so you can run it as often as you like while testing.)

4. **Check that it doesn't double-post:** run it without `--force`:
   ```powershell
   .venv\Scripts\python post_menu.py
   ```
   It should say "Week NN is already posted to all N webhook(s); nothing to do".

## 4. Schedule it

```powershell
schtasks /Create /TN "Matsedel" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 07:00 /RI 120 /DU 07:00 /TR "C:\schoolsoft_mat\.venv\Scripts\pythonw.exe C:\schoolsoft_mat\post_menu.py"
```

That runs weekdays from 07:00, every 2 hours, until 13:00. `pythonw` means no window
pops up. Test the scheduled task right away with:

```powershell
schtasks /Run /TN "Matsedel"
```

then look in `post_menu.log`. To remove it again: `schtasks /Delete /TN "Matsedel" /F`.

The task only runs while you're logged in to Windows and the PC is on.

## Running it on a Linux server / VM

Works on any Linux with systemd and Python 3.9+ (Ubuntu, Debian, ...). It runs on
Swedish time even if the server's clock is set to UTC, and if the server was off at a
scheduled time, it runs once as soon as it's back on.

1. Install git and Python's venv module (Ubuntu/Debian):
   ```bash
   sudo apt update && sudo apt install -y git python3 python3-venv
   ```
2. Get the code:
   ```bash
   git clone https://github.com/EmilK008/schoolsoft_mat.git
   cd schoolsoft_mat
   ```
3. Run the installer. The first time, it creates `.env` and stops:
   ```bash
   bash deploy/install.sh
   nano .env          # fill in login + webhook URL(s), save with Ctrl+O, exit with Ctrl+X
   bash deploy/install.sh
   ```
   The second run installs the packages and a systemd timer (`matsedel.timer`) that runs
   weekdays at 07:00, 09:00, 11:00 and 13:00.
4. Test it:
   ```bash
   .venv/bin/python schoolsoft.py              # login + menu, nothing posted
   .venv/bin/python post_menu.py --test        # preview the Discord message
   sudo systemctl start matsedel.service       # run it exactly like the timer does
   tail post_menu.log
   ```

Useful commands:

| What | Command |
|---|---|
| When it runs next | `systemctl list-timers matsedel.timer` |
| Logs | `tail -f post_menu.log` or `journalctl -u matsedel` |
| Update to the latest code | `git pull && bash deploy/install.sh` |
| Stop it | `sudo systemctl disable --now matsedel.timer` |

If you moved from Windows, copy `state.json` over too, so it knows which week was
already posted. Otherwise the server may post this week's menu again. Also delete the
Windows scheduled task (`schtasks /Delete /TN "Matsedel" /F`) so both don't run.

## Setting up on a new computer

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

If you move the folder, change the paths in the `schtasks` command.

## How it works

- `schoolsoft.py` opens `sms.schoolsoft.se/nti/samlLogin.jsp`, fills in the AcadeMedia
  (GrandID) login form, follows the SAML redirects back to SchoolSoft, and reads
  `jsp/student/right_student_news.jsp`. A post counts as a menu if its title contains
  "Matsedel"; the week number comes from the title ("v.49", "vecka 49").
- `post_menu.py` builds the Discord message and posts it to each webhook. `state.json`
  remembers which webhooks got this week's menu (by webhook id, never the secret part of
  the URL). Everything is logged to `post_menu.log`.

If the school changes how the menu post looks (for example drops the day names), it
still gets posted, just as plain text instead of split per day.
