import json
import pathlib
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings as dj_settings
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import SalesData


class DashboardXssTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('xssuser', password='test-pass-12345')
        SalesData.objects.create(
            uploaded_by=self.user,
            date=date(2024, 1, 15),
            product='</script><script>alert(1)</script>',
            region='North',
            revenue=Decimal('100.00'),
            leads=10,
            conversions=2,
        )
        self.client = Client()

    def test_dashboard_uses_json_script_not_safe_json(self):
        self.client.login(username='xssuser', password='test-pass-12345')
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('id="trend-data"', content)
        self.assertIn('id="charts-data"', content)
        self.assertNotIn('trend_json|safe', content)
        self.assertNotIn('charts_json|safe', content)
        # Script-breakout payload must be JSON-escaped inside json_script, not raw HTML
        self.assertNotIn('</script><script>alert(1)</script>', content)


class SettingsSecurityTests(SimpleTestCase):
    def test_debug_defaults_to_false_when_env_unset(self):
        """Missing DJANGO_DEBUG must not enable production debug mode."""
        text = (pathlib.Path(dj_settings.BASE_DIR) / 'config' / 'settings.py').read_text(
            encoding='utf-8'
        )
        self.assertIn("os.environ.get('DJANGO_DEBUG', 'False')", text)
        self.assertNotIn("os.environ.get('DJANGO_DEBUG', 'True')", text)

    def test_gunicorn_binds_to_port(self):
        """Deploy commands must bind Gunicorn to the platform PORT."""
        base = pathlib.Path(dj_settings.BASE_DIR)
        procfile = (base / 'Procfile').read_text(encoding='utf-8')
        railway = json.loads((base / 'railway.json').read_text(encoding='utf-8'))
        start = railway['deploy']['startCommand']
        self.assertIn('--bind 0.0.0.0', procfile)
        self.assertIn('PORT', procfile)
        self.assertIn('--bind 0.0.0.0:$PORT', start)

    def test_no_wildcard_csrf_trusted_origins_in_settings(self):
        text = (pathlib.Path(dj_settings.BASE_DIR) / 'config' / 'settings.py').read_text(
            encoding='utf-8'
        )
        self.assertNotIn('https://*.railway.app', text)
        self.assertNotIn('https://*.up.railway.app', text)

    def test_security_headers_always_enabled(self):
        self.assertTrue(dj_settings.SECURE_CONTENT_TYPE_NOSNIFF)
        self.assertEqual(dj_settings.X_FRAME_OPTIONS, 'DENY')

    def test_media_and_venv_are_gitignored(self):
        gitignore = (pathlib.Path(dj_settings.BASE_DIR) / '.gitignore').read_text(
            encoding='utf-8'
        )
        self.assertIn('media/', gitignore)
        self.assertIn('venv/', gitignore)


class CsrfFailureViewTests(SimpleTestCase):
    @override_settings(DEBUG=True)
    def test_csrf_failure_escapes_reason(self):
        from analytics.views import csrf_failure

        request = RequestFactory().get('/')
        response = csrf_failure(request, reason='</code><script>alert(1)</script>')
        body = response.content.decode()
        self.assertNotIn('<script>alert(1)</script>', body)
        self.assertIn('&lt;/code&gt;', body)


class ChatValidationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('chatuser2', password='test-pass-12345')
        self.client = Client()
        self.client.login(username='chatuser2', password='test-pass-12345')

    def test_chat_rejects_invalid_json(self):
        response = self.client.post(
            reverse('chat_query'),
            data='{not-json',
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('Invalid JSON', response.json()['error'])


class ModelConstraintTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('modeluser', password='test-pass-12345')

    def test_rejects_negative_revenue_via_constraint(self):
        from django.db import IntegrityError as DBIntegrityError

        with self.assertRaises(DBIntegrityError):
            SalesData.objects.create(
                uploaded_by=self.user,
                date=date(2024, 1, 1),
                product='Bad',
                region='North',
                revenue=Decimal('-1.00'),
                leads=1,
                conversions=0,
            )

    def test_rejects_conversions_above_leads(self):
        from django.db import IntegrityError as DBIntegrityError

        with self.assertRaises(DBIntegrityError):
            SalesData.objects.create(
                uploaded_by=self.user,
                date=date(2024, 1, 1),
                product='Bad',
                region='North',
                revenue=Decimal('10.00'),
                leads=1,
                conversions=5,
            )


class UploadValidationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('uploaduser', password='test-pass-12345')
        self.client = Client()
        self.client.login(username='uploaduser', password='test-pass-12345')

    def test_upload_skips_invalid_rows_and_imports_valid(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        csv_body = (
            'date,product,region,revenue,leads,conversions\n'
            '2024-01-15,Widget,North,100.00,10,2\n'
            '2024-01-16,Widget,South,-5.00,10,2\n'
            '2024-01-17,Widget,East,50.00,2,5\n'
        )
        upload = SimpleUploadedFile(
            'test.csv',
            csv_body.encode('utf-8'),
            content_type='text/csv',
        )
        response = self.client.post(
            reverse('upload_csv'),
            {'file': upload, 'import_mode': 'replace'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SalesData.objects.filter(uploaded_by=self.user).count(), 1)
        row = SalesData.objects.get(uploaded_by=self.user)
        self.assertEqual(row.revenue, Decimal('100.00'))

    def test_upload_rejects_invalid_import_mode(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            'test.csv',
            b'date,product,region,revenue,leads,conversions\n2024-01-15,A,N,1,1,0\n',
            content_type='text/csv',
        )
        response = self.client.post(
            reverse('upload_csv'),
            {'file': upload, 'import_mode': 'overwrite_all'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SalesData.objects.filter(uploaded_by=self.user).count(), 0)


class AdminQueryTests(SimpleTestCase):
    def test_admin_uses_list_select_related(self):
        from analytics.admin import CSVUploadAdmin, SalesDataAdmin

        self.assertEqual(SalesDataAdmin.list_select_related, ('uploaded_by',))
        self.assertEqual(CSVUploadAdmin.list_select_related, ('user',))


class ExportSafetyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('exportuser', password='test-pass-12345')
        SalesData.objects.create(
            uploaded_by=self.user,
            date=date(2024, 1, 15),
            product='=CMD|"calc"',
            region='+1+1',
            revenue=Decimal('50.00'),
            leads=5,
            conversions=1,
        )
        self.client = Client()
        self.client.login(username='exportuser', password='test-pass-12345')

    def test_csv_export_neutralizes_formulas(self):
        response = self.client.get(reverse('export_report'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("'=CMD|", body)
        self.assertIn("'+1+1", body)
        self.assertNotRegex(body, r'(?m)^[^,]*,=CMD')

    def test_csv_safe_helper(self):
        from analytics.views import _csv_safe

        self.assertEqual(_csv_safe('=1+1'), "'=1+1")
        self.assertEqual(_csv_safe('Widget'), 'Widget')


class ChatCsrfTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('chatuser', password='test-pass-12345')
        self.client = Client(enforce_csrf_checks=True)

    def test_dashboard_exposes_csrf_meta_not_cookie_lookup(self):
        self.client.login(username='chatuser', password='test-pass-12345')
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="csrf-token"', content)
        self.assertIn('getCsrfToken()', content)
        self.assertNotIn("getCookie('csrftoken_v2')", content)

    def test_chat_accepts_session_csrf_header(self):
        import re

        self.client.login(username='chatuser', password='test-pass-12345')
        resp = self.client.get(reverse('dashboard'))
        match = re.search(
            r'name="csrf-token" content="([^"]+)"',
            resp.content.decode(),
        )
        self.assertIsNotNone(match)
        csrf_token = match.group(1)

        with patch('analytics.ai_utils.ask_mistral', return_value='ok'):
            chat = self.client.post(
                reverse('chat_query'),
                data=json.dumps({'question': 'What is revenue?'}),
                content_type='application/json',
                HTTP_X_CSRFTOKEN=csrf_token,
            )
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(chat.json()['answer'], 'ok')

    def test_chat_rejects_missing_csrf(self):
        self.client.login(username='chatuser', password='test-pass-12345')
        self.client.get(reverse('dashboard'))
        chat = self.client.post(
            reverse('chat_query'),
            data=json.dumps({'question': 'What is revenue?'}),
            content_type='application/json',
        )
        self.assertEqual(chat.status_code, 403)
