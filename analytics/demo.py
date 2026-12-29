"""
Public read-only demo account.

Visitors open /demo/ and are signed in to one shared account with sample data.
It has no password, cannot upload or delete, and cannot reach the admin.
"""
import csv
import logging
from datetime import date, timedelta
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.db.models import DateField, F, Max
from django.db.models.functions import Cast
from django.shortcuts import redirect
from django.utils import timezone

from .forms import invalidate_filter_choices
from .models import SalesData

logger = logging.getLogger(__name__)

DEMO_USERNAME = 'demo-visitor'
DEMO_CSV = settings.BASE_DIR / 'sales_data_realistic.csv'
BATCH_SIZE = 2000


def is_demo(user):
    return user.is_authenticated and user.username == DEMO_USERNAME


def demo_context(request):
    """Template context processor."""
    user = getattr(request, 'user', None)
    return {'is_demo': bool(user and is_demo(user))}


def demo_read_only(view):
    """Let demo visitors look at a page but not submit it."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method not in ('GET', 'HEAD') and is_demo(request.user):
            messages.info(
                request,
                'The demo is read-only. Create a free account to upload or delete your own data.',
            )
            return redirect(request.path)
        return view(request, *args, **kwargs)
    return wrapped


def get_demo_user():
    """The demo account, or None until seed_demo has loaded its data."""
    user = User.objects.filter(username=DEMO_USERNAME, is_active=True).first()
    if user is None or user.has_usable_password():
        return None
    return user if SalesData.objects.filter(uploaded_by=user).exists() else None


def _whole_weeks_since(latest):
    """Days to move the data by. Whole weeks keep the weekday pattern intact."""
    return max((timezone.now().date() - latest).days // 7 * 7, 0)


def _clear_cached_results(user):
    invalidate_filter_choices(user.id)
    cache.delete(f'ml_insights:{user.id}')


def seed_demo_data(path=DEMO_CSV):
    """Create the demo account and its rows once. Returns the rows added."""
    with transaction.atomic():
        user, created = User.objects.get_or_create(username=DEMO_USERNAME)
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        elif user.has_usable_password():
            raise ValueError(f'"{DEMO_USERNAME}" already belongs to a real account')

        if SalesData.objects.filter(uploaded_by=user).exists():
            return 0

        with open(path, newline='', encoding='utf-8') as handle:
            rows = list(csv.DictReader(handle))
        shift = timedelta(days=_whole_weeks_since(
            date.fromisoformat(max(row['date'] for row in rows))
        ))
        SalesData.objects.bulk_create(
            [
                SalesData(
                    uploaded_by=user,
                    date=date.fromisoformat(row['date']) + shift,
                    product=row['product'],
                    region=row['region'],
                    revenue=row['revenue'],
                    leads=int(row['leads']),
                    conversions=int(row['conversions']),
                )
                for row in rows
            ],
            batch_size=BATCH_SIZE,
        )
    _clear_cached_results(user)
    return len(rows)


def keep_demo_recent(user):
    """Move the sample dates forward once they are a week old."""
    rows = SalesData.objects.filter(uploaded_by=user).order_by()
    if not _whole_weeks_since(rows.aggregate(latest=Max('date'))['latest']):
        return
    with transaction.atomic():
        # Lock, then check again, so simultaneous visitors cannot shift twice.
        User.objects.select_for_update().get(pk=user.pk)
        days = _whole_weeks_since(rows.aggregate(latest=Max('date'))['latest'])
        if days:
            rows.update(date=Cast(F('date') + timedelta(days=days), DateField()))
    _clear_cached_results(user)
