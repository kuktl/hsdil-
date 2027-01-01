from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from app.modules.common import CamelModel, Phone


def _text(max_len: int):
    def check(v: str) -> str:
        v = " ".join(str(v).split())
        if not v:
            raise ValueError("This field can't be empty")
        if len(v) > max_len:
            raise ValueError(f"At most {max_len} characters")
        return v

    return Annotated[str, AfterValidator(check)]


def _date_of_birth(v: date) -> date:
    today = date.today()
    age = today.year - v.year - ((today.month, today.day) < (v.month, v.day))
    if age < 18:
        raise ValueError("Must be at least 18 years old")
    if age > 80:
        raise ValueError("Check the date of birth")
    return v


Short, Text100, Text150 = _text(50), _text(100), _text(150)
Text300, Text500, Text1000 = _text(300), _text(500), _text(1000)
Gender = Literal["MALE", "FEMALE"]
MaritalStatus = Literal["NEVER_MARRIED", "DIVORCED", "WIDOWED", "AWAITING_DIVORCE"]
Religion = Literal[
    "HINDU", "MUSLIM", "CHRISTIAN", "SIKH", "JAIN", "BUDDHIST", "PARSI", "JEWISH", "NO_RELIGION", "OTHERS"
]  # fmt: skip
ProfileStatus = Literal["DRAFT", "APPROVED", "REJECTED", "HIDDEN"]
ProfileFor = Literal["SELF", "SON", "DAUGHTER", "BROTHER", "SISTER", "RELATIVE"]
Diet = Literal["VEGETARIAN", "EGGETARIAN", "NON_VEGETARIAN"]
FamilyType = Literal["NUCLEAR", "JOINT"]
FamilyValues = Literal["TRADITIONAL", "MODERATE", "LIBERAL"]
EducationField = Literal["ENGINEERING", "MEDICAL", "MBA_CA", "POST_GRADUATE", "GRADUATE", "OTHER"]
Dosham = Literal["NONE", "KUJA", "DONT_KNOW"]
JobSector = Literal["SOFTWARE", "GOVERNMENT", "BUSINESS", "SELF_EMPLOYED", "AGRICULTURE", "PRIVATE", "OTHER"]


