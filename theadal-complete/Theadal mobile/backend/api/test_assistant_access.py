import io
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from . import messaging
from .assistant_tools import tools_for_user
from .models import Application, CandidateProfile, Company, Interview, Job, ReminderLog, Resume, User


def _reply(body):
    response = io.BytesIO(json.dumps(body).encode())
    response.__enter__ = lambda *a: response
    response.__exit__ = lambda *a: False
    return response


class AssistantAccessTests(APITestCase):
    def setUp(self):
        def make(email, kind='job_seeker'):
            return User.objects.create_user(email, 'pass12345!', account_type=kind, first_name=email[0])
        self.asha, self.ben = make('asha@x.in'), make('ben@x.in')
        self.boss, self.other = make('boss@x.in', 'employer'), make('other@x.in', 'employer')
        company = Company.objects.create(owner=self.boss, name='Acme')
        Company.objects.create(owner=self.other, name='Rival')
        CandidateProfile.objects.create(user=self.asha, phone='98765 43210')
        self.resume = Resume.objects.create(user=self.asha, title='CV', content={'summary': 'Kite maker'})
        job = Job.objects.create(company=company, title='Engineer', description='d')
        self.app = Application.objects.create(user=self.asha, job=job, resume=self.resume)

    def run_tool(self, user, name, **args):
        return tools_for_user(user)[1](name, args)

    def test_each_user_only_reaches_their_own_records(self):
        self.assertIn('Kite maker', str(self.run_tool(self.asha, 'read_my_resume', resume_id=self.resume.id)))
        self.assertIn('error', self.run_tool(self.ben, 'read_my_resume', resume_id=self.resume.id))
        self.assertIn('Kite maker', str(self.run_tool(self.boss, 'read_applicant_resume', application_id=self.app.id)))
        self.assertIn('error', self.run_tool(self.other, 'read_applicant_resume', application_id=self.app.id))
        self.assertIn('error', self.run_tool(self.ben, 'read_applicant_resume', application_id=self.app.id))
        self.app.status = Application.STATUS_WITHDRAWN
        self.app.save()
        self.assertIn('error', self.run_tool(self.boss, 'read_applicant_resume', application_id=self.app.id))

    def test_help_documents_are_searchable(self):
        found = self.run_tool(self.ben, 'search_internal_documents', query='reminders phone')
        self.assertIn('app-help.md', found['available_documents'])
        self.assertTrue(found['passages'])

    @override_settings(GEMINI_API_KEY='test-key')
    def test_chat_reads_resume_through_a_tool_call(self):
        call = {'candidates': [{'content': {'parts': [{'functionCall': {'name': 'read_my_resume', 'args': {'resume_id': self.resume.id}}}]}}]}
        answer = {'candidates': [{'content': {'parts': [{'text': 'You make kites.'}]}}]}
        self.client.force_authenticate(self.asha)
        with patch('urllib.request.urlopen', side_effect=[_reply(call), _reply(answer)]) as mocked:
            res = self.client.post('/api/assistant/chat/', {'message': 'What does my resume say?'}, format='json')
        self.assertEqual(res.data['reply'], 'You make kites.')
        self.assertIn('Kite maker', mocked.call_args_list[-1][0][0].data.decode())

    def test_reminders_send_once(self):
        start = timezone.now() + timedelta(hours=3)
        Interview.objects.create(user=self.asha, application=self.app, title='Round 1', company_name='Acme',
                                 starts_at=start, ends_at=start + timedelta(hours=1))
        keys = {
            'WHATSAPP_REMINDERS_ENABLED': 'true', 'CALL_REMINDERS_ENABLED': 'true', 'MSG91_AUTH_KEY': 'k',
            'MSG91_WHATSAPP_NUMBER': '919000000000', 'MSG91_WHATSAPP_TEMPLATE': 't',
            'MSG91_VOICE_CALLER_ID': '1', 'MSG91_VOICE_TEMPLATE': 'v',
        }
        with patch.dict(os.environ, keys), patch('urllib.request.urlopen', side_effect=lambda *a, **k: _reply({'type': 'success'})) as mocked:
            messaging.send_due_reminders()
            messaging.send_due_reminders()
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(ReminderLog.objects.filter(sent=True).count(), 2)

    def test_disabled_and_foreign_numbers_are_not_contacted(self):
        with patch.dict(os.environ, {'WHATSAPP_REMINDERS_ENABLED': 'false', 'CALL_REMINDERS_ENABLED': 'false'}):
            self.assertEqual(messaging.send_due_reminders(), [])
        self.assertEqual(messaging.normalize_phone('+1 415 555 0100'), '')
        self.assertEqual(messaging.normalize_phone('098765 43210'), '919876543210')
