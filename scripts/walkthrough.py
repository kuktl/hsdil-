"""A guided tour of the backend: the whole scratch-card story, one step at a time.

It acts out what the real app will do (Admin, Mediator and Customer screens), calls the
running server for each step, and explains in plain words what was sent and what came back.

How to use it:
  Terminal 1:  python local.py                                   (the server; leave it running)
  Terminal 2:  .venv\\Scripts\\python -m scripts.walkthrough       (press Enter for each step)

Watch terminal 1 at the same time: it shows the same steps from the server's side.
Add --auto to run without pausing.
"""

import os
import random
import sys
from datetime import datetime, timedelta, timezone

import httpx
from dotenv import load_dotenv

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
if os.name == "nt":
    os.system("")  # colours in the Windows terminal

load_dotenv()
BASE = f"http://localhost:{os.getenv('PORT', '4001')}/api/v1"
AUTO = "--auto" in sys.argv
client = httpx.Client(timeout=60)


def c(code: str, s: str) -> str:
    return f"\x1b[{code}m{s}\x1b[0m"


bold, gray, green, yellow, cyan, magenta = (lambda s, k=k: c(k, s) for k in ("1", "90", "32", "33", "36", "35"))
WHO = {"ADMIN": c("45;97", " ADMIN "), "MEDIATOR": c("44;97", " MEDIATOR "), "CUSTOMER": c("42;97", " CUSTOMER "),
       "MONEY": c("43;30", " MONEY ")}
step_no = 0


def step(who: str, title: str, screen: str) -> None:
    global step_no
    step_no += 1
    print()
    print(gray("─" * 78))
    print(f"{bold(f'STEP {step_no}')}  {WHO[who]}  {bold(title)}")
    print(gray(f"  In the app: {screen}"))


def explain(text: str) -> None:
    for line in text.strip().splitlines():
        print(f"  {line.strip()}")


