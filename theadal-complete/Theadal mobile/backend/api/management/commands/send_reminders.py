from django.core.management.base import BaseCommand

from api import messaging
from api.gemini import is_gemini_configured


class Command(BaseCommand):
    help = 'Send due interview reminders. Use --check to see which keys are filled in.'

    def add_arguments(self, parser):
        parser.add_argument('--check', action='store_true', help='Show which integrations are configured.')
        parser.add_argument('--dry-run', action='store_true', help='List what would be sent without sending.')

    def handle(self, *args, **options):
        if options['check']:
            self.stdout.write(f"AI assistant (GEMINI_API_KEY): {'set' if is_gemini_configured() else 'MISSING'}")
            self.stdout.write(f"Job server (JSEARCH_API_KEY): {'set' if messaging.env('JSEARCH_API_KEY') else 'empty (free sources still work)'}")
            smtp = messaging.env('EMAIL_BACKEND').endswith('smtp.EmailBackend') and messaging.env('EMAIL_HOST_PASSWORD')
            self.stdout.write(f"Email: {'SMTP configured' if smtp else 'not sending (console only or password missing)'}")
            for channel in messaging.REQUIRED:
                missing = messaging.missing_keys(channel)
                state = 'on' if messaging.enabled(channel) else 'off'
                self.stdout.write(f"{channel}: {state}, {'missing ' + ', '.join(missing) if missing else 'keys filled in'}")
            return
        results = messaging.send_due_reminders(dry_run=options['dry_run'])
        self.stdout.write('\n'.join(results) or 'Nothing to send.')
