import hashlib
import json
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from svnt.modules import module_required
from reconciliation.config import load_config
from reconciliation.matcher import fingerprint
from reconciliation.review import candidate_details, review_details, grouped_candidates, review_leads
from reconciliation.readers import InputError
from reconciliation.service import config_hash, run_reconciliation, safe_filename
from webapp.forms import UploadForm
from webapp.models import Run, TransactionSeen
from webapp.storage import cleanup, remove_run_dir, result_exists, run_dir


def uploaded_hash(file):
    digest = hashlib.sha256()
    for chunk in file.chunks():
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


def persist_upload(file, folder, stem, limit):
    suffix = Path(file.name).suffix.lower()
    path = folder / (stem + suffix)
    size = 0
    with path.open('xb') as stream:
        for chunk in file.chunks():
            size += len(chunk)
            if size > limit:
                raise InputError('Uploaded file exceeds the configured limit.')
            stream.write(chunk)
    return path


def view_payload(outcomes, issues, summary):
    input_problem_count = sum(i['code'] in ('invalid_receivable', 'invalid_bank_row', 'duplicate_invoice') for i in issues)
    return {'summary': summary, 'issues': issues, 'input_problem_count': input_problem_count, 'outcomes': [
        {'row': o.receipt.row, 'date': o.receipt.date.isoformat(), 'reference': o.receipt.reference,
         'description': o.receipt.description, 'credit': str(o.receipt.credit), 'customer': o.customer,
         'status': o.status, 'reason': o.reason, 'evidence': o.evidence,
         **review_details(o),
         'fit_label': ('Amount fits; review the evidence' if o.candidates else 'No invoice match found'),
         'lead_label': ('Nearest options for the indicated customer(s) - outside tolerance, not matched'
                        if o.customer else 'Amount-only leads - payer unknown, not matched'),
         'customer_heading': ('Several possible customer accounts' if '; ' in o.customer else o.customer),
         'candidate_groups': grouped_candidates(o.candidates), 'candidate_count': len(o.candidates),
         'combination_scope': ('Up to ' + str(next(iter(set(o.combination_limits.values())))) + ' invoices per customer account'
                              if len(set(o.combination_limits.values())) == 1 else
                              'Customer-specific invoice limits apply' if o.combination_limits else ''),
         'combination_limits': o.combination_limits,
         'candidates': [candidate_details(c) for c in o.candidates],
         'lead_layout': 'separate-single-combination',
         'closest': [candidate_details(c) for c in review_leads(o)]}
        for o in outcomes]}


