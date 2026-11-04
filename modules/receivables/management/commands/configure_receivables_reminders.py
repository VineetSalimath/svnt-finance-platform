from datetime import time
from django.core.management.base import BaseCommand
from django.db import transaction
from modules.receivables.models import ReminderPolicy
from modules.receivables.services import audit


class Command(BaseCommand):
    help='Configure Friday/due-date/5-day cadence with all receivables reminder delivery disabled.'

    @transaction.atomic
    def handle(self,*args,**options):
        policy,_=ReminderPolicy.objects.get_or_create(pk=1)
        policy.enabled=False;policy.email_enabled=False;policy.before_days=0;policy.overdue_interval_days=5
        policy.followup_interval_days=5;policy.summary_weekday=4;policy.send_after=time(9,30)
        policy.required_cc='vineet@svntech.com,amcsupport@svntech.com';policy.save()
        audit(None,None,'receivables_schedule_configured_paused',{'summary':'Friday','due':'on due date','overdue_days':5,'time':'09:30 IST','email_enabled':False})
        self.stdout.write('Configured Friday summary, due-date reminders and 5-day overdue follow-ups at 09:30 IST. Policy and email delivery remain disabled. No mail queued or sent.')
