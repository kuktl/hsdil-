# ruff: noqa: E501  (the sample tables are easier to read one profile per line)
"""Sample bride and groom profiles with photos, for trying the app's matches.

    python -m scripts.sample_profiles            add 10 brides + 10 grooms (skips if already there)
    python -m scripts.sample_profiles --clear    remove every sample profile and what touched it

Sample accounts use phone numbers 69999 00001-00020 and their profiles are marked
source = SAMPLE, so they're easy to find and remove. Photos are illustrated avatars from
DiceBear ("Avataaars" by Pablo Stanley, free for personal and commercial use), not real people.
"""

import contextlib
import random
import secrets
import sys
from datetime import date, time, timedelta
from urllib.parse import urlencode

import httpx
from sqlalchemy import select, text

from app.database import SessionLocal, engine
from app.integrations import storage
from app.logger import log
from app.models import ProfilePhoto, User, utcnow
from app.modules.profiles.service import new_profile

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

PHONE_PREFIX = "69999"
AVATAR_URL = "https://api.dicebear.com/9.x/avataaars/png"
AVATAR_COMMON = {
    "size": 512,
    "hairColor": "2c1b18,4a312c",
    "eyes": "default,happy",
    "eyebrows": "defaultNatural,default",
    "mouth": "smile,default",
    "accessoriesProbability": 0,
    "skinColor": "d08b5b,ae5d29,edb98a",
}
AVATAR_BRIDE = {
    "top": "straight01,straight02,longButNotTooLong,bun,curvy,bigHair,miaWallace",
    "facialHairProbability": 0,
    "clothing": "shirtScoopNeck,collarAndSweater,blazerAndSweater",
    "clothesColor": "e05a47,ff488e,a7ffc4,ffafb9,ffdeb5",
    "backgroundColor": "f6e7c1,fbe0e0,e8f3d6",
}
AVATAR_GROOM = {
    "top": "shortFlat,shortRound,shortWaved,theCaesarAndSidePart,theCaesar",
    "facialHair": "beardLight,moustacheMagnum,beardMedium",
    "facialHairColor": "2c1b18",
    "facialHairProbability": 50,
    "clothing": "blazerAndShirt,collarAndSweater,shirtCrewNeck",
    "clothesColor": "262e33,25557c,3c4f5c,5199e4",
    "backgroundColor": "dce9f2,e6e6e6,e8f3d6",
}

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


def _avatar(seed: str, look: dict) -> bytes:
    query = urlencode({**AVATAR_COMMON, **look, "seed": seed})
    r = httpx.get(f"{AVATAR_URL}?{query}", timeout=30)
    r.raise_for_status()
    return r.content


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
            log.info("SAMPLE", "Sample profiles are already there. Run with --clear first to recreate them.")
            return
        made = 0
        for gender, rows, look in (("FEMALE", BRIDES, AVATAR_BRIDE), ("MALE", GROOMS, AVATAR_GROOM)):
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
                for position in (1, 2):
                    data = _avatar(f"{row[0]}-{row[1]}-{position}", look)
                    key = f"profiles/{p.id}/sample-{secrets.token_hex(8)}.png"
                    storage.save(key, data)
                    db.add(
                        ProfilePhoto(
                            profile_id=p.id, storage_key=key, content_type="image/png", size_bytes=len(data),
                            position=position,
                        )
                    )  # fmt: skip
                db.commit()
                log.success("SAMPLE", f"{gender.title()} sample: {user.name} ({p.profile_code})")
        log.success("SAMPLE", f"Added {made} sample profiles with photos. Remove them with --clear.")
    finally:
        db.close()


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
