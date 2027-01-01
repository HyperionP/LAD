"""Interface languages. Ukrainian is the source language and the default; English
comes from locale/en, and from `lad_solver.Text` for messages of the solver."""

from django.conf import settings
from django.utils import translation
from django.utils.cache import patch_vary_headers


def middleware(get_response):
    """The language a visitor chose. Browser settings are ignored on purpose, so that
    everybody starts in Ukrainian."""
    def respond(request):
        language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if language not in dict(settings.LANGUAGES):
            language = settings.LANGUAGE_CODE
        with translation.override(language):
            response = get_response(request)
        patch_vary_headers(response, ["Cookie"])
        return response
    return respond


def english() -> bool:
    return translation.get_language() == "en"


def local(text) -> str:
    """Text in the current language: a solver message, the same message as stored by
    `stored`, or a Ukrainian text from our own catalogue."""
    if not text:
        return ""
    if isinstance(text, dict):
        return text["en" if english() else "uk"]
    if hasattr(text, "en"):
        return text.en if english() else str(text)
    return translation.gettext(text)


def stored(text) -> dict | str:
    """A message for the database, to be read in either language."""
    return {"uk": str(text), "en": text.en} if hasattr(text, "en") else text


def versions(text) -> list[str]:
    """Our text in every language, for reading what people typed or exported."""
    with translation.override(settings.LANGUAGE_CODE):
        source = str(text)
    found = [source]
    for language, _ in settings.LANGUAGES:
        with translation.override(language):
            found.append(translation.gettext(source))
    return list(dict.fromkeys(found))


def number(text) -> str:
    """A number with the decimal mark of the current language."""
    return str(text) if english() else str(text).replace(".", ",")
