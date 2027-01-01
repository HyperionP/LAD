# LAD · School timetable

**English** · [Українська](README.uk.md)

**LAD (Lesson Allocation Dashboard)** is a web application for building a school timetable automatically, editing it by hand and publishing it. The interface is in Ukrainian by default and can be switched to English. The first version is designed for one school with a weekly timetable.

**Status: first working version, ready for a pilot.** Everything described below works. It has not yet been tested on the data of a real school.

| Folder | Contents |
| --- | --- |
| [web](web/README.md) | The web application: how to run it, install it on a server and work with the timetable. |
| [solver](solver/README.md) | The module that builds timetables automatically. |
| `index.html` | The original prototype with demo data, in Ukrainian only. |

## Features of the first version

- **Reference data and workload.** Classes, groups, teachers, subjects, rooms, lessons per week and availability.
- **Automatic scheduling.** Lessons are assigned to times and rooms with regard to when teachers, classes and groups are busy. A lesson can require a particular room, or allow a choice by type, equipment and capacity.
- **Weekly timetable editor.** View by class, teacher or room, move lessons by hand with clash checks, and lock lessons before scheduling again.
- **Daily substitutions.** Record an absence, choose from ranked substitutes and print the change sheet.
- **Drafts and publishing.** The scheduler checks the timetable before publishing it. The published timetable can be viewed on a phone and printed.

## Roles

| Role | Access |
| --- | --- |
| Administrator | Users, roles and school settings. |
| Scheduler | Reference data, workload, automatic scheduling, editing, publishing and substitutions. |
| Teacher | Their own published timetable and substitutions. |
| Pupils and parents | The published class timetable, if the school allows it. |

## Development plan

[PLAN.md](PLAN.md) (in Ukrainian) holds the agreed rules, an analysis of the features of the “Rector” program, the scheduling rules, the interface concept, the proposed technical stack and the pilot criteria. Excel import and export and access for agents (MCP and HTTP API) already work and are described in [web/README.md](web/README.md).
