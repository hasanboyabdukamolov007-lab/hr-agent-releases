"""Nomzod bosqichlari (pipeline)."""

STAGES: dict[str, str] = {
    "lead": "Topilgan",
    "new": "Yangi",
    "screening": "Skrining",
    "testing": "Test",
    "shortlisted": "Saralangan",
    "reserve": "Zaxira",
    "interview": "Suhbat belgilangan",
    "hired": "Ishga olindi",
    "rejected": "Rad etilgan",
    "declined": "Voz kechdi",
    "unresponsive": "Javob bermadi",
    "not_candidate": "Nomzod emas",
}

# Agent hali suhbat olib borayotgan bosqichlar
IN_PROGRESS = {"new", "screening", "testing"}
# Baholash yakunlangan bosqichlar (agent faqat savollarga javob beradi)
EVALUATED = {"shortlisted", "reserve", "rejected"}
# Agent umuman javob bermaydigan bosqichlar
SILENT = {"not_candidate"}
# Voronka uchun tartib
ORDER = ["lead", "new", "screening", "testing", "shortlisted", "interview", "hired",
         "reserve", "rejected", "declined", "unresponsive", "not_candidate"]


def label(stage: str | None) -> str:
    return STAGES.get(stage or "", stage or "—")
