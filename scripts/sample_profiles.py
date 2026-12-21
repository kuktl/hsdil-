# ruff: noqa: E501  (the sample tables are easier to read one profile per line)
"""Sample bride and groom profiles with photos, for trying the app's matches.

    python -m scripts.sample_profiles            add 10 brides + 10 grooms (if already there: refresh
                                                 their job type and country, used by Home categories)
    python -m scripts.sample_profiles --clear    remove every sample profile and what touched it

Sample accounts use phone numbers 69999 00001-00020 and their profiles are marked
source = SAMPLE, so they're easy to find and remove. The photos in scripts/sample_photos are
AI-generated portraits (not real people), from the app's Figma design and Figma AI.
"""

import contextlib
import random
import secrets
import sys
from datetime import date, time, timedelta
from pathlib import Path

from sqlalchemy import select, text

from app.database import SessionLocal, engine
from app.integrations import storage
from app.logger import log
from app.models import CustomerProfile, ProfilePhoto, User, utcnow
from app.modules.profiles.service import new_profile

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

PHONE_PREFIX = "69999"
PHOTOS = Path(__file__).parent / "sample_photos"

BRIDES = [
    ("Sravya", "Reddy", "Software Engineer", "Infosys", "B.Tech (CSE)", "ENGINEERING", "Hyderabad", "Reddy", "Hasta", "Kanya"),
    ("Anusha", "Pinnamaneni", "Chartered Accountant", "Deloitte", "CA", "MBA_CA", "Warangal", "Kamma", "Rohini", "Vrishabha"),
    ("Meghana", "Sastry", "Architect", "Studio Lotus", "B.Arch", "GRADUATE", "Bengaluru", "Brahmin", "Swati", "Tula"),
    ("Divya", "Kandula", "Doctor (MBBS)", "Apollo Hospitals", "MBBS", "MEDICAL", "Karimnagar", "Velama", "Pushya", "Karka"),
    ("Harika", "Mudiraj", "Data Analyst", "Deloitte", "M.Sc Statistics", "POST_GRADUATE", "Hyderabad", "Mudiraj", "Anuradha", "Vrischika"),
    ("Lasya", "Goud", "Teacher", "Kendriya Vidyalaya", "B.Ed", "GRADUATE", "Vijayawada", "Goud", "Revati", "Meena"),
    ("Keerthi", "Rao", "Product Designer", "Swiggy", "B.Des", "GRADUATE", "Bengaluru", "Velama", "Magha", "Simha"),
    ("Pranathi", "Chowdary", "Dentist (BDS)", "Own clinic", "BDS", "MEDICAL", "Guntur", "Kamma", "Mrigashira", "Mithuna"),
    ("Sahithi", "Varma", "Software Engineer", "Microsoft", "M.Tech", "ENGINEERING", "USA / NRI (Seattle)", "Kshatriya", "Shravana", "Makara"),
    ("Bhavana", "Naidu", "Bank Officer", "SBI", "MBA (Finance)", "MBA_CA", "Visakhapatnam", "Kapu", "Ashwini", "Mesha"),
]  # fmt: skip
GROOMS = [
    ("Karthik", "Velpula", "Software Engineer", "Google", "B.Tech (ECE)", "ENGINEERING", "Hyderabad", "Reddy", "Makha", "Simha"),
    ("Rohith", "Kandi", "Doctor (MD)", "AIIMS", "MD (General Medicine)", "MEDICAL", "Karimnagar", "Velama", "Uttara", "Kanya"),
    ("Pranav", "Manchala", "Civil Engineer", "L&T", "B.Tech (Civil)", "ENGINEERING", "Warangal", "Kamma", "Bharani", "Mesha"),
    ("Sai Teja", "Goud", "Police Sub-Inspector", "Telangana Police", "B.Sc", "GRADUATE", "Nalgonda", "Goud", "Jyeshtha", "Vrischika"),
    ("Aditya", "Sharma", "Chartered Accountant", "KPMG", "CA", "MBA_CA", "Hyderabad", "Brahmin", "Punarvasu", "Mithuna"),
    ("Vamshi", "Krishna", "Business Owner", "Family business", "MBA", "MBA_CA", "Vijayawada", "Kapu", "Chitra", "Tula"),
    ("Nikhil", "Rao", "Data Scientist", "Amazon", "M.Tech (AI)", "POST_GRADUATE", "Bengaluru", "Velama", "Dhanishta", "Makara"),
    ("Harsha", "Vardhan", "Software Engineer", "Meta", "MS (CS)", "POST_GRADUATE", "USA / NRI (California)", "Reddy", "Krittika", "Vrishabha"),
    ("Srikanth", "Yadav", "Government Engineer", "TSGENCO", "B.Tech (EEE)", "ENGINEERING", "Khammam", "Yadav", "Purva Bhadrapada", "Kumbha"),
    ("Manoj", "Chowdary", "Pharmacist", "Dr. Reddy's", "M.Pharm", "POST_GRADUATE", "Guntur", "Kamma", "Mula", "Dhanu"),
]  # fmt: skip

