# ruff: noqa: E501  (long lines are inside the embedded HTML and JavaScript)
"""Web pages the backend serves itself, so they work with nothing else deployed.

- /legal/privacy, /legal/terms, /legal/refunds and /contact: linked from the app, the store
  listings and Razorpay's website check.
- /account/delete: Google Play needs a web address where people can delete their account.
- /membership: where a family enters the code from a printed coupon card and pays with Razorpay.
  App-store rules don't allow outside discount codes inside the app, so coupons are used here;
  the plan then works in the app with the same mobile number.

The pages call the normal /api/v1 endpoints from the browser (same address, so no CORS).
"""

import html

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.config import settings
from app.modules.web import legal

router = APIRouter(include_in_schema=False)

_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src 'self' data:; frame-ancestors 'none'",
}

_STYLE = """
 *{box-sizing:border-box} body{margin:0;font-family:Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
  background:#EEECE7;color:#141414;line-height:1.55}
 header{padding:18px 20px;display:flex;align-items:center;gap:10px;max-width:760px;margin:0 auto}
 .logo{width:34px;height:34px;border-radius:10px;background:#F2B705;display:grid;place-items:center;font-weight:800}
 header b{font-size:17px}
 main{max-width:760px;margin:0 auto;padding:0 20px 60px}
 .card{background:#fff;border-radius:24px;padding:26px;margin-bottom:16px}
 h1{font-size:26px;margin:4px 0 6px;line-height:1.2} h2{font-size:18px;margin:26px 0 6px}
 p,li{font-size:15px} .muted{color:#6B6760;font-size:14px} a{color:#141414}
 .note{background:#FFF4CC;border-radius:14px;padding:12px 14px;font-size:14px}
 label{display:block;font-size:13px;font-weight:600;margin:14px 0 6px}
 input{width:100%;height:50px;border:1.5px solid #DDD9D2;border-radius:14px;padding:0 14px;font-size:16px;
  background:#fff;font-family:inherit}
 input:focus{outline:none;border-color:#141414}
 button{width:100%;height:52px;border:0;border-radius:999px;font-size:16px;font-weight:600;margin-top:16px;
  cursor:pointer;font-family:inherit;background:#F2B705;color:#141414}
 button.alt{background:#F4F2EE} button.danger{background:#B42318;color:#fff}
 button:disabled{opacity:.55;cursor:default}
 .err{color:#B42318;font-size:14px;margin-top:10px;min-height:1px}
 .plans{display:grid;gap:10px;margin-top:8px}
 .plan{border:1.5px solid #DDD9D2;border-radius:16px;padding:14px 16px;cursor:pointer;display:flex;
  justify-content:space-between;align-items:center;gap:12px}
 .plan.on{border-color:#141414;background:#FFFBEA} .plan small{color:#6B6760;display:block}
 .plan .price{font-weight:700;font-size:18px;white-space:nowrap}
 .row{display:flex;justify-content:space-between;padding:6px 0;font-size:15px}
 .row.total{border-top:1px solid #EEECE7;margin-top:6px;padding-top:12px;font-weight:700;font-size:18px}
 .ok{color:#067647} .hide{display:none}
 footer{text-align:center;font-size:13px;color:#6B6760;padding:10px}
 footer a{color:#6B6760;margin:0 8px}
"""