class ProfileFields(CamelModel):
    surname: Text100 | None = None
    name: Text100 | None = None
    gender: Gender | None = None
    date_of_birth: Annotated[date, AfterValidator(_date_of_birth)] | None = None
    time_of_birth: time | None = Field(None, description="Optional, for horoscope matching. e.g. 14:35")
    birthplace: Text100 | None = None
    height_cm: int | None = Field(None, ge=120, le=230, description="Height in centimetres")
    nakshatram: Short | None = None
    rasi: Short | None = None
    sign: Short | None = None
    complexion: Short | None = None
    fairness: Short | None = None
    marital_status: MaritalStatus | None = None
    religion: Religion | None = None
    caste: Text100 | None = None
    sub_caste: Text100 | None = None
    gothram: Text100 | None = None
    city: Text100 | None = None
    state: Text100 | None = Field(None, description="State or province")
    country: Text100 | None = Field(None, description="Country they live in; anything but India shows as NRI")
    employed_at: Text150 | None = None
    qualification: Text150 | None = None
    annual_income: Short | None = Field(None, description='A range as text, e.g. "6-8 LPA"')
    profession: Text150 | None = None
    job_sector: JobSector | None = None
    current_address: Text300 | None = None
    father_name: Text150 | None = None
    father_occupation: Text150 | None = None
    mother_name: Text150 | None = None
    mother_occupation: Text150 | None = None
    siblings_count: int | None = Field(None, ge=0, le=20)
    siblings_details: Text500 | None = Field(None, description="Names and marital status of siblings")
    native_place: Text150 | None = None
    family_address: Text300 | None = None
    contact_phone: Phone | None = None
    preference_1: Text1000 | None = None
    preference_2: Text1000 | None = None
    profile_for: ProfileFor | None = None
    mother_tongue: Short | None = None
    diet: Diet | None = None
    about: Text1000 | None = None
    family_type: FamilyType | None = None
    family_values: FamilyValues | None = None
    contact_person: Text100 | None = Field(None, description='Who answers the contact number, e.g. "Mother · Lakshmi"')
    education_field: EducationField | None = None
    college: Text150 | None = None
    dosham: Dosham | None = None
    horoscope_private: bool | None = Field(None, description="Horoscope only for families I accepted")
    pref_age_min: int | None = Field(None, ge=18, le=80)
    pref_age_max: int | None = Field(None, ge=18, le=80)
    pref_height_min_cm: int | None = Field(None, ge=120, le=230)
    pref_height_max_cm: int | None = Field(None, ge=120, le=230)
    pref_communities: Text300 | None = Field(None, description="Comma separated, e.g. Agarwal, Nair")
    pref_locations: Text300 | None = Field(None, description="Cities, states or countries, e.g. Kerala, USA")
    pref_religions: _text(200) | None = Field(None, description="Comma separated religions, e.g. HINDU, JAIN")
    pref_mother_tongues: Text300 | None = Field(None, description="Comma separated, e.g. Hindi, Marathi")
    pref_education: _text(200) | None = Field(None, description="Comma separated education fields")
    pref_marital_status: Text100 | None = Field(None, description="Comma separated marital statuses")

    model_config = {
        "json_schema_extra": {
            "example": {
                "surname": "Ginna",
                "name": "Bindhu Madhavi",
                "gender": "FEMALE",
                "dateOfBirth": "1998-03-14",
                "timeOfBirth": "06:45",
                "birthplace": "Pune",
                "heightCm": 160,
                "nakshatram": "Rohini",
                "rasi": "Vrishabha",
                "sign": "Taurus",
                "complexion": "Wheatish",
                "fairness": "Fair",
                "maritalStatus": "NEVER_MARRIED",
                "religion": "HINDU",
                "caste": "Maratha",
                "employedAt": "Infosys",
                "qualification": "B.Tech",
                "annualIncome": "6-8 LPA",
                "profession": "Software Engineer",
                "currentAddress": "Baner, Pune",
                "fatherName": "Ramesh Ginna",
                "fatherOccupation": "Business",
                "motherName": "Lakshmi Ginna",
                "motherOccupation": "Homemaker",
                "siblingsCount": 1,
                "siblingsDetails": "Brother Sai, married",
                "nativePlace": "Nashik",
                "familyAddress": "College Road, Nashik",
                "contactPhone": "9876543210",
                "preference1": "Educated, settled in Pune or abroad",
                "preference2": "Same community preferred",
            }
        }
    }


class AcceptTermsIn(CamelModel):
    version: str = Field("2026-11", min_length=1, max_length=20, description="Which Terms text was shown")


class StatusIn(CamelModel):
    status: Literal["APPROVED", "REJECTED", "HIDDEN"]
    note: str | None = Field(None, max_length=255, description="Required when rejecting: tell the person why")

    @model_validator(mode="after")
    def _reason_for_rejecting(self):
        if self.status == "REJECTED" and not (self.note and self.note.strip()):
            raise ValueError("Give a reason when rejecting, so the person knows what to fix")
        return self

    model_config = {"json_schema_extra": {"example": {"status": "REJECTED", "note": "Please add a clear face photo"}}}


class PhotoOut(CamelModel):
    id: int
    position: int
    content_type: str
    size_bytes: int
    url: str


class ProfileOut(ProfileFields):
    id: int
    profile_code: str
    status: ProfileStatus
    status_note: str | None
    source: str
    user_id: int | None
    photos: list[PhotoOut]
    has_horoscope: bool = Field(description="A horoscope file was uploaded")
    missing_fields: list[str]
    is_complete: bool
    terms_accepted_at: datetime | None
    submitted_at: datetime | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProfileResponse(CamelModel):
    profile: ProfileOut


class ProfileRow(CamelModel):
    id: int
    profile_code: str
    status: str
    source: str
    surname: str | None
    name: str
    gender: str | None
    date_of_birth: date | None
    religion: str | None
    caste: str | None
    current_address: str | None
    contact_phone: str | None
    photo_count: int
    has_login: bool
    created_at: datetime


class ProfileList(CamelModel):
    data: list[ProfileRow]
    page: int
    limit: int
    total: int
