"""Ashtakoota (guna) matching: the 36-point horoscope match families ask for.

Works from each person's nakshatram (birth star) and rasi (moon sign) as typed in the profile;
spellings vary a lot (Magha / Makha / Makham), so names are normalised before lookup. When
only the nakshatram is known, its first quarter's rasi is used.
"""

import re

NAKSHATRAS = [
    ("Ashwini", "aswini ashwini asvini aswathi"),
    ("Bharani", "bharani"),
    ("Krittika", "krittika krithika kruthika karthigai kritika karthika"),
    ("Rohini", "rohini"),
    ("Mrigashira", "mrigashira mrigasira mrugasira mrigasheersha makayiram mrigasheersham mrigashirsha"),
    ("Ardra", "ardra arudra aridra thiruvathira thiruvadhirai"),
    ("Punarvasu", "punarvasu punarpoosam punarvas"),
    ("Pushya", "pushya pushyami poosam pooyam pushyam"),
    ("Ashlesha", "ashlesha aslesha ayilyam ashlesh slesha"),
    ("Magha", "magha makha makham magam"),
    ("Purva Phalguni", "purvaphalguni poorvaphalguni pubba pooram purva phalguni"),
    ("Uttara Phalguni", "uttaraphalguni utharaphalguni uttara uthara uthiram uttaram"),
    ("Hasta", "hasta hastha hastam hastham atham"),
    ("Chitra", "chitra chitta chithirai chitha chithra"),
    ("Swati", "swati swathi svati chothi"),
    ("Vishakha", "vishakha visakha vishaka visakam vishakam"),
    ("Anuradha", "anuradha anusham anizham"),
    ("Jyeshtha", "jyeshtha jyeshta jyesta kettai triketta jyeshta"),
    ("Mula", "mula moola moolam mulam"),
    ("Purva Ashadha", "purvaashadha poorvashada purvashada pooradam purvashadha poorvashadha"),
    ("Uttara Ashadha", "uttaraashadha uttarashada utharashada uthradam uttarashadha"),
    ("Shravana", "shravana sravana sravanam thiruvonam shravanam"),
    ("Dhanishta", "dhanishta dhanishtha danishta avittam dhanista"),
    ("Shatabhisha", "shatabhisha satabhisha shatabhishak sathayam satabhisham shatataraka"),
    ("Purva Bhadrapada", "purvabhadrapada poorvabhadra purvabhadra pooraattathi poorvabhadrapada"),
    ("Uttara Bhadrapada", "uttarabhadrapada uttarabhadra utharabhadra uthrattathi uttarabhadrapada"),
    ("Revati", "revati revathi revathy"),
]

RASIS = [
    ("Mesha", "mesha mesham aries"),
    ("Vrishabha", "vrishabha vrushabham vrishabham rishabam taurus"),
    ("Mithuna", "mithuna mithunam gemini"),
    ("Karka", "karka karkataka karkatakam kataka katakam cancer"),
    ("Simha", "simha simham leo"),
    ("Kanya", "kanya kanni virgo"),
    ("Tula", "tula thula thulam libra"),
    ("Vrischika", "vrischika vruschikam vrischikam viruchigam scorpio"),
    ("Dhanu", "dhanu dhanus dhanusu sagittarius"),
    ("Makara", "makara makaram capricorn"),
    ("Kumbha", "kumbha kumbham aquarius"),
    ("Meena", "meena meenam pisces"),
]


def _key(text: str) -> str:
    s = re.sub(r"[^a-z]", "", text.lower())
    for a, b in (("th", "t"), ("dh", "d"), ("sh", "s"), ("kh", "k"), ("bh", "b"), ("ph", "p"), ("ee", "i"),
                 ("oo", "u"), ("aa", "a"), ("w", "v"), ("ch", "c")):  # fmt: skip
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def _index(table: list[tuple[str, str]], text: str | None) -> int | None:
    if not text:
        return None
    aliases = {_key(a): i for i, (_, names) in enumerate(table) for a in names.split()}
    whole = _key(text)
    if whole in aliases:
        return aliases[whole]
    # "Kanya (Virgo)", "Uttara Bhadra 2nd pada": try each word, then pairs of words
    words = [w for w in re.split(r"[^A-Za-z]+", text) if w]
    for i in range(len(words) - 1):
        k = _key(words[i] + words[i + 1])
        if k in aliases:
            return aliases[k]
    for w in words:
        k = _key(w)
        if k in aliases:
            return aliases[k]
    return None


def nakshatra_index(text: str | None) -> int | None:
    return _index(NAKSHATRAS, text)


def rasi_index(text: str | None) -> int | None:
    return _index(RASIS, text)


def _rasi_of(nak: int) -> int:
    return (nak * 4) // 9  # each rasi spans 9 quarters (padas); use the star's first quarter