@never_cache
@module_required('reconciliation')
@require_http_methods(['GET', 'POST'])
def home(request):
    cleanup()
    form = UploadForm(request.POST or None, request.FILES or None)
    try:
        cfg = load_config(settings.RECON_CONFIG)
    except (ValueError, KeyError, OSError):
        return render(request, 'reconciliation/home.html', {'form': form, 'configuration_error': True, 'runs': []}, status=503)
    form.max_file_bytes = min(cfg['max_file_bytes'], 10485760)
    form.fields['bank_account'].choices = [('', 'Detect from statement header')] + [
        (key, value['label']) for key, value in cfg.get('bank_accounts', {}).items()]
    if request.method == 'POST' and form.is_valid():
        if form.cleaned_data['bank_account']:
            cfg['selected_bank_account'] = form.cleaned_data['bank_account']
        bank, ar = form.cleaned_data['bank_file'], form.cleaned_data['receivables_file']
        bank_hash, ar_hash, config_digest = uploaded_hash(bank), uploaded_hash(ar), config_hash(cfg)
        prior = Run.objects.filter(bank_hash=bank_hash, ar_hash=ar_hash, config_hash=config_digest, status='completed').exists()
        if prior and not form.cleaned_data['allow_rerun']:
            form.add_error(None, 'These files have already been processed. Open your previous run below or explicitly choose to rerun.')
        else:
            try:
                run = Run.objects.create(user=request.user, bank_name=safe_filename(bank.name), ar_name=safe_filename(ar.name),
                    bank_hash=bank_hash, ar_hash=ar_hash, config_hash=config_digest, explicit_rerun=form.cleaned_data['allow_rerun'])
            except IntegrityError:
                form.add_error(None, 'A run is already processing for your account or this input pair. Wait for completion before uploading again.')
            else:
                folder = run_dir(settings.INPUT_DIR, run.id)
                output = run_dir(settings.OUTPUT_DIR, run.id)
                try:
                    folder.mkdir(mode=0o700)
                    output.mkdir(mode=0o700)
                    bank_path = persist_upload(bank, folder, 'bank', cfg['max_file_bytes'])
                    ar_path = persist_upload(ar, folder, 'receivables', cfg['max_file_bytes'])
                    previous = set(TransactionSeen.objects.filter(run__status='completed').values_list('digest', flat=True))
                    outcomes, issues, summary = run_reconciliation(bank_path, ar_path, output / 'report.xlsx', cfg,
                        run_id=run.id, user=request.user.get_username(), bank_name=bank.name, ar_name=ar.name,
                        previous=previous, secret=settings.SECRET_KEY, explicit_rerun=run.explicit_rerun)
                    (output / 'result.json').write_text(json.dumps(view_payload(outcomes, issues, summary), default=str), encoding='utf-8')
                    TransactionSeen.objects.bulk_create([TransactionSeen(run=run, digest=fingerprint(o.receipt, summary['bank_profile'], settings.SECRET_KEY)) for o in outcomes])
                    run.status = 'completed'
                except InputError as exc:
                    run.status, run.failure_code = 'failed', 'invalid_input'
                    messages.error(request, str(exc))
                    remove_run_dir(settings.OUTPUT_DIR, run.id)
                except Exception:
                    run.status, run.failure_code = 'failed', 'processing_error'
                    messages.error(request, 'Processing failed. No accounting changes were made. Check configuration and use the synthetic files to diagnose. Audit contains the run ID only, not financial details.')
                    remove_run_dir(settings.OUTPUT_DIR, run.id)
                finally:
                    run.completed = timezone.now()
                    run.save(update_fields=['status', 'failure_code', 'completed'])
                    if settings.SOURCE_RETENTION_HOURS == 0:
                        remove_run_dir(settings.INPUT_DIR, run.id)
                return redirect('reconciliation:detail', run_id=run.id)
    return render(request, 'reconciliation/home.html', {'form': form, 'runs': Run.objects.filter(user=request.user)[:15],
        'rates': ', '.join(f'{float(r)*100:g}%' for r in cfg['rates']), 'tolerance': cfg['tolerance'], 'currency': cfg['currency'],
        'output_hours': settings.OUTPUT_RETENTION_HOURS})


@never_cache
@module_required('reconciliation')
def detail(request, run_id):
    run = get_object_or_404(Run, id=run_id, user=request.user)
    available = result_exists(run)
    payload = None
    if available:
        try:
            payload = json.loads((run_dir(settings.OUTPUT_DIR, run.id) / 'result.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            available = False
    template = 'reconciliation/detail.html'
    selected = request.GET.get('view', 'fits')
    if selected not in ('all', 'fits', 'matched', 'check', 'unmatched', 'incomplete'):
        selected = 'fits'
    query = request.GET.get('q', '').strip()[:200]
    shown = []
    if available and payload:
        if payload.get('summary', {}).get('review_schema') != 2:
            template = 'reconciliation/detail_legacy.html'
        else:
            for outcome in payload['outcomes']:
                key = outcome['match_key']
                if selected != 'all' and not (selected == key or selected == 'fits' and key in ('matched', 'check')):
                    continue
                searchable = ' '.join(str(outcome.get(k, '')) for k in ('customer', 'reference', 'description', 'credit'))
                searchable += ' ' + ' '.join(c['invoices'] for c in outcome['candidates'] + outcome['closest'])
                if not query or query.casefold() in searchable.casefold():
                    shown.append(outcome)
    return render(request, template, {'run': run, 'available': available, 'result': payload,
                  'shown': shown, 'selected': selected, 'query': query})


@never_cache
@module_required('reconciliation')
def download(request, run_id):
    run = get_object_or_404(Run, id=run_id, user=request.user)
    if not result_exists(run):
        raise Http404('Report is unavailable or expired.')
    stamp = timezone.localtime(run.started).strftime('%Y-%m-%d_%H%M%S')
    response = FileResponse((run_dir(settings.OUTPUT_DIR, run.id) / 'report.xlsx').open('rb'), as_attachment=True,
        filename=f'SVNT_Bank_Reconciliation_{stamp}_{str(run.id)[:8]}.xlsx')
    response['Cache-Control'] = 'no-store, private'
    return response

