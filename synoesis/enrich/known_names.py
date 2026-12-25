"""Organisations known under several names, and names that are never an actor. Checked by hand:
a line here makes two spellings one entity."""

from __future__ import annotations

import re

from synoesis.enrich.text import norm_name

# type, shown name, other names
GROUPS: list[tuple[str, str, tuple[str, ...]]] = [
    ("armed_group", "JNIM", (
        "GSIM", "Jama'at Nusrat al-Islam wal-Muslimin", "Jamaat Nusrat al-Islam wal-Muslimin",
        "Jama'at Nasr al-Islam wal Muslimin", "Groupe de soutien à l'islam et aux musulmans",
        "Group for the Support of Islam and Muslims", "جماعة نصرة الإسلام والمسلمين")),
    ("armed_group", "État islamique", (
        "Islamic State", "ISIS", "ISIL", "Daech", "Daesh", "Etat islamique", "داعش", "تنظيم الدولة",
        "تنظيم الدولة الإسلامية", "イスラム国", "伊斯兰国")),
    ("armed_group", "État islamique au Sahel", (
        "EIGS", "ISGS", "Islamic State Sahel Province", "Islamic State in the Greater Sahara", "EI au Sahel")),
    ("armed_group", "Al-Qaïda", ("Al-Qaeda", "Al Qaeda", "Al-Qaida", "القاعدة", "تنظيم القاعدة", "アルカイダ", "基地组织")),
    ("armed_group", "AQMI", ("AQIM", "Al-Qaïda au Maghreb islamique", "Al-Qaeda in the Islamic Maghreb")),
    ("armed_group", "Boko Haram", ("بوكو حرام",)),
    ("armed_group", "Hezbollah", ("Hizbullah", "Hizbollah", "حزب الله", "ヒズボラ", "真主党")),
    ("armed_group", "Hamas", ("حماس", "حركة حماس", "ハマス", "哈马斯", "하마스")),
    ("armed_group", "Houthis", ("Houthi", "Ansar Allah", "الحوثيون", "الحوثيين", "جماعة الحوثي", "フーシ派", "胡塞武装")),
    ("armed_group", "Taliban", ("Talibans", "طالبان", "タリバン", "塔利班")),
    ("armed_group", "Front de libération de l'Azawad", ("FLA", "Azawad Liberation Front", "جبهة تحرير أزواد")),
    ("armed_group", "Forces de soutien rapide", ("Rapid Support Forces", "FSR", "RSF Soudan", "قوات الدعم السريع")),
    ("organization", "ONU", ("Organisation des Nations unies", "United Nations", "Nations unies", "Nations Unies", "الأمم المتحدة", "国連", "联合国", "聯合國", "유엔", "ООН")),
    ("organization", "OTAN", ("NATO", "حلف الناتو", "الناتو", "北约", "北約", "나토", "НАТО")),
    ("organization", "Union européenne", ("European Union", "UE", "EU", "E.U.", "الاتحاد الأوروبي", "欧盟", "歐盟", "EU加盟国", "유럽연합", "Евросоюз", "ЕС")),
    ("organization", "Union africaine", ("African Union", "الاتحاد الأفريقي", "الاتحاد الإفريقي")),
    ("organization", "CEDEAO", ("ECOWAS", "إيكواس")),
    ("organization", "Alliance des États du Sahel", ("AES", "Alliance of Sahel States", "Confédération AES")),
    ("organization", "Ligue arabe", ("Arab League", "جامعة الدول العربية")),
    ("organization", "OMS", ("WHO", "World Health Organization", "Organisation mondiale de la santé", "منظمة الصحة العالمية")),
    ("organization", "FMI", ("IMF", "International Monetary Fund", "صندوق النقد الدولي")),
    ("organization", "OPEP", ("OPEC", "أوبك")),
]  # fmt: skip
SAME: dict[str, tuple[str, str]] = {
    norm_name(name): (kind, shown) for kind, shown, others in GROUPS for name in (shown, *others)
}
# Datasets and sensors quoted as a source: they observe, they do not act.
DATASETS = frozenset(
    norm_name(n)
    for n in (
        "UCDP", "Uppsala Conflict Data Program", "UCDP GED", "ACLED",
        "Armed Conflict Location & Event Data Project", "GDELT", "GDELT Project", "USGS", "EMSC",
        "GDACS", "FIRMS", "NASA FIRMS", "EONET", "PortWatch", "IODA", "OpenSky", "VIEWS", "GeoNames",
    )
)  # fmt: skip
_GENERIC = frozenset(
    norm_name(n)
    for n in (
        "un homme", "une femme", "a man", "a woman", "police", "gouvernement", "government", "armée",
        "army", "parlement", "parliament", "président", "president", "ministre", "minister",
        "le président", "the president", "الجيش", "الحكومة", "الشرطة", "الرئيس", "政府", "警察", "首相",
        "大統領", "军方", "정부", "경찰", "대통령", "premier ministre", "prime minister",
    )
)  # fmt: skip
_LATIN = re.compile(r"[A-Za-zÀ-ÿ]")


# "Un suspect", "two soldiers": someone, but nobody in particular.
_SOMEONE = re.compile(
    r"(?i:un|une|des|deux|trois|quatre|plusieurs|a|an|two|three|several|some)\s+[^\W\d_A-ZÀ-Þ]"
)


def is_actor_name(text: str) -> bool:
    """False for a dataset, a common noun or a text written without any capital."""
    key = norm_name(text)
    if key in DATASETS or key in _GENERIC or _SOMEONE.match(text):
        return False
    return not _LATIN.search(text) or text.lower() != text


def shared_identity(text: str, label: str) -> tuple[str, str] | None:
    """(type, shown name) of a known organisation, whatever the spelling and the script."""
    if label not in ("organization", "armed_group"):
        return None
    return SAME.get(norm_name(text))
