"""Privacy policy, terms of use, refund policy and contact details, as HTML fragments.

DRAFT: written so the app-store listings have real pages to link to. A lawyer must review both
before launch, and every [bracketed] item is a decision for the Haldi team.
"""

UPDATED = "8 December 2026"

DRAFT_NOTE = (
    '<p class="note">Draft for review. These pages must be checked by a lawyer before the app '
    "is launched. Items in [brackets] are still to be decided.</p>"
)

PRIVACY = """
<h1>Privacy policy</h1>
<p class="muted">Last updated __UPDATED__</p>
__DRAFT__
<p>Haldi Matrimony ("Haldi", "we") runs the Haldi mobile app and the website at __SITE__. This page
explains what personal data we collect, why, who can see it, and how you can delete it. It follows
India's Digital Personal Data Protection Act, 2023.</p>

<h2>What we collect</h2>
<ul>
 <li><b>Account:</b> your mobile number, name and, if you give it, your email address.</li>
 <li><b>Matrimony profile (families):</b> the details you enter for the bride or groom, such as date
  of birth, height, religion, caste, mother tongue, education, job, income, family details, partner
  preferences, horoscope details and photos. Some of these, like religion and caste, are sensitive;
  you choose whether to give them.</li>
 <li><b>Partner details (mediators):</b> business name, city, photos of an identity document
  (Aadhaar, PAN, Voter ID or driving licence) and its number for verification (for Aadhaar we keep
  only the last 4 digits), and the bank account we pay your earnings into.</li>
 <li><b>Payments:</b> the plan you bought, the amount, the coupon used, and the payment reference.
  Card, UPI and bank details are handled by our payment partner Razorpay; we never see or store
  them.</li>
 <li><b>Activity:</b> interests sent and received, shortlists, profiles whose contact details you
  viewed, profiles you blocked or reported, and notifications.</li>
 <li><b>Device:</b> a push-notification token and whether the phone is Android or iPhone.</li>
</ul>

<h2>Why we use it</h2>
<ul>
 <li>To log you in with a one-time code sent by SMS.</li>
 <li>To show your profile to other members looking for a match, and to show you theirs.</li>
 <li>To check new profiles and mediators before they go live, and to keep out fake accounts.</li>
 <li>To take payments, apply coupons, give receipts, and pay mediators their earnings.</li>
 <li>To send you notifications about interests, payments and your account.</li>
 <li>To keep records that tax law requires.</li>
</ul>
<p>We do not sell your data and we do not show third-party advertising.</p>

<h2>Who can see your profile</h2>
<p>Approved profiles are visible to other logged-in members. Your phone number is shown only to
members with a paid plan who choose to view it, within their plan's limit. You can block any profile
so it no longer sees yours. Haldi staff can see profiles to remove fake or abusive ones and to help with support.</p>

<h2>Who we share data with</h2>
<ul>
 <li><b>Razorpay</b>, to take payments.</li>
 <li><b>Our SMS provider</b> [OTP.dev], to send login codes.</li>
 <li><b>Our hosting and database providers</b> [Supabase; servers in India], who store the data for us.</li>
 <li><b>Google and Apple</b>, to deliver push notifications.</li>
 <li>Government authorities, when the law requires it.</li>
</ul>

<h2>How long we keep it</h2>
<p>We keep your data while your account is open. When you delete your account, your profile, photos,
identity document and bank details are erased straight away. Records of payments and mediator
earnings are kept, without your name or number, for as long as Indian tax law requires
[8 years].</p>

<h2>Deleting your account</h2>
<p>In the app, open <b>Account</b> (or <b>Partner</b> for mediators) and choose <b>Delete account</b>.
You can also delete it on the web at <a href="/account/delete">__SITE__/account/delete</a>. Mediators
who still have earnings to be paid need to ask for a payout first.</p>

<h2>Your rights</h2>
<p>You can see and correct your details in the app at any time, ask us for a copy of your data,
withdraw consent by deleting your account, and complain to us or to the Data Protection Board of
India.</p>

<h2>Children</h2>
<p>Haldi is only for adults. Profiles must be of people of legal marriageable age in India.</p>

<h2>Contact and grievance officer</h2>
<p>Grievance officer: __OFFICER__<br>Email: <a href="mailto:__EMAIL__">__EMAIL__</a><br>
[Registered company name and address]</p>
"""