def _page(title: str, body: str, script: str = "") -> HTMLResponse:
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · Haldi Matrimony</title><style>{_STYLE}</style></head>
<body><header><div class="logo">H</div><b>Haldi Matrimony</b></header>
<main>{body}</main>
<footer><a href="/membership">Membership</a><a href="/legal/privacy">Privacy</a><a href="/legal/terms">Terms</a>
<a href="/legal/refunds">Refunds</a><a href="/contact">Contact</a><a href="/account/delete">Delete account</a></footer>
{f"<script>{script}</script>" if script else ""}</body></html>"""
    return HTMLResponse(page, headers=_HEADERS)


def _setting(value: str) -> str:
    """A business detail from settings; until the team fills it in, a visible placeholder."""
    return html.escape(value) if value else "[to be added before launch]"


def _legal(text: str) -> str:
    return (
        text.replace("__DRAFT__", legal.DRAFT_NOTE)
        .replace("__UPDATED__", legal.UPDATED)
        .replace("__SITE__", html.escape(settings.SITE_URL.removeprefix("https://")))
        .replace("__EMAIL__", html.escape(settings.SUPPORT_EMAIL))
        .replace("__BUSINESS__", _setting(settings.BUSINESS_NAME))
        .replace("__ADDRESS__", _setting(settings.BUSINESS_ADDRESS).replace("\n", "<br>"))
        .replace("__PHONE__", _setting(settings.SUPPORT_PHONE))
        .replace("__OFFICER__", _setting(settings.GRIEVANCE_OFFICER))
    )


@router.get("/legal/privacy")
def privacy():
    return _page("Privacy policy", f'<div class="card">{_legal(legal.PRIVACY)}</div>')


@router.get("/legal/terms")
def terms():
    return _page("Terms of use", f'<div class="card">{_legal(legal.TERMS)}</div>')


@router.get("/legal/refunds")
def refunds():
    return _page("Refund and cancellation policy", f'<div class="card">{_legal(legal.REFUNDS)}</div>')


@router.get("/contact")
def contact():
    return _page("Contact us", f'<div class="card">{_legal(legal.CONTACT)}</div>')


# Shared browser code: calling the API and the phone + OTP login used by both forms.
_COMMON_JS = """
const $ = (id) => document.getElementById(id);
const show = (id) => { for (const s of document.querySelectorAll("[data-step]")) s.classList.toggle("hide", s.id !== id); };
const err = (id, t) => { $(id).textContent = t || ""; };
const rupee = (v) => "₹" + Number(v).toLocaleString("en-IN", {maximumFractionDigits: 0});
let token = sessionStorage.getItem("haldiWebToken");
async function api(path, body, method) {
  const res = await fetch("/api/v1" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: Object.assign({"Content-Type": "application/json"}, token ? {Authorization: "Bearer " + token} : {}),
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 204) return {};
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data.error || {};
    const field = (e.details || [])[0];
    throw new Error((field && field.message) || e.message || "Something went wrong. Please try again.");
  }
  return data;
}
async function busy(btn, fn) {
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}
function setToken(t) { token = t; sessionStorage.setItem("haldiWebToken", t); }
let phone = "";
function loginForm(onLogin, onNewUser) {
  $("sendBtn").onclick = () => busy($("sendBtn"), async () => {
    err("phoneErr");
    phone = $("phone").value.replace(/\\D/g, "").slice(-10);
    try {
      const r = await api("/auth/otp/send", {phone});
      $("codeHint").textContent = "We sent a 6-digit code to +91 " + phone + "." + (r.devCode ? " Test code: " + r.devCode : "");
      show("stepCode"); $("code").focus();
    } catch (e) { err("phoneErr", e.message); }
  });
  $("verifyBtn").onclick = () => busy($("verifyBtn"), async () => {
    err("codeErr");
    try {
      const r = await api("/auth/otp/verify", {phone, code: $("code").value.trim()});
      if (r.isNewUser) return onNewUser(r.signupToken);
      setToken(r.accessToken); onLogin(r.user);
    } catch (e) { err("codeErr", e.message); }
  });
  $("backBtn").onclick = () => show("stepPhone");
}
"""

_LOGIN_STEPS = """
<div id="stepPhone" data-step>
 <label for="phone">Mobile number</label>
 <input id="phone" inputmode="numeric" autocomplete="tel" maxlength="14" placeholder="10-digit number">
 <div class="err" id="phoneErr"></div>
 <button id="sendBtn">Send code</button>
</div>
<div id="stepCode" data-step class="hide">
 <p class="muted" id="codeHint"></p>
 <label for="code">Code</label>
 <input id="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6-digit code">
 <div class="err" id="codeErr"></div>
 <button id="verifyBtn">Continue</button>
 <button id="backBtn" class="alt">Change number</button>
</div>
"""


@router.get("/account/delete")
def delete_account_page():
    body = f"""<div class="card">
<h1>Delete your Haldi account</h1>
<p class="muted">Log in with the number on your account. Deleting erases your profile, photos, ID proof and bank
details, and logs you out everywhere. Records of payments stay, without your name or number, because tax law
requires them. This can't be undone. You can also do this in the app, under Account.</p>
{_LOGIN_STEPS}
<div id="stepConfirm" data-step class="hide">
 <p>Logged in as <b id="who"></b>.</p>
 <div id="blocked" class="note hide"></div>
 <div class="err" id="delErr"></div>
 <button id="delBtn" class="danger">Delete my account for good</button>
