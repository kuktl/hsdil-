"""Sends push notifications to phones.

PUSH_PROVIDER in .env:
  console  Development: nothing is sent, the message is printed in the terminal.
  (coming) firebase: Firebase Cloud Messaging, once the team creates the Firebase project
           and gives the backend its service-account key. Only this file changes.

Every notification is ALSO saved in the notifications table, so people see it in the
app's list even if push isn't set up or their phone was off.
"""

from app.config import settings
from app.logger import gray, log


def send(user_id: int, tokens: list[str], title: str, body: str) -> None:
    if settings.PUSH_PROVIDER == "console":
        where = f"{len(tokens)} phone(s)" if tokens else "no phone registered yet, in-app list only"
        log.info("PUSH", f"To user #{user_id} ({where}): {title}  {gray('· ' + body)}")
        return
    raise RuntimeError(f"Push provider {settings.PUSH_PROVIDER!r} is not set up yet")