# Varna rank by rasi: Brahmin 4 (Karka, Vrischika, Meena), Kshatriya 3, Vaishya 2, Shudra 1
_VARNA = [3, 2, 1, 4, 3, 2, 1, 4, 3, 2, 1, 4]
# Vashya group by rasi: 0 quadruped, 1 human, 2 water, 3 wild, 4 insect
_VASHYA = [0, 0, 1, 2, 3, 1, 1, 4, 1, 0, 1, 2]
_VASHYA_POINTS = [
    [2, 1, 1, 0.5, 1],
    [1, 2, 0.5, 0, 1],
    [1, 0.5, 2, 1, 1],
    [0.5, 0, 1, 2, 0],
    [1, 1, 1, 0, 2],
]
# Yoni animal by nakshatra
_YONI = [
    "horse", "elephant", "sheep", "serpent", "serpent", "dog", "cat", "sheep", "cat", "rat", "rat", "cow",
    "buffalo", "tiger", "buffalo", "tiger", "deer", "deer", "dog", "monkey", "mongoose", "monkey", "lion",
    "horse", "lion", "cow", "elephant",
]  # fmt: skip
_YONI_ENEMIES = {
    frozenset(p) for p in (("horse", "buffalo"), ("elephant", "lion"), ("sheep", "monkey"), ("serpent", "mongoose"),
                           ("dog", "deer"), ("cat", "rat"), ("cow", "tiger"))
}  # fmt: skip
# Rasi lords and natural friendships
_LORD = [
    "Mars",
    "Venus",
    "Mercury",
    "Moon",
    "Sun",
    "Mercury",
    "Venus",
    "Mars",
    "Jupiter",
    "Saturn",
    "Saturn",
    "Jupiter",
]
_FRIENDS = {
    "Sun": ({"Moon", "Mars", "Jupiter"}, {"Venus", "Saturn"}),
    "Moon": ({"Sun", "Mercury"}, set()),
    "Mars": ({"Sun", "Moon", "Jupiter"}, {"Mercury"}),
    "Mercury": ({"Sun", "Venus"}, {"Moon"}),
    "Jupiter": ({"Sun", "Moon", "Mars"}, {"Mercury", "Venus"}),
    "Venus": ({"Mercury", "Saturn"}, {"Sun", "Moon"}),
    "Saturn": ({"Mercury", "Venus"}, {"Sun", "Moon", "Mars"}),
}
# Gana by nakshatra: 0 Deva, 1 Manushya, 2 Rakshasa
_GANA = [0, 1, 2, 1, 0, 1, 0, 0, 2, 2, 1, 1, 0, 2, 0, 2, 0, 2, 2, 1, 1, 0, 2, 2, 1, 1, 0]
_GANA_POINTS = [[6, 6, 1], [5, 6, 0], [1, 0, 6]]  # [groom][bride]
# Nadi by nakshatra: 0 Adi, 1 Madhya, 2 Antya
_NADI = [0, 1, 2, 2, 1, 0, 0, 1, 2, 2, 1, 0, 0, 1, 2, 2, 1, 0, 0, 1, 2, 2, 1, 0, 0, 1, 2]


def _relation(a: str, b: str) -> str:
    friends, enemies = _FRIENDS[a]
    return "friend" if b in friends else "enemy" if b in enemies else "neutral"


def _maitri(a: str, b: str) -> float:
    if a == b:
        return 5
    pair = sorted([_relation(a, b), _relation(b, a)])
    return {
        ("friend", "friend"): 5,
        ("friend", "neutral"): 4,
        ("neutral", "neutral"): 3,
        ("enemy", "friend"): 1,
        ("enemy", "neutral"): 0.5,
        ("enemy", "enemy"): 0,
    }[tuple(pair)]


def _tara(from_nak: int, to_nak: int) -> bool:
    return ((to_nak - from_nak) % 27 + 1) % 9 not in (3, 5, 7)


def gunas(groom_nak: str | None, groom_rasi: str | None, bride_nak: str | None, bride_rasi: str | None) -> float | None:
    """Points out of 36, or None when either birth star is missing or not recognised."""
    gn, bn = nakshatra_index(groom_nak), nakshatra_index(bride_nak)
    if gn is None or bn is None:
        return None
    gr = rasi_index(groom_rasi)
    br = rasi_index(bride_rasi)
    gr = _rasi_of(gn) if gr is None else gr
    br = _rasi_of(bn) if br is None else br

    varna = 1 if _VARNA[gr] >= _VARNA[br] else 0
    vashya = _VASHYA_POINTS[_VASHYA[gr]][_VASHYA[br]]
    good = _tara(bn, gn) + _tara(gn, bn)
    tara = {2: 3, 1: 1.5, 0: 0}[good]
    ya, yb = _YONI[gn], _YONI[bn]
    yoni = 4 if ya == yb else 0 if frozenset((ya, yb)) in _YONI_ENEMIES else 2
    maitri = _maitri(_LORD[gr], _LORD[br])
    gana = _GANA_POINTS[_GANA[gn]][_GANA[bn]]
    distance = (gr - br) % 12 + 1
    bhakoot = 0 if distance in (2, 12, 5, 9, 6, 8) else 7
    nadi = 0 if _NADI[gn] == _NADI[bn] else 8
    return varna + vashya + tara + yoni + maitri + gana + bhakoot + nadi


def for_pair(a, b) -> float | None:
    """Gunas between two profiles (any order); needs to know who is the groom."""
    groom, bride = (a, b) if a.gender == "MALE" else (b, a)
    return gunas(groom.nakshatram, groom.rasi, bride.nakshatram, bride.rasi)