GOTHRAMS = ["Bharadwaja", "Kashyapa", "Vasishta", "Kaundinya", "Atreya", "Srivatsa", "Gautama", "Harita"]
FATHER = ["Govt. Employee (Retd.)", "Farmer", "Business", "Bank Manager", "Teacher (Retd.)", "Doctor"]
MOTHER = ["Homemaker", "Teacher", "Homemaker", "Nurse", "Homemaker", "Govt. Employee"]
SIBLINGS = ["1 younger brother", "1 elder sister (married)", "No siblings", "1 elder brother (married)", "2 sisters"]
INCOME = ["6–8 LPA", "8–12 LPA", "12–18 LPA", "18–25 LPA", "25+ LPA"]
COMMUNITIES = ["Reddy", "Velama", "Kamma", "Brahmin", "Goud", "Kapu"]
CITIES = ["Hyderabad", "Bengaluru", "Karimnagar", "Warangal", "USA / NRI"]
# Job type by employer, so every Home category (Software, Government, ...) has samples to show.
SECTOR_BY_EMPLOYER = {
    "Infosys": "SOFTWARE",
    "Microsoft": "SOFTWARE",
    "Swiggy": "SOFTWARE",
    "Google": "SOFTWARE",
    "Meta": "SOFTWARE",
    "Amazon": "SOFTWARE",
    "Deloitte": "PRIVATE",
    "KPMG": "PRIVATE",
    "Studio Lotus": "PRIVATE",
    "Apollo Hospitals": "PRIVATE",
    "L&T": "PRIVATE",
    "Dr. Reddy's": "PRIVATE",
    "Kendriya Vidyalaya": "GOVERNMENT",
    "SBI": "GOVERNMENT",
    "AIIMS": "GOVERNMENT",
    "Telangana Police": "GOVERNMENT",
    "TSGENCO": "GOVERNMENT",
    "Own clinic": "SELF_EMPLOYED",
    "Family business": "BUSINESS",
}


def _sector_and_country(row: tuple) -> tuple[str, str]:
    employer, city = row[3], row[6]
    return SECTOR_BY_EMPLOYER.get(employer, "OTHER"), "USA" if "USA" in city else "India"


def _photo(gender: str, first_name: str) -> bytes:
    prefix = "b" if gender == "FEMALE" else "g"
    return (PHOTOS / f"{prefix}_{first_name.lower().replace(' ', '')}.jpg").read_bytes()


def _profile_values(rng: random.Random, row: tuple, gender: str, phone: str) -> dict:
    name, surname, profession, employer, qualification, field, city, caste, star, rasi = row
    age = rng.randint(24, 31) if gender == "FEMALE" else rng.randint(26, 33)
    born = date.today() - timedelta(days=age * 365 + rng.randint(0, 300))
    height = rng.randint(152, 168) if gender == "FEMALE" else rng.randint(168, 185)
    pref_age = (max(21, age - 6), age - 1) if gender == "MALE" else (age + 1, age + 6)
    return {
        "name": name,
        "surname": surname,
        "gender": gender,
        "profile_for": rng.choice(["SELF", "SELF", "DAUGHTER" if gender == "FEMALE" else "SON"]),
        "date_of_birth": born,
        "height_cm": height,
        "mother_tongue": "Telugu",
        "religion": "HINDU",
        "caste": caste,
        "city": city,
        "job_sector": _sector_and_country(row)[0],
        "country": _sector_and_country(row)[1],
        "marital_status": "NEVER_MARRIED",
        "diet": rng.choice(["VEGETARIAN", "NON_VEGETARIAN", "EGGETARIAN"]),
        "about": f"{profession} at {employer}, from a {rng.choice(['warm', 'close-knit', 'simple'])} family. "
        f"Enjoys {rng.choice(['music', 'travel', 'cooking', 'reading', 'cricket', 'classical dance'])} and "
        f"{rng.choice(['weekend trips', 'temple visits', 'movies', 'yoga', 'photography'])}.",
        "qualification": qualification,
        "education_field": field,
        "college": rng.choice(
            ["JNTU Hyderabad", "Osmania University", "NIT Warangal", "Andhra University", "IIT Madras"]
        ),
        "profession": profession,
        "employed_at": employer,
        "annual_income": rng.choice(INCOME),
        "father_occupation": rng.choice(FATHER),
        "mother_occupation": rng.choice(MOTHER),
        "siblings_details": rng.choice(SIBLINGS),
        "native_place": rng.choice(["Siddipet", "Karimnagar", "Guntur", "Nellore", "Khammam", "Warangal"]),
        "family_type": rng.choice(["NUCLEAR", "JOINT"]),
        "family_values": rng.choice(["TRADITIONAL", "MODERATE", "LIBERAL"]),
        "contact_phone": phone,
        "contact_person": rng.choice(["Mother · ", "Father · ", "Self · "]) + name,
        "nakshatram": star,
        "rasi": rasi,
        "gothram": rng.choice(GOTHRAMS),
        "dosham": rng.choice(["NONE", "NONE", "NONE", "KUJA", "DONT_KNOW"]),
        "time_of_birth": time(rng.randint(4, 22), rng.choice([0, 15, 30, 45])),
        "birthplace": rng.choice(["Hyderabad", "Karimnagar", "Guntur", "Warangal"]),
        "pref_age_min": pref_age[0],
        "pref_age_max": pref_age[1],
        "pref_height_min_cm": 165 if gender == "FEMALE" else 150,
        "pref_height_max_cm": 190 if gender == "FEMALE" else 170,
        "pref_communities": ", ".join(rng.sample(COMMUNITIES, 2)),
        "pref_locations": ", ".join(rng.sample(CITIES, 2)),
        "pref_education": "ENGINEERING, MEDICAL, POST_GRADUATE",
        "pref_marital_status": "NEVER_MARRIED",
    }


