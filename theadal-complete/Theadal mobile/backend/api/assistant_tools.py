"""Read-only access to in-app data and documents for the AI assistants.

Every lookup is limited to the signed-in user: job seekers see their own records,
employers see their own company and the people who applied to it. Passwords, OTPs,
tokens and API keys are never exposed through these tools.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .models import (
    Application, CareerRoadmap, Company, Interview, Job, MilestoneProgress,
    Notification, Resume, SavedJob, User, UserSettings,
)

MAX_DOC_CHARS = 8000
DOC_SUFFIXES = {'.md', '.txt', '.pdf', '.docx'}


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in ('.md', '.txt'):
        return path.read_text(encoding='utf-8', errors='replace')
    if suffix == '.docx':
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo('word/document.xml')
            if info.file_size > 20 * 1024 * 1024:
                return ''
            xml = archive.read(info).decode('utf-8', errors='replace')
        return re.sub(r'<[^>]+>', '', xml.replace('</w:p>', '\n'))
    if suffix == '.pdf':
        from pypdf import PdfReader
        return '\n'.join((page.extract_text() or '') for page in PdfReader(str(path)).pages[:20])
    return ''


def read_resume(resume: Resume) -> dict:
    data = {'resume_id': resume.id, 'title': resume.title, 'builder_content': resume.content or {}}
    if resume.file:
        try:
            text = extract_text(Path(resume.file.path)).strip()
            data['file_text'] = text[:MAX_DOC_CHARS] or 'No readable text (scanned image or unsupported .doc file).'
        except Exception:
            data['file_text'] = 'The attached file could not be read.'
    return data


def _knowledge_files() -> list[Path]:
    root = Path(settings.BASE_DIR) / 'knowledge'
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob('*') if p.is_file() and p.suffix.lower() in DOC_SUFFIXES)


def search_internal_documents(query: str = '') -> dict:
    """Search the shared files in backend/knowledge/."""
    terms = [t for t in re.findall(r'\w{3,}', (query or '').lower())]
    hits = []
    for path in _knowledge_files():
        try:
            text = extract_text(path)
        except Exception:
            continue
        for start in range(0, len(text), 1200):
            chunk = text[start:start + 1500]
            score = sum(chunk.lower().count(t) for t in terms)
            if score or not terms:
                hits.append((score, path.name, chunk))
    hits.sort(key=lambda h: -h[0])
    return {
        'available_documents': [p.name for p in _knowledge_files()],
        'passages': [{'document': name, 'text': chunk} for _, name, chunk in hits[:4]],
    }


def _decl(name: str, description: str, properties: dict | None = None, required: list | None = None) -> dict:
    params = {'type': 'OBJECT', 'properties': properties or {}}
    if required:
        params['required'] = required
    return {'name': name, 'description': description, 'parameters': params}


DOCS_DECL = _decl(
    'search_internal_documents',
    'Search the internal help guides and documents of the app.',
    {'query': {'type': 'STRING', 'description': 'Keywords to look for'}},
)

SEEKER_DECLS = [
    DOCS_DECL,
    _decl('get_my_profile', "The user's profile, skills, education, experience and settings."),
    _decl('list_my_resumes', "List the user's resumes."),
    _decl('read_my_resume', "Read the text and content of one of the user's resumes.",
          {'resume_id': {'type': 'INTEGER'}}, ['resume_id']),
    _decl('list_my_applications', "The user's job applications with status, cover letter and history."),
    _decl('list_my_interviews', "The user's interviews."),
    _decl('list_my_saved_jobs', 'Jobs the user saved.'),
    _decl('list_my_notifications', "The user's recent notifications."),
    _decl('get_career_roadmaps', "Career roadmaps and the user's milestone progress."),
]

COMPANY_DECLS = [
    DOCS_DECL,
    _decl('get_company_profile', "The employer's company profile."),
    _decl('list_company_vacancies', "The employer's own job vacancies."),
    _decl('list_company_applicants', 'People who applied to this company.'),
    _decl('read_applicant_resume', 'Read the resume and cover letter attached to one application.',
          {'application_id': {'type': 'INTEGER'}}, ['application_id']),
    _decl('list_company_interviews', 'Interviews for applications to this company.'),
]


def _interview(i: Interview) -> dict:
    return {
        'title': i.title, 'company': i.company_name,
        'starts_at': timezone.localtime(i.starts_at).isoformat(),
        'mode': i.get_mode_display(), 'location': i.location,
        'status': i.status, 'notes': i.notes,
    }


def _seeker_tool(user: User, name: str, args: dict) -> dict:
    if name == 'get_my_profile':
        p = getattr(user, 'profile', None)
        s = UserSettings.objects.filter(user=user).first()
        data = {'name': user.full_name, 'email': user.email}
        if p:
            data.update({
                'phone': p.phone, 'city': p.city, 'country': p.country, 'headline': p.headline,
                'summary': p.summary, 'years_experience': float(p.years_experience or 0),
                'education_level': p.education_level, 'linkedin': p.linkedin_url, 'portfolio': p.portfolio_url,
                'skills': [x.name for x in p.skills.all()],
                'education': [f'{e.qualification} {e.field_of_study}, {e.institution} ({e.end_year or ""})' for e in p.education.all()],
                'experience': [f'{e.title} at {e.company}: {e.description[:300]}' for e in p.experience.all()],
                'completion_percent': p.completion_percentage(),
            })
        if s:
            data['settings'] = {f: getattr(s, f) for f in ('application_updates', 'interview_reminders', 'job_alerts', 'career_tips', 'profile_discoverable')}
        return data
    if name == 'list_my_resumes':
        return {'resumes': [{'resume_id': r.id, 'title': r.title, 'has_file': bool(r.file)} for r in Resume.objects.filter(user=user)]}
    if name == 'read_my_resume':
        r = Resume.objects.filter(user=user, pk=int(args.get('resume_id') or 0)).first()
        return read_resume(r) if r else {'error': 'Resume not found.'}
    if name == 'list_my_applications':
        apps = Application.objects.filter(user=user).select_related('job', 'job__company').prefetch_related('history')[:30]
        return {'applications': [{
            'job': a.job.title, 'company': a.job.company_name, 'status': a.get_status_display(),
            'applied_at': a.applied_at.date().isoformat(), 'cover_letter': a.cover_letter[:600],
            'history': [f'{h.created_at.date()}: {h.get_status_display()} {h.note}' for h in a.history.all()[:6]],
        } for a in apps]}
    if name == 'list_my_interviews':
        return {'interviews': [_interview(i) for i in Interview.objects.filter(user=user).order_by('-starts_at')[:20]]}
    if name == 'list_my_saved_jobs':
        return {'saved_jobs': [{'title': s.job.title, 'company': s.job.company_name, 'city': s.job.city}
                               for s in SavedJob.objects.filter(user=user).select_related('job', 'job__company')[:30]]}
    if name == 'list_my_notifications':
        return {'notifications': [{'title': n.title, 'message': n.message, 'read': n.is_read}
                                  for n in Notification.objects.filter(user=user)[:20]]}
    if name == 'get_career_roadmaps':
        done = set(MilestoneProgress.objects.filter(user=user, completed=True).values_list('milestone_id', flat=True))
        return {'roadmaps': [{'title': r.title, 'milestones': [{'title': m.title, 'done': m.id in done} for m in r.milestones.all()]}
                             for r in CareerRoadmap.objects.prefetch_related('milestones')]}
    return {'error': f'Unknown tool: {name}'}


def company_tool(company: Company, name: str, args: dict) -> dict:
    # Withdrawn applications are excluded: the candidate has pulled their details back.
    apps = (Application.objects.filter(job__company=company)
            .exclude(status=Application.STATUS_WITHDRAWN)
            .select_related('job', 'user', 'resume'))
    if name == 'get_company_profile':
        return {f: getattr(company, f) for f in ('name', 'website', 'industry', 'description', 'contact_phone', 'city', 'country')}
    if name == 'list_company_vacancies':
        return {'vacancies': [{'job_id': j.id, 'title': j.title, 'active': j.is_active, 'city': j.city,
                               'description': j.description[:400]} for j in Job.objects.filter(company=company)[:30]]}
    if name == 'list_company_applicants':
        return {'applicants': [{'application_id': a.id, 'name': a.applicant_name or a.user.full_name,
                                'job': a.job.title, 'status': a.get_status_display()} for a in apps[:50]]}
    if name == 'read_applicant_resume':
        a = apps.filter(pk=int(args.get('application_id') or 0)).first()
        if not a:
            return {'error': 'Application not found for your company.'}
        data = {'name': a.applicant_name or a.user.full_name, 'job': a.job.title,
                'cover_letter': a.cover_letter[:2000], 'screening_answers': a.answers or []}
        data['resume'] = read_resume(a.resume) if a.resume else None
        return data
    if name == 'list_company_interviews':
        items = Interview.objects.filter(application__in=apps).order_by('-starts_at')[:30]
        return {'interviews': [{**_interview(i), 'application_id': i.application_id} for i in items]}
    if name == 'search_internal_documents':
        return search_internal_documents(str(args.get('query') or ''))
    return {'error': f'Unknown tool: {name}'}


def tools_for_user(user: User):
    """Return (declarations, executor) matching what this signed-in user may see."""
    if user.account_type == User.ACCOUNT_EMPLOYER:
        company = Company.objects.filter(owner=user).first()
        if company:
            return COMPANY_DECLS, lambda name, args: company_tool(company, name, args)
        return [DOCS_DECL], lambda name, args: search_internal_documents(str(args.get('query') or ''))

    def run(name: str, args: dict) -> dict:
        if name == 'search_internal_documents':
            return search_internal_documents(str(args.get('query') or ''))
        return _seeker_tool(user, name, args)

    return SEEKER_DECLS, run
