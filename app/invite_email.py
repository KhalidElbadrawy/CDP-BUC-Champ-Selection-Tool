"""The invitation the Change Lead sends from Outlook. Pressing Invite opens a new Outlook message
(through a mailto: link) already addressed to the nominee, with their name and personal link; the
Change Lead reviews it and presses Send.

Outlook only accepts about 2,000 characters through a mailto: link, and Arabic text grows about
six times when it is put into a link, so each draft is in one language. Keep the wording short.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

MAILTO_LIMIT = 1900  # stay under Outlook's ~2,000-character limit for mailto: links

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

SUBJECT = {
    "en": "Your CDP Business User Champion assessment",
    "ar": "دعوة لتقييم أبطال المنصات الرقمية",
}


def _date(iso: str, lang: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {AR_MONTHS[d.month - 1]} {d.year}" if lang == "ar" else f"{d.day} {d.strftime('%B')} {d.year}"


def _body(lang: str, name: str, initiative: str, link: str, when: str) -> str:
    if lang == "ar":
        about = f" ({initiative})" if initiative else ""
        return (f"عزيزي/عزيزتي {name}،\n\n"
                f"تم ترشيحك ضمن القائمة المختصرة لأبطال مستخدمي الأعمال{about}.\n\n"
                "الخطوة التالية تقييم «نافذة الإطلاق» (نحو 35 دقيقة). افتح رابطك الشخصي:\n"
                f"{link}\n\n"
                f"الرابط خاص بك وينتهي في {when}. للأسئلة أو لطلب وقت إضافي، رُدّ على هذه الرسالة.\n\n"
                "مع التحية،\n")
    about = f" for {initiative}" if initiative else ""
    return (f"Dear {name},\n\n"
            f"Congratulations: you have been shortlisted as a possible CDP Business User Champion{about}.\n\n"
            "The next step is a short online assessment called LAUNCH WINDOW. It takes about 35 minutes, "
            "in English or Arabic. Please open your personal link:\n"
            f"{link}\n\n"
            f"This link is for you only and expires on {when}. Your progress is saved if you need to stop. "
            "If you have questions or need extra time, just reply to this email.\n\n"
            "Kind regards,\n")


def draft(name: str, initiative: str, link: str, expires_iso: str, lang: str = "en", to: str = "") -> tuple[str, str]:
    """Returns (subject, body) for one language, short enough for a mailto: link.
    A very long name or initiative title is the first thing left out if the message would not fit."""
    when = _date(expires_iso, lang)
    body = _body(lang, name, initiative, link, when)
    if len(mailto(to, SUBJECT[lang], body)) > MAILTO_LIMIT:
        body = _body(lang, name, "", link, when)
    return SUBJECT[lang], body


def _enc(text: str) -> str:
    return quote(text.replace("\r\n", "\n").replace("\n", "\r\n"), safe="")


def mailto(to: str, subject: str, body: str) -> str:
    """Opens a new message in the default mail app (Outlook on most work computers)."""
    return f"mailto:{quote(to or '', safe='@')}?subject={_enc(subject)}&body={_enc(body)}"


def outlook_web(to: str, subject: str, body: str) -> str:
    """The same new message in Outlook on the web (Microsoft 365 work accounts)."""
    return (f"https://outlook.office.com/mail/deeplink/compose?to={quote(to or '', safe='@')}"
            f"&subject={_enc(subject)}&body={_enc(body)}")
