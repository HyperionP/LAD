"""The whole week of all teachers on one sheet: a row per teacher, a column per lesson."""

from collections import Counter, defaultdict

from django.utils.translation import gettext_lazy as _

from .languages import local
from .models import natural

# Enough common names to tell "Коваль Олена" from "Олена Коваль".
GIVEN_NAMES = frozenset("""
алла аліна анастасія ангеліна анжела анна антоніна валентина валерія вероніка вікторія віра галина ганна дарина дарія
діана євгенія євдокія зінаїда зоя інга інна ірина катерина кароліна клавдія кристина лариса леся лідія ліда лілія любов
людмила майя маргарита марина марія марта мирослава надія наталія наталя ніна оксана олександра олена олеся ольга поліна
раїса регіна роксолана руслана світлана соломія софія сніжана стефанія таїсія тамара тетяна уляна христина юлія яна
ярослава
анатолій андрій антон аркадій арсен артем артур богдан борис вадим валентин валерій василь віктор віталій владислав
володимир вячеслав в’ячеслав геннадій георгій григорій данило денис дмитро едуард євген захар іван ігор ілля йосип
кирило костянтин леонід максим марко мар’ян матвій микита микола мирослав михайло назар назарій олег олександр олексій
орест остап павло петро роман ростислав руслан святослав семен сергій станіслав степан тарас тимофій тимур федір юліан
юрій яків ярослав
""".split())
PATRONYMICS = ("ович", "йович", "евич", "івна", "ївна", "лліч", "ьмич", "кович")


def short_name(full: str) -> str:
    """"Олена Петрівна Коваль" and "Коваль Олена Петрівна" -> "Коваль О.П."

    Two words are read as the given name first, as the form asks, unless only the
    second one is a known given name. Anything unclear stays as it was entered.
    """
    words = full.replace("'", "’").replace("ʼ", "’").split()
    if "." in full or not 2 <= len(words) <= 3:
        return full
    if len(words) == 3:
        if words[2].casefold().endswith(PATRONYMICS):
            surname, *given = words
        elif words[1].casefold().endswith(PATRONYMICS):
            *given, surname = words
        else:
            return full
    else:
        first, second = (word.casefold() in GIVEN_NAMES for word in words)
        surname, given = (words[0], words[1:]) if second and not first else (words[1], words[:1])
    return f"{surname} {''.join(f'{word[0].upper()}.' for word in given)}"


def summary(data: dict) -> dict:
    """`data` is a draft state or a publication. A cell is a list of lines: empty,
    one class, or two of them for the odd and the even week."""
    found = defaultdict(lambda: defaultdict(dict))
    for x in data["lessons"]:
        for week in (0, 1) if x["week"] is None else (x["week"],):
            found[x["teacher"]][x["day"], x["period"]][week] = x["class"]
    # Late lessons that nobody has would only make the columns narrower.
    periods = max((x["period"] + 1 for x in data["lessons"]), default=0)

    short = {name: short_name(name) for name in found}
    same = Counter(short.values())
    rows, alternating = [], False
    for name, slots in found.items():
        cells = []
        for day in range(len(data["days"])):
            for period in range(periods):
                weeks = slots.get((day, period), {})
                lines = [weeks.get(0, "—"), weeks.get(1, "—")] if weeks else []
                if len(set(lines)) == 1:
                    lines = lines[:1]
                alternating |= len(lines) == 2
                cells.append(lines)
        rows.append({"name": short[name] if same[short[name]] == 1 else name, "full": name, "cells": cells})
    rows.sort(key=lambda row: natural(row["name"]))
    return {"days": [local(day) for day in data["days"]], "periods": periods, "rows": rows, "alternating": alternating,
            "dense": len(data["days"]) * periods > 36}


WEEKS_NOTE = _("Дві позначки в клітинці: угорі — непарний тиждень, унизу — парний.")
