import json
import shutil
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from .models import Run, LoginThrottle


def run_dir(root, run_id):
    root = Path(root).resolve()
    target = root / str(UUID(str(run_id)))
    if target.is_symlink() or target.resolve().parent != root:
        raise ValueError('Unsafe storage path.')
    return target


def remove_run_dir(root, run_id):
    target = run_dir(root, run_id)
    if target.exists():
        # Both root and resolved target are checked before recursive deletion.
        shutil.rmtree(target)


def prepare_storage():
    for path in (settings.DATA_DIR, settings.INPUT_DIR, settings.OUTPUT_DIR, settings.FILE_UPLOAD_TEMP_DIR):
        Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)


def cleanup():
    prepare_storage()
    now = timezone.now()
    Run.objects.filter(status='running', started__lt=now - timedelta(minutes=10)).update(
        status='failed', completed=now, failure_code='interrupted')
    for run in Run.objects.exclude(status='running').iterator():
        completed = run.completed or run.started
        if completed + timedelta(hours=settings.SOURCE_RETENTION_HOURS) <= now:
            remove_run_dir(settings.INPUT_DIR, run.id)
        if completed + timedelta(hours=settings.OUTPUT_RETENTION_HOURS) <= now:
            remove_run_dir(settings.OUTPUT_DIR, run.id)
        if completed + timedelta(days=settings.AUDIT_RETENTION_DAYS) <= now:
            remove_run_dir(settings.INPUT_DIR, run.id)
            remove_run_dir(settings.OUTPUT_DIR, run.id)
            run.delete()
    LoginThrottle.objects.filter(window_start__lt=now - timedelta(hours=24)).delete()
    # Only framework-created temporary upload files, after a one-hour grace period.
    temp_root = Path(settings.FILE_UPLOAD_TEMP_DIR).resolve()
    for path in temp_root.glob('*.upload*'):
        if path.is_file() and not path.is_symlink() and path.resolve().parent == temp_root:
            if now.timestamp() - path.stat().st_mtime > 3600:
                path.unlink()


def result_exists(run):
    if run.status != 'completed' or not run.completed:
        return False
    if run.completed + timedelta(hours=settings.OUTPUT_RETENTION_HOURS) <= timezone.now():
        remove_run_dir(settings.OUTPUT_DIR, run.id)
        return False
    return (run_dir(settings.OUTPUT_DIR, run.id) / 'report.xlsx').exists()