</div>
<div id="stepNone" data-step class="hide"><p>There's no Haldi account with this number, so there's nothing to
delete.</p></div>
<div id="stepDone" data-step class="hide"><h2 class="ok">Your account has been deleted.</h2>
<p>Thank you for using Haldi Matrimony.</p></div>
</div>"""
    script = (
        _COMMON_JS
        + """
loginForm(async (user) => {
  $("who").textContent = user.name + " (+91 " + user.phone + ")";
  const check = await api("/me/deletion");
  if (!check.canDelete) {
    $("blocked").textContent = check.reasons.join(" ");
    $("blocked").classList.remove("hide"); $("delBtn").classList.add("hide");
  }
  show("stepConfirm");
}, () => show("stepNone"));
$("delBtn").onclick = () => busy($("delBtn"), async () => {
  err("delErr");
  if (!confirm("Delete your Haldi account? This can't be undone.")) return;
  try { await api("/me", null, "DELETE"); sessionStorage.removeItem("haldiWebToken"); show("stepDone"); }
  catch (e) { err("delErr", e.message); }
});
"""
    )
    return _page("Delete account", body, script)


@router.get("/membership")
def membership_page():
    body = f"""<div class="card">
<div id="stepIntro">
 <h1>Get your Haldi membership</h1>
 <p class="muted">Got a coupon card from a Haldi mediator? Log in, choose your plan and enter the code on the card.
 Your plan then works in the Haldi app with the same mobile number.</p>
</div>
{_LOGIN_STEPS}
<div id="stepName" data-step class="hide">
 <p>Welcome! This number is new to Haldi.</p>
 <label for="name">Your name</label>
 <input id="name" autocomplete="name" maxlength="100" placeholder="Full name">
 <div class="err" id="nameErr"></div>
 <button id="nameBtn">Create account</button>
</div>
<div id="stepPlan" data-step class="hide">
 <p class="muted">Logged in as <b id="who"></b>. <a href="#" id="logout">Not you?</a></p>
 <div id="current" class="note hide"></div>
 <label>Choose a plan</label>
 <div class="plans" id="plans"></div>
 <label for="coupon">Coupon code (on your card)</label>
 <input id="coupon" maxlength="20" autocapitalize="characters" placeholder="HALDI-XX-XXXX">
 <div class="err" id="planErr"></div>
 <div id="bill" class="hide" style="margin-top:16px"></div>
 <button id="quoteBtn">Check price</button>
 <button id="payBtn" class="hide">Pay</button>
</div>
<div id="stepDone" data-step class="hide">
 <h2 id="doneTitle"></h2><p id="doneText"></p>
 <button id="againBtn" class="alt">Back</button>
</div>
</div>"""
    script = (
        _COMMON_JS
        + """
const params = new URLSearchParams(location.search);
if (params.get("code")) $("coupon").value = params.get("code").toUpperCase();
let plans = [], chosen = null, quoted = null, lowest = 0;

// Plans come lowest first. With an active plan, only that plan (renewal) or a higher one can be bought.
function drawPlans() {
  const box = $("plans"); box.innerHTML = "";
  plans.forEach((p, i) => {
    const open = i >= lowest;
    const d = document.createElement("div");
    d.className = "plan" + (p.code === chosen ? " on" : "");
    if (!open) { d.style.opacity = "0.45"; d.style.cursor = "not-allowed"; }
    const left = document.createElement("div");
    const name = document.createElement("b"); name.textContent = p.name + (p.popular ? " ★" : "");
    const term = p.months === 12 ? "1 year" : p.months + " months";
    const sub = document.createElement("small"); sub.textContent = open ? term + " · " + p.features : "Lower than your current plan";
    left.append(name, sub);
    const price = document.createElement("div"); price.className = "price"; price.textContent = rupee(p.price);
    d.append(left, price);
    if (open) d.onclick = () => { chosen = p.code; resetBill(); drawPlans(); };
    box.appendChild(d);
  });
}
function resetBill() { quoted = null; $("bill").classList.add("hide"); $("payBtn").classList.add("hide");
  $("quoteBtn").classList.remove("hide"); err("planErr"); }