def send(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    # What's shown on screen: passwords hidden, long tokens shortened.
    visible = {k: ("********" if k == "password" else (v[:12] + "…" if isinstance(v, str) and len(v) > 40 else v))
               for k, v in (body or {}).items()}
    shown = f"{method} {path}" + (f"  {gray(str(visible))}" if body else "")
    print(f"  {cyan('→ App sends:')}  {shown}")
    r = client.request(method, BASE + path, json=body, headers=headers)
    data = r.json() if r.content else {}
    colour = green if r.status_code < 400 else yellow
    print(f"  {colour(f'← Server answers: {r.status_code}')}" +
          (f"  {yellow(data['error']['message'])}" if r.status_code >= 400 else ""))
    return r.status_code, data


def result(text: str) -> None:
    print(f"  {green('✔')} {text}")


def pause() -> None:
    if not AUTO:
        input(gray("\n  Press Enter for the next step... "))


def money(label: str, amount: str) -> str:
    return f"{label} {bold('₹' + amount)}"


def otp_login(phone: str, who: str, name: str | None = None, role: str | None = None) -> str:
    """The OTP screens: send code, type it in, (new number: name + role)."""
    s, d = send("POST", "/auth/otp/send", {"phone": phone})
    explain(f"The server made a 6-digit code. In the real app it arrives by SMS/WhatsApp.\n"
            f"Right now (test mode) it's printed in the server terminal: {bold(d['devCode'])}")
    s, d = send("POST", "/auth/otp/verify", {"phone": phone, "code": d["devCode"]})
    if d.get("isNewUser"):
        explain("New number, so the app asks for a name and whether they're a Customer or Mediator.")
        s, d = send("POST", "/auth/otp/complete-signup",
                    {"signupToken": d["signupToken"], "role": role, "name": name})
    result(f"Logged in as {bold(d['user']['name'])} ({d['user']['role']}, user #{d['user']['id']}). "
           f"The app keeps the {bold('access token')}: every later request carries it, "
           "so the server knows who is asking.")
    return d["accessToken"]


def main() -> None:
    print()
    print(bold(magenta("  Haldi Matrimony backend: guided walkthrough")))
    explain(f"""
    {gray('Server: ' + BASE)}
    This plays the whole scratch-card story with three people:
      {WHO['ADMIN']} Haldi staff   {WHO['MEDIATOR']} Ravi, an agent   {WHO['CUSTOMER']} Anita, a customer
    Each step: who is acting, what the app sends, what the server answers.
    Keep the server terminal visible: it logs the same steps from its side.""")
    try:
        client.get(BASE.replace("/api/v1", "/health"))
    except httpx.ConnectError:
        print(yellow("\n  The server isn't running. Start it first in another terminal: python local.py\n"))
        sys.exit(1)
    pause()

    ravi_phone = "98" + str(random.randint(10000000, 99999999))
    anita_phone = "97" + str(random.randint(10000000, 99999999))

    # ---------------------------------------------------------------- Admin sets up
    step("ADMIN", "Admin logs in", "Admin dashboard → Login (phone + password)")
    s, d = send("POST", "/auth/login", {"phone": os.environ["SEED_ADMIN_PHONE"],
                                         "password": os.environ["SEED_ADMIN_PASSWORD"]})
    admin = d["accessToken"]
    result(f"Logged in as {bold(d['user']['name'])} (ADMIN). Admins are the only ones with a password.")
    pause()

    step("ADMIN", "Admin adds a mediator: Ravi", "Admin dashboard → Mediators → Add")
    s, d = send("POST", "/admin/mediators", {"name": "Ravi Kumar", "phone": ravi_phone}, admin)
    ravi_id = d["user"]["id"]
    result(f"Ravi now has an account (user #{ravi_id}) and an empty wallet. No password: he'll log in with OTP.")
    pause()

    step("ADMIN", "Admin creates a batch of scratch cards", "Admin dashboard → Coupons → New batch")
    expires = (datetime.now(timezone.utc) + timedelta(days=60)).strftime("%Y-%m-%dT00:00:00Z")
    s, d = send("POST", "/admin/batches", {"name": "Walkthrough Offer", "value": 1000, "price": 1000,
                                            "discountPct": 20, "expiresAt": expires}, admin)
    batch_id = d["batch"]["id"]
    explain(f"""A batch = a group of cards with the same terms:
      {bold('20% off')} for the customer, and each card is {money('worth', '1000')} (taken from the
      mediator's wallet when a customer claims it). Expires {expires[:10]}.""")
    pause()

    step("ADMIN", "Admin generates 3 card codes", "Admin dashboard → Batch → Generate codes")
    s, d = send("POST", f"/admin/batches/{batch_id}/generate", {"count": 3}, admin)
    result("3 unique random codes like HM-7KQ2XW9P now exist. These get printed under the scratch layer.")
    pause()

    step("ADMIN", "Admin hands 2 cards to Ravi", "Admin dashboard → Batch → Assign to mediator")
    s, d = send("POST", f"/admin/batches/{batch_id}/assign", {"mediatorId": ravi_id, "count": 2}, admin)
    result("Ravi now holds 2 physical cards. They're free to receive, but his wallet deposit "
           "should cover their value (2 × ₹1000).")
    pause()

    # ---------------------------------------------------------------- Mediator
    step("MEDIATOR", "Ravi logs in with OTP", "Mediator app → Enter mobile → Enter OTP")
    ravi = otp_login(ravi_phone, "MEDIATOR")
    pause()

    step("MEDIATOR", "Ravi checks his wallet", "Mediator app → Wallet")
    s, d = send("GET", "/mediator/wallet", token=ravi)
    w = d["wallet"]
    explain(f"""{money('Balance', w['balance'])}   cards in hand: {bold(str(w['couponsHeld']))}   {money('needed', w['requiredDeposit'])}   {money('short by', w['shortfall'])}
      The app shows: {yellow(w['message'])}""")
    pause()

    step("ADMIN", "Ravi pays ₹1500 cash; Admin records it", "Admin dashboard → Mediator → Record deposit")
    s, d = send("POST", f"/admin/mediators/{ravi_id}/wallet/deposits",
                {"amount": 1500, "note": "Cash at office"}, admin)
    w = d["wallet"]
    explain(f"""{money('Ravi’s balance now', w['balance'])}, still {money('short by', w['shortfall'])} (cards need ₹2000).
      (Later, Ravi will also be able to top up himself with Razorpay/UPI.)""")
    pause()

    step("MEDIATOR", "Ravi sends a card to Anita", "Mediator app → My cards → Dispatch")
    s, d = send("GET", "/mediator/coupons?status=AVAILABLE", token=ravi)
    card = d["data"][0]
    explain(f"""Ravi sees card numbers only, never the secret codes (those are under the scratch layer).
      He picks card {bold(card['cardNo'])} and enters Anita's details for the courier:""")
    s, d = send("POST", f"/mediator/cards/{card['cardNo']}/dispatch",
                {"customerName": "Anita Rao", "customerPhone": anita_phone,
                 "address": "12-3-45, Gandhi Nagar, Vijayawada 520003"}, ravi)
    explain(f"""Card status: {bold('DISPATCHED')} (on its way). The app also gives Ravi a message to send her:
      {gray(d['customerMessage'])}""")
    pause()

    # ---------------------------------------------------------------- Customer
    step("CUSTOMER", "Anita signs up with OTP", "Customer app → Enter mobile → Enter OTP → Name")
    anita = otp_login(anita_phone, "CUSTOMER", name="Anita Rao", role="CUSTOMER")
    pause()

    step("CUSTOMER", "Anita tries to claim before Ravi marks it delivered", "Customer app → Scratch card → Enter code")
    s, d = send("GET", f"/admin/coupons?card={card['cardNo']}", token=admin)
    card["code"] = d["data"][0]["code"]
    explain(f"(Behind the scenes, to play Anita's part: the secret code under card {card['cardNo']}'s scratch "
            f"layer is {bold(card['code'])}. Only Admin can look this up.)")
    send("POST", "/customer/coupons/claim", {"code": card["code"]}, anita)
    explain("Refused on purpose: only cards marked DELIVERED can be claimed (Haldi's rule).")
    pause()

    step("MEDIATOR", "Anita confirms she got the card; Ravi marks it delivered", "Mediator app → Card → Mark delivered")
    send("POST", f"/mediator/cards/{card['cardNo']}/delivered", {}, ravi)
    result(f"Card status: {bold('DELIVERED')}. Now Anita can claim it.")
    pause()

    step("CUSTOMER", "Anita scratches the card and enters the code", "Customer app → Scratch card → Enter code")
    typed = card["code"][3:].lower()
    explain(f"She types it the way people do: {bold(typed)} (small letters, no HM-). The server understands.")
    s, d = send("POST", "/customer/coupons/claim", {"code": typed}, anita)
    result(f"{green(d['message'])}")
    pause()

    # ---------------------------------------------------------------- Money
    step("MONEY", "Where did the money go?", "Mediator app → Wallet   and   Admin dashboard → Company wallet")
    s, d = send("GET", "/mediator/wallet", token=ravi)
    w = d["wallet"]
    s, cw = send("GET", "/admin/wallet", token=admin)
    explain(f"""The claim moved the card's {bold('₹1000')} value: Ravi's wallet → company wallet.
      {money('Ravi’s balance', w['balance'])}  (was ₹1500)   cards in hand: {w['couponsHeld']}   {money('short by', w['shortfall'])}
      {money('Company wallet', cw['wallet']['balance'])}  (all claims so far, minus withdrawals)
      Ravi's app says: {yellow(w['message'])}""")
    pause()

    step("ADMIN", "Admin's money overview", "Admin dashboard → Home")
    s, d = send("GET", "/admin/wallets/overview", token=admin)
    o = d["overview"]
    explain(f"""{money('Company wallet', o['companyBalance'])}
      Mediators owing money: {bold(str(o['mediatorsOwing']))} ({money('total owed', o['totalOwed'])})
      Mediators short on deposit: {bold(str(o['mediatorsShort']))}
      Withdrawals waiting: {bold(str(o['pendingWithdrawals']))}""")

    print()
    print(gray("─" * 78))
    print(bold(green("  Done! That's the whole scratch-card story, end to end.")))
    explain(f"""
    Everything you saw is saved in Supabase (Table Editor → coupons, wallets, wallet_transactions).
    To try a step by hand, open {cyan('http://localhost:4001/docs')}: it's the same requests, one at a time.
    """)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Stopped.")
    except httpx.ConnectError:
        print(yellow("\n  Lost contact with the server. Is it still running? (python local.py)"))
