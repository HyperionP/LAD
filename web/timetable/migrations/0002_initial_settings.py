from datetime import time

from django.db import migrations

BELLS = ["08:30-09:15", "09:25-10:10", "10:25-11:10", "11:25-12:10", "12:25-13:10", "13:20-14:05", "14:15-15:00"]


def fill(apps, schema_editor):
    apps.get_model("timetable", "SchoolSettings").objects.create(pk=1)
    Bell = apps.get_model("timetable", "Bell")
    for bell in BELLS:
        start, end = map(time.fromisoformat, bell.split("-"))
        Bell.objects.create(start=start, end=end)


class Migration(migrations.Migration):
    dependencies = [("timetable", "0001_initial")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
