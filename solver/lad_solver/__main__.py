"""Schedule the sample school: python -m lad_solver [--class 7-А]"""

import argparse
import time

from .model import WEEK_NAMES, School
from .sample import sample_school
from .solve import Status, solve


def show(school: School, lessons, class_id: str):
    print(f"\n{class_id}")
    for d, day in enumerate(school.days):
        print(f"  {day}")
        for p in range(school.periods):
            here = [
                (school.requirement[x.requirement_id], x) for x in lessons
                if x.slot == (d, p) and school.requirement[x.requirement_id].class_id == class_id
            ]
            text = " | ".join(
                f"{r.subject}{f' ({r.group_id})' if r.group_id else ''}, {r.teacher_id}, {x.room_id}"
                + (f" [{WEEK_NAMES[x.week]} тиждень]" if x.week is not None else "") for r, x in here
            )
            print(f"    {p + 1}. {text or '—'}")


def main():
    school = sample_school()
    parser = argparse.ArgumentParser(description="Скласти розклад для вигаданої школи")
    parser.add_argument("--seconds", type=float, default=30, help="ліміт часу пошуку")
    parser.add_argument("--class", dest="class_id", choices=[c.id for c in school.classes], help="лише один клас")
    args = parser.parse_args()

    started = time.monotonic()
    result = solve(school, seconds=args.seconds)
    elapsed = time.monotonic() - started
    if result.status is Status.TIME_LIMIT:
        raise SystemExit(f"За {elapsed:.0f} с розклад не знайдено, але й несумісність умов не доведено.")
    if result.status is Status.INFEASIBLE:
        raise SystemExit("Скласти розклад неможливо:\n" + "\n".join(f"- {p.message}" for p in result.problems))

    for c in school.classes:
        if args.class_id in (None, c.id):
            show(school, result.lessons, c.id)
    q = result.quality
    print(f"\nРозставлено уроків: {len(result.lessons)}. Накладок немає. Час: {elapsed:.1f} с.")
    print("Кращого варіанта не існує." if result.optimal else "Час вичерпано: можливий кращий варіант.")
    print(f"Вікна класів: {q.class_gaps}, пізні початки: {q.late_starts}, вікна вчителів: {q.teacher_gaps}, "
          f"нерівномірні дні: {q.crowded_days}, небажані години: {q.undesired_hours}, "
          f"не в бажаному кабінеті: {q.other_rooms}.")


if __name__ == "__main__":
    main()
