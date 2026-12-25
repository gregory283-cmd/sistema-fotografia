from django.core.management.base import BaseCommand, CommandError

from apps.catalog.services import fetch_bcv_rate


class Command(BaseCommand):
    help = "Sincroniza BCV con fuente alternativa y conserva la tasa manual."

    def handle(self, *args, **options):
        try:
            record = fetch_bcv_rate()
        except ValueError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"{record.value_date}: {record.rate} VES/USD ({record.source})")