TERMS = """
<h1>Terms of use</h1>
<p class="muted">Last updated __UPDATED__</p>
__DRAFT__
<p>By using the Haldi app or website you agree to these terms.</p>

<h2>Who can use Haldi</h2>
<ul>
 <li>You must be 18 or older. A profile may only be created for a person of legal marriageable age
  in India (21 for men, 18 for women) who wants to marry and has agreed to the profile being made.</li>
 <li>The details and photos in a profile must be true and belong to that person.</li>
 <li>One account per mobile number.</li>
</ul>

<h2>What is not allowed</h2>
<ul>
 <li>Fake profiles, false details, or someone else's photos.</li>
 <li>Asking for money, harassment, or abusive messages.</li>
 <li>Copying other members' details for any purpose other than finding a match.</li>
 <li>Using Haldi for business, such as advertising or collecting members' numbers.</li>
</ul>
<p>We may hide a profile or block an account that breaks these rules. Report a profile from its
page in the app.</p>

<h2>Plans and payments</h2>
<ul>
 <li>Plan prices are shown before you pay. GST (18%) is added at checkout and shown on your invoice.
  A plan starts when payment succeeds and ends on the date shown in the app; it does not renew by itself.</li>
 <li>Bought on our website: payment is taken by Razorpay. Bought in the app: payment is taken by
  Apple or Google under their rules, and their refund process applies.</li>
 <li>A plan bought one way works in the app and on the website with the same mobile number.</li>
 <li>Refunds and cancellations: see our <a href="/legal/refunds">refund policy</a>.</li>
</ul>

<h2>Coupons</h2>
<p>Coupon cards are given out by Haldi's mediators. A coupon gives the discount printed on it, on the
plan it names, once, before its expiry date, and only on our website. Coupons have no cash value.
A coupon that was copied or obtained unfairly may be cancelled.</p>

<h2>Mediators</h2>
<p>Mediators are independent partners, not Haldi employees. They must complete identity verification,
must not charge families more than the value printed on a coupon, and are paid the bonus shown in
the app for each coupon that a family uses. [Separate mediator agreement to be added.]</p>

<h2>Our responsibility</h2>
<p>We check profiles but cannot guarantee that everything members say is true, or that a match will
lead to marriage. Please meet in safe places and involve your families. Haldi is not responsible for
what members do outside the app. [Liability limits to be written by the lawyer.]</p>

<h2>Changes and law</h2>
<p>We may update these terms and will show the new date here. These terms are governed by the laws of
India; disputes go to the courts of [city].</p>

<h2>Contact</h2>
<p>Email <a href="mailto:__EMAIL__">__EMAIL__</a>. See also our <a href="/legal/privacy">privacy policy</a>.</p>
"""

REFUNDS = """
<h1>Refund and cancellation policy</h1>
<p class="muted">Last updated __UPDATED__</p>
__DRAFT__
<p>Haldi Matrimony sells membership plans: access to member profiles and contact details for the
period shown when you buy. It is a digital service, so nothing is shipped; a plan starts as soon as
the payment succeeds.</p>

<h2>Cancelling</h2>
<p>Plans don't renew by themselves, so there is nothing to cancel to stop future charges. You can
delete your account at any time from the app (Account &gt; Delete account) or at
<a href="/account/delete">__SITE__/account/delete</a>.</p>

<h2>When you get your money back</h2>
<ul>
 <li><b>Charged but the plan didn't start:</b> if money left your account but the plan isn't active
  within 24 hours, write to us with the payment reference; we start the plan or refund in full.</li>
 <li><b>Charged twice for the same plan:</b> the extra payment is refunded in full.</li>
 <li><b>Failed payment:</b> if a payment fails but your bank shows a debit, the bank or Razorpay
  usually reverses it within 5 to 7 working days. If not, write to us.</li>
 <li><b>After a plan has started:</b> [team to decide, e.g. no refund once member contact details
  have been viewed, except where the law requires one].</li>
</ul>

<h2>How refunds are paid</h2>
<p>Refunds go back to the card, UPI or bank account you paid with, through Razorpay, and usually
reach you within 5 to 7 working days after we approve them. Coupon discounts are not paid out in cash.</p>

<h2>Plans bought in the app</h2>
<p>Plans bought through the App Store or Google Play are charged by Apple or Google, and their refund
rules and process apply. Ask them for a refund from your purchase history.</p>

<h2>How to ask</h2>
<p>Email <a href="mailto:__EMAIL__">__EMAIL__</a> or call __PHONE__ with your registered mobile number
and the payment reference. We reply within 2 working days. See also our <a href="/legal/terms">terms of use</a>.</p>
"""

CONTACT = """
<h1>Contact us</h1>
<p>We're happy to help with your profile, plans, payments or coupons.</p>
<h2>Haldi Matrimony</h2>
<p>__BUSINESS__<br>__ADDRESS__</p>
<p>Phone and WhatsApp: __PHONE__<br>
Email: <a href="mailto:__EMAIL__">__EMAIL__</a><br>
<span class="muted">Monday to Saturday, 10 am to 6 pm IST. We reply within 2 working days.</span></p>
<h2>Privacy complaints</h2>
<p>Grievance officer: __OFFICER__, at the email above.</p>
<p class="muted">Policies: <a href="/legal/privacy">privacy</a> · <a href="/legal/terms">terms</a> ·
<a href="/legal/refunds">refunds and cancellations</a></p>
"""
