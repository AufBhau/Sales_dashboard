from django.core.management.base import BaseCommand, CommandError

from analytics.demo import seed_demo_data


class Command(BaseCommand):
    help = 'Create the read-only demo account and its sample data (safe to run repeatedly).'

    def handle(self, *args, **options):
        try:
            added = seed_demo_data()
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(f'Demo ready: {added} rows added.') if added
            else 'Demo data already present.'
        )
