"""Interview reminders by WhatsApp and recorded voice call through MSG91.

Keys and switches live in backend/.env. Both channels are off until enabled.
The request formats below should be compared with the sample request shown in
your MSG91 dashboard before going live.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import timedelta

from django.db import close_old_connections
from django.utils import timezone

from .models import Interview, ReminderLog, UserSettings

log = logging.getLogger(__name__)

WHATSAPP_URL = 'https://api.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/'
VOICE_URL = 'https://api.msg91.com/api/v5/voice/call/'
MAX_ATTEMPTS = 3

REQUIRED = {
    'whatsapp': ('MSG91_AUTH_KEY', 'MSG91_WHATSAPP_NUMBER', 'MSG91_WHATSAPP_TEMPLATE'),
    'call': ('MSG91_AUTH_KEY', 'MSG91_VOICE_CALLER_ID', 'MSG91_VOICE_TEMPLATE'),
}
SWITCHES = {'whatsapp': 'WHATSAPP_REMINDERS_ENABLED', 'call': 'CALL_REMINDERS_ENABLED'}


def env(name: str, default: str = '') -> str:
    return (os.getenv(name) or '').strip() or default


def enabled(channel: str) -> bool:
    return env(SWITCHES[channel]).lower() in {'1', 'true', 'yes', 'on'}


def missing_keys(channel: str) -> list[str]:
    return [name for name in REQUIRED[channel] if not env(name)]


def normalize_phone(raw: str) -> str:
    """Return digits with country code, or '' if the number is unusable or not allowed."""
    text = (raw or '').strip()
    digits = re.sub(r'\D', '', text)
    code = re.sub(r'\D', '', env('DEFAULT_COUNTRY_CODE', '+91'))
    if not text.startswith('+'):
        digits = digits.lstrip('0')
        if len(digits) == 10:
            digits = code + digits
    if not 8 <= len(digits) <= 15:
        return ''
    prefixes = [re.sub(r'\D', '', p) for p in env('REMINDER_ALLOWED_PREFIXES', '+91').split(',')]
    return digits if any(p and digits.startswith(p) for p in prefixes) else ''


def _post(url: str, body: dict) -> str:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={'authkey': env('MSG91_AUTH_KEY'), 'Content-Type': 'application/json', 'Accept': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        text = response.read().decode('utf-8', errors='replace')[:500]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = {}
    # MSG91 can report failures inside a 200 response.
    if isinstance(data, dict) and (data.get('hasError') or str(data.get('type') or data.get('status')).lower() in {'error', 'fail', 'failed'}):
        raise RuntimeError(text)
    return text


def send_whatsapp(number: str, values: list[str]) -> str:
    template = {
        'name': env('MSG91_WHATSAPP_TEMPLATE'),
        'language': {'code': env('MSG91_WHATSAPP_LANGUAGE', 'en'), 'policy': 'deterministic'},
        'to_and_components': [{
            'to': [number],
            'components': {f'body_{i}': {'type': 'text', 'value': v} for i, v in enumerate(values, 1)},
        }],
    }
    if env('MSG91_WHATSAPP_NAMESPACE'):
        template['namespace'] = env('MSG91_WHATSAPP_NAMESPACE')
    return _post(env('MSG91_WHATSAPP_URL', WHATSAPP_URL), {
        'integrated_number': env('MSG91_WHATSAPP_NUMBER'),
        'content_type': 'template',
        'payload': {'messaging_product': 'whatsapp', 'type': 'template', 'template': template},
    })


def send_call(number: str) -> str:
    """Call the number and play the recording attached to your MSG91 voice template."""
    return _post(env('MSG91_VOICE_URL', VOICE_URL), {
        'template': env('MSG91_VOICE_TEMPLATE'),
        'caller_id': env('MSG91_VOICE_CALLER_ID'),
        'client_number': number,
    })


def send_due_reminders(dry_run: bool = False) -> list[str]:
    channels = [c for c in REQUIRED if dry_run or (enabled(c) and not missing_keys(c))]
    if not channels:
        return []
    try:
        hours = float(env('REMINDER_HOURS_BEFORE', '24'))
    except ValueError:
        hours = 24
    now = timezone.now()
    due = (Interview.objects
           .filter(status=Interview.STATUS_SCHEDULED, starts_at__gt=now, starts_at__lte=now + timedelta(hours=hours))
           .select_related('user', 'application'))
    results = []
    for interview in due:
        prefs = UserSettings.objects.filter(user=interview.user).first()
        if prefs and not prefs.interview_reminders:
            continue
        profile = getattr(interview.user, 'profile', None)
        raw = (interview.application.applicant_phone if interview.application else '') or (profile.phone if profile else '')
        number = normalize_phone(raw)
        if not number:
            results.append(f'interview {interview.id}: skipped, no allowed phone number')
            continue
        for channel in channels:
            label = f'interview {interview.id} {channel} to ***{number[-4:]}'
            if dry_run:
                results.append(f'{label}: would send')
                continue
            entry, _ = ReminderLog.objects.get_or_create(interview=interview, channel=channel, starts_at=interview.starts_at)
            # Claim the attempt atomically so two processes cannot send the same reminder.
            claimed = ReminderLog.objects.filter(pk=entry.pk, sent=False, attempts=entry.attempts).update(attempts=entry.attempts + 1)
            if entry.sent or entry.attempts >= MAX_ATTEMPTS or not claimed:
                continue
            try:
                if channel == 'whatsapp':
                    when = timezone.localtime(interview.starts_at).strftime('%d %b %Y, %I:%M %p')
                    reply = send_whatsapp(number, [interview.user.first_name or 'there', interview.title, interview.company_name, when])
                else:
                    reply = send_call(number)
                ReminderLog.objects.filter(pk=entry.pk).update(sent=True, response=reply)
                results.append(f'{label}: accepted by MSG91')
            except Exception as exc:
                ReminderLog.objects.filter(pk=entry.pk).update(response=str(exc)[:500])
                log.warning('%s failed: %s', label, exc)
                results.append(f'{label}: FAILED {exc}')
    return results


def start_reminder_loop(interval_seconds: int = 300) -> None:
    """While the development server runs, check for due reminders every few minutes."""
    if 'runserver' not in sys.argv or not any(enabled(c) for c in REQUIRED):
        return

    def _runner():
        while True:
            time.sleep(interval_seconds)
            try:
                close_old_connections()
                send_due_reminders()
            except Exception:
                log.exception('Reminder check failed')

    threading.Thread(target=_runner, daemon=True).start()