$("coupon").oninput = resetBill;

async function start(user) {
  if (user.role !== "CUSTOMER") {
    sessionStorage.removeItem("haldiWebToken"); token = null; show("stepPhone");
    return err("phoneErr", "This page is for families. Mediators, please use the Haldi app.");
  }
  $("who").textContent = user.name + " (+91 " + user.phone + ")";
  const [list, mine] = await Promise.all([api("/membership/plans"), api("/me/membership")]);
  plans = list.data; chosen = chosen || (plans.find((p) => p.popular) || plans[0] || {}).code;
  lowest = 0;
  if (mine.active) {
    const a = mine.active;
    lowest = Math.max(plans.findIndex((p) => p.code === a.plan.code), 0);
    if (plans.findIndex((p) => p.code === chosen) < lowest) chosen = plans[lowest].code;
    $("current").textContent = "You have " + a.plan.name + " till " + new Date(a.endsAt).toLocaleDateString("en-IN") +
      ". You can renew it or choose a higher plan; your remaining days are added on.";
    $("current").classList.remove("hide");
  }
  drawPlans(); show("stepPlan");
}

$("quoteBtn").onclick = () => busy($("quoteBtn"), async () => {
  err("planErr");
  if (!chosen) return err("planErr", "Choose a plan");
  const couponCode = $("coupon").value.trim().toUpperCase() || null;
  try {
    const q = await api("/me/membership/quote", {planCode: chosen, couponCode});
    quoted = {planCode: chosen, couponCode};
    const rows = [["Plan price", rupee(q.price)]];
    if (Number(q.discount) > 0) rows.push(["Coupon " + q.coupon.code, "− " + rupee(q.discount)]);
    rows.push(["GST (18%)", rupee(q.gst)]);
    const bill = $("bill"); bill.innerHTML = "";
    for (const [k, v] of rows.concat([["Total", rupee(q.total)]])) {
      const r = document.createElement("div"); r.className = "row" + (k === "Total" ? " total" : "");
      const a = document.createElement("span"); a.textContent = k;
      const b = document.createElement("span"); b.textContent = v; r.append(a, b); bill.appendChild(r);
    }
    bill.classList.remove("hide");
    $("payBtn").textContent = "Pay " + rupee(q.total);
    $("payBtn").classList.remove("hide"); $("quoteBtn").classList.add("hide");
  } catch (e) { err("planErr", e.message); }
});

$("payBtn").onclick = () => busy($("payBtn"), async () => {
  err("planErr");
  try {
    const c = await api("/me/membership/checkout", quoted);
    const link = await api("/payments/" + c.order.paymentId + "/checkout-link",
                           {returnUrl: location.origin + "/membership?done=1"});
    location.href = link.url;
  } catch (e) { err("planErr", e.message); }
});

$("nameBtn").onclick = () => busy($("nameBtn"), async () => {
  err("nameErr");
  try {
    const r = await api("/auth/otp/complete-signup", {signupToken: window._signup, role: "CUSTOMER", name: $("name").value.trim()});
    setToken(r.accessToken); await start(r.user);
  } catch (e) { err("nameErr", e.message); }
});
$("logout").onclick = (e) => { e.preventDefault(); sessionStorage.removeItem("haldiWebToken"); token = null; show("stepPhone"); };
$("againBtn").onclick = () => { location.href = "/membership"; };

loginForm((user) => start(user).catch((e) => err("codeErr", e.message)),
          (signupToken) => { window._signup = signupToken; show("stepName"); });

async function init() {
  if (params.get("done")) {
    const paid = params.get("status") === "paid";
    $("doneTitle").textContent = paid ? "Payment successful 🎉" : "Payment not completed";
    $("doneTitle").className = paid ? "ok" : "";
    $("doneText").textContent = paid
      ? "Your membership is active. Open the Haldi app and log in with the same mobile number to start."
      : "No money was taken, or it will be refunded automatically. You can try again.";
    $("stepIntro").classList.add("hide");
    return show("stepDone");
  }
  if (!token) return show("stepPhone");
  try { await start((await api("/me")).user); } catch { sessionStorage.removeItem("haldiWebToken"); token = null; show("stepPhone"); }
}
init();
"""
    )
    return _page("Membership", body, script)
