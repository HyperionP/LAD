import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from timetable.generation import recover, work_once


class Command(BaseCommand):
    help = "Виконує завдання автоматичного складання. Запускайте рівно один такий процес."

    def handle(self, *args, **options):
        recover()
        self.stdout.write("Обробник розрахунків запущено.")
        while True:
            close_old_connections()
            if not work_once():
                time.sleep(1)