def create() -> None:
    rng = random.Random(42)
    db = SessionLocal()
    try:
        if db.scalar(select(User.id).where(User.phone.like(f"{PHONE_PREFIX}%")).limit(1)):
            refresh(db)
            return
        made = 0
        for gender, rows in (("FEMALE", BRIDES), ("MALE", GROOMS)):
            for row in rows:
                made += 1
                phone = f"{PHONE_PREFIX}{made:05d}"
                user = User(role="CUSTOMER", name=f"{row[0]} {row[1]}", phone=phone, status="ACTIVE")
                db.add(user)
                db.flush()
                now = utcnow()
                values = _profile_values(rng, row, gender, phone)
                p = new_profile(
                    db,
                    user_id=user.id,
                    source="SAMPLE",
                    status="APPROVED",
                    terms_accepted_at=now,
                    terms_version="2026-11",
                    submitted_at=now,
                    approved_at=now - timedelta(days=rng.randint(0, 10)),
                    **values,
                )
                data = _photo(gender, row[0])
                key = f"profiles/{p.id}/sample-{secrets.token_hex(8)}.jpg"
                storage.save(key, data)
                db.add(
                    ProfilePhoto(
                        profile_id=p.id, storage_key=key, content_type="image/jpeg", size_bytes=len(data), position=1
                    )
                )
                db.commit()
                log.success("SAMPLE", f"{gender.title()} sample: {user.name} ({p.profile_code})")
        log.success("SAMPLE", f"Added {made} sample profiles with photos. Remove them with --clear.")
    finally:
        db.close()


def refresh(db) -> None:
    """Samples made before job type and country existed: fill those in (Home categories use them)."""
    by_name = {(row[0], row[1]): row for row in BRIDES + GROOMS}
    profiles = db.scalars(select(CustomerProfile).where(CustomerProfile.source == "SAMPLE")).all()
    for p in profiles:
        row = by_name.get((p.name, p.surname))
        if row:
            p.job_sector, p.country = _sector_and_country(row)
    db.commit()
    log.success("SAMPLE", f"Samples already there: refreshed job type and country on {len(profiles)} of them.")


def clear() -> None:
    with engine.begin() as c:
        users = [r[0] for r in c.execute(text("SELECT id FROM users WHERE phone LIKE :p"), {"p": f"{PHONE_PREFIX}%"})]
        profiles = [
            r[0]
            for r in c.execute(
                text("SELECT id FROM customer_profiles WHERE source = 'SAMPLE' OR user_id = ANY(:u)"),
                {"u": users or [0]},
            )
        ]
        u, p = users or [0], profiles or [0]
        keys = [
            r[0] for r in c.execute(text("SELECT storage_key FROM profile_photos WHERE profile_id = ANY(:p)"), {"p": p})
        ]
        for sql in (
            "DELETE FROM contact_views WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM shortlists WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM profile_blocks WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM interests WHERE from_user_id = ANY(:u) OR to_profile_id = ANY(:p)",
            "DELETE FROM profile_photos WHERE profile_id = ANY(:p)",
            "DELETE FROM customer_profiles WHERE id = ANY(:p)",
            "DELETE FROM notifications WHERE user_id = ANY(:u)",
            "DELETE FROM refresh_tokens WHERE user_id = ANY(:u)",
            "DELETE FROM users WHERE id = ANY(:u)",
        ):
            c.execute(text(sql), {"u": u, "p": p})
    for key in keys:
        storage.delete(key)
    log.success(
        "SAMPLE", f"Removed {len(profiles)} sample profiles, {len(users)} sample accounts and {len(keys)} photos."
    )


if __name__ == "__main__":
    clear() if "--clear" in sys.argv else create()
