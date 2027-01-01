# LAD · Automatic scheduling

**English** · [Українська](README.uk.md)

A separate Python module that builds a weekly timetable with Google OR-Tools CP-SAT. It does not depend on the web application that uses it.

## Running

You need [uv](https://docs.astral.sh/uv/). Run the commands in the `solver` folder.

```bash
uv run python -m lad_solver --class 7-А
```

The class name uses the Ukrainian letter `А`. Without `--class` all classes are printed. `--seconds` changes the search time limit (30 by default). The output of this command is in Ukrainian.

```bash
uv run pytest
```

## Structure

| File | Purpose |
| --- | --- |
| `lad_solver/model.py` | Classes and groups, teachers, rooms, workload, locked lessons. Texts in two languages (`Text`). |
| `lad_solver/check.py` | Checks the mandatory conditions and counts unmet wishes. It does not depend on the algorithm, so it also serves manual edits and publishing. |
| `lad_solver/precheck.py` | Looks for obvious contradictions before the search. |
| `lad_solver/solve.py` | The search, and the explanation of contradictory conditions. |
| `lad_solver/changes.py` | Compares two timetables and sets the price of changes. |
| `lad_solver/sample.py` | An invented school: 12 classes, 25 teachers, 416 lessons a week. |

## Result

- `SOLVED`: a timetable was built and all mandatory conditions are met. `optimal` tells whether it is proven that no better one exists.
- `INFEASIBLE`: the conditions are proven contradictory. `problems` names the teachers, classes, rooms or locked lessons involved.
- `TIME_LIMIT`: no timetable was found in the time given, but a contradiction was not proven either.

Messages in `problems` are in Ukrainian; the English version is in `message.en`.

## Fewest changes

`solve(school, previous=lessons)` repairs an existing timetable instead of building a new one. The previous lessons may break conditions, be incomplete or include extra ones. In order of importance:

1. Mandatory conditions and locked lessons.
2. As few moves to another time as possible. A gap for a class weighs as much as three moves (`MOVES_PER_CLASS_GAP`); this value must be confirmed with the scheduler.
3. As few room changes as possible.
4. The ordinary wishes.

Here `optimal` means the changes are proven to be the fewest. `compare(before, after)` shows moved, added and removed lessons and room changes.

## Groups

Groups of one split always study at the same time, possibly different subjects: one has computer science while the other has technology. They must have the same total number of lessons, otherwise the check reports it before the search. Groups of different splits, for example for English and for computer science, never study at the same time because they may share pupils.

## Wishes

The algorithm reduces the sum of penalties. The weights are set in `Quality.WEIGHTS` in `check.py` and must be confirmed with the scheduler.

| Wish not met | Weight |
| --- | --- |
| A gap for a class | 10 |
| An extra lesson of the same subject in a day | 5 |
| A free lesson at the start of a class's day | 3 |
| A gap for a teacher | 2 |
| An undesired hour for a teacher | 2 |
| A lesson outside the preferred room | 1 |

## Weeks, double lessons and the daily limit

- `per_week` is the number of lessons held every week, `alternate` the number held every other week. The algorithm chooses the odd or the even week unless the lesson is locked.
- `doubles` and `alternate_doubles` say how many of these lessons form pairs.
- `max_per_day` is the most lessons a class may have in a day.

If the school has lessons every other week, gaps, late starts and uneven days are counted over two weeks.

## Not supported yet

Two shifts, and lessons shared by several classes. Testing on the data of a real school is still ahead.
