import gzip
import json
import pathlib
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from django.conf import settings as dj_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .ai_utils import ask_ai
from .demo import DEMO_USERNAME, keep_demo_recent, seed_demo_data
from .ml_utils import analyze_trends, detect_anomalies, forecast_revenue
from .models import CSVUpload, SalesData
from .query_utils import today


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

    def test_no_wildcard_csrf_trusted_origins_in_settings(self):
        text = (pathlib.Path(dj_settings.BASE_DIR) / 'config' / 'settings.py').read_text(
            encoding='utf-8'
        )
        self.assertNotIn('https://*', text)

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

        with patch('analytics.ai_utils.ask_ai', return_value='ok'):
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


def _seed_sales(user, days=60, product='Widget'):
    """Two products a day with a weekly pattern, so forecasts have a signal."""
    start = date(2024, 1, 1)
    SalesData.objects.bulk_create([
        SalesData(
            uploaded_by=user,
            date=start + timedelta(days=day),
            product=name,
            region=region,
            revenue=Decimal(1000 + 10 * day + 200 * (day % 7)),
            leads=50,
            conversions=conversions,
        )
        for day in range(days)
        for name, region, conversions in ((product, 'North', 10), ('Gadget', 'South', 20))
    ])


class ReportExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('reports', password='test-pass-12345')
        self.client.login(username='reports', password='test-pass-12345')

    def _pdf(self, **params):
        response = self.client.get(reverse('export_pdf'), params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        return response.content

    def test_pdf_draws_all_six_charts(self):
        from analytics.dashboard_data import fetch_sales_aggregates
        from analytics.pdf_charts import build_pdf_charts

        _seed_sales(self.user)
        charts = build_pdf_charts(
            fetch_sales_aggregates(SalesData.objects.filter(uploaded_by=self.user))
        )
        self.assertEqual(set(charts), {
            'revenue_trend', 'product_revenue', 'product_pie',
            'region_pie', 'region_conversion', 'leads_conversions',
        })
        self._pdf()

    def test_pdf_without_data(self):
        self._pdf()

    def test_pdf_with_single_day_and_zero_values(self):
        SalesData.objects.create(
            uploaded_by=self.user, date=date(2024, 1, 1), product='Only', region='North',
            revenue=Decimal('0'), leads=0, conversions=0,
        )
        self._pdf()

    def test_pdf_survives_markup_and_long_names(self):
        _seed_sales(self.user, days=3, product='</b><i>A&B ' + 'x' * 150)
        self._pdf()

    def test_pdf_groups_many_products(self):
        SalesData.objects.bulk_create([
            SalesData(uploaded_by=self.user, date=date(2024, 1, 1), product=f'P{i}',
                      region=f'R{i}', revenue=Decimal(i + 1), leads=5, conversions=1)
            for i in range(30)
        ])
        self._pdf()

    def test_excel_contents(self):
        from openpyxl import load_workbook

        _seed_sales(self.user, days=5, product='=1+1')
        response = self.client.get(reverse('export_excel'))
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ['Sales Report', 'Summary'])
        rows = list(book['Sales Report'].values)
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[0][0], 'Date')
        self.assertIn("'=1+1", {row[1] for row in rows})
        summary = dict(book['Summary'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(summary['Total Leads'], 500)
        self.assertEqual(summary['Conversion Rate'], '30.00%')

    def test_csv_export_is_compressed_when_supported(self):
        _seed_sales(self.user)
        response = self.client.get(reverse('export_report'), headers={'accept-encoding': 'gzip'})
        self.assertEqual(response['Content-Encoding'], 'gzip')
        self.assertEqual(gzip.decompress(response.content).count(b'\n'), 121)


class ForecastTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('forecast', password='test-pass-12345')
        self.sales = SalesData.objects.filter(uploaded_by=self.user)

    def test_needs_ten_distinct_dates(self):
        _seed_sales(self.user, days=9)
        self.assertIn('at least 10', forecast_revenue(self.sales)['error'])

    def test_forecast_continues_after_last_date(self):
        _seed_sales(self.user)
        result = forecast_revenue(self.sales, periods=14)
        self.assertIsNone(result['error'])
        self.assertEqual(len(result['predictions']), 14)
        self.assertEqual(result['dates'][0], '2024-03-01')
        # The seeded series rises steadily, so the forecast should sit above its start.
        self.assertGreater(result['predictions'][0], 2000)
        for low, mid, high in zip(
            result['lower_bound'], result['predictions'], result['upper_bound']
        ):
            self.assertLessEqual(low, mid)
            self.assertLessEqual(mid, high)

    def test_trends_and_anomalies(self):
        _seed_sales(self.user)
        self.assertTrue(analyze_trends(self.sales)['is_growing'])
        SalesData.objects.create(
            uploaded_by=self.user, date=date(2024, 2, 10), product='Spike', region='North',
            revenue=Decimal('99999'), leads=1, conversions=1,
        )
        anomalies = detect_anomalies(self.sales)
        self.assertEqual(anomalies[0]['date'], '2024-02-10')
        self.assertEqual(anomalies[0]['type'], 'high')

    def test_ml_dashboard_renders(self):
        _seed_sales(self.user)
        self.client.login(username='forecast', password='test-pass-12345')
        response = self.client.get(reverse('ml_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['ml_insights']['forecast']['error'])


class HostingTests(TestCase):
    """Behaviour that changes on hosts without permanent storage."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('hosted', password='test-pass-12345')
        self.client.login(username='hosted', password='test-pass-12345')

    def _upload(self, body):
        return self.client.post(
            reverse('upload_csv'),
            {'file': SimpleUploadedFile('s.csv', body, 'text/csv'), 'import_mode': 'append'},
        )

    @override_settings(STORE_UPLOADS=False)
    def test_import_works_without_saving_the_file(self):
        header = b'date,product,region,revenue,leads,conversions\n'
        response = self._upload(header + b'2024-01-15,A,N,1,1,0\n')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SalesData.objects.count(), 1)
        self.assertFalse(CSVUpload.objects.get().file)
        self.client.post(reverse('delete_data'), {'delete_type': 'all'})
        self.assertEqual(CSVUpload.objects.count(), 0)

    @override_settings(MAX_UPLOAD_BYTES=100)
    def test_oversized_upload_explains_why(self):
        response = self._upload(b'x' * 200)
        self.assertContains(response, 'File too large')
        self.assertEqual(SalesData.objects.count(), 0)

    @override_settings(CLIENT_IP_HEADER='HTTP_X_REAL_IP')
    def test_login_limit_is_per_visitor(self):
        visitor = Client()
        bad = {'username': 'nobody', 'password': 'wrong'}
        for _ in range(20):
            visitor.post(reverse('login'), bad, headers={'x-real-ip': '1.1.1.1'})
        blocked = visitor.post(reverse('login'), bad, headers={'x-real-ip': '1.1.1.1'})
        other = visitor.post(reverse('login'), bad, headers={'x-real-ip': '2.2.2.2'})
        self.assertContains(blocked, 'Too many login attempts')
        self.assertNotContains(other, 'Too many login attempts')


AI_TEST_CONFIG = {
    'provider': 'Test', 'url': 'https://ai.invalid/chat', 'api_key': 'k',
    'model': 'm', 'extra': {'reasoning_effort': 'low'},
}


@override_settings(AI_CHAT=AI_TEST_CONFIG)
class AiProviderTests(TestCase):
    def _ask(self, **patch_kwargs):
        with patch('analytics.ai_utils.urllib.request.urlopen', **patch_kwargs) as urlopen:
            return ask_ai('Total revenue?', SalesData.objects.all()), urlopen

    def test_sends_configured_model_and_returns_answer(self):
        reply = BytesIO(json.dumps({'choices': [{'message': {'content': 'Hello'}}]}).encode())
        answer, urlopen = self._ask(return_value=reply)
        request = urlopen.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(answer, 'Hello')
        self.assertEqual(request.full_url, AI_TEST_CONFIG['url'])
        self.assertEqual((body['model'], body['reasoning_effort']), ('m', 'low'))

    def test_markdown_bold_is_removed(self):
        reply = {'choices': [{'message': {'content': 'It is **24.2%**.'}}]}
        answer, _ = self._ask(return_value=BytesIO(json.dumps(reply).encode()))
        self.assertEqual(answer, 'It is 24.2%.')

    def test_usage_limit_is_explained(self):
        error = HTTPError('https://ai.invalid', 429, 'limit', {}, BytesIO(b'{}'))
        with self.assertLogs('analytics.ai_utils', 'ERROR'):
            answer, _ = self._ask(side_effect=error)
        self.assertIn('usage limit', answer)


class ForecastChartScriptTests(TestCase):
    def test_charts_wait_for_deferred_plotly(self):
        """Plotly is loaded with defer, so inline chart code must not run at parse time."""
        cache.clear()
        user = User.objects.create_user('chart', password='test-pass-12345')
        _seed_sales(user)
        self.client.force_login(user)
        html = self.client.get(reverse('ml_dashboard')).content.decode()
        for chart in ("'forecastChart'", "'trendingChart'"):
            before = html[:html.index(f'Plotly.newPlot({chart}')]
            self.assertIn('DOMContentLoaded', before[before.rindex('<script>'):])


class DataIsolationTests(TestCase):
    """One account must never see or change another account's rows."""

    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user('owner', password='test-pass-12345')
        self.other = User.objects.create_user('other', password='test-pass-12345')
        _seed_sales(self.owner, days=12, product='OwnerOnlyProduct')
        self.client.force_login(self.other)

    def test_other_users_data_is_never_shown(self):
        for page in ('dashboard', 'ml_dashboard', 'export_report'):
            with self.subTest(page=page):
                response = self.client.get(reverse(page))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, 'OwnerOnlyProduct')

    def test_delete_all_only_removes_own_rows(self):
        self.client.post(reverse('delete_data'), {'delete_type': 'all'})
        self.assertEqual(SalesData.objects.filter(uploaded_by=self.owner).count(), 24)

    def test_private_pages_require_login(self):
        self.client.logout()
        for page in ('dashboard', 'ml_dashboard', 'upload_csv', 'export_report',
                     'export_excel', 'export_pdf', 'delete_data'):
            with self.subTest(page=page):
                response = self.client.get(reverse(page))
                self.assertRedirects(
                    response, f"{reverse('login')}?next={reverse(page)}",
                    fetch_redirect_response=False,
                )


class DemoAccountTests(TestCase):
    CSV = (
        'date,product,region,revenue,leads,conversions\n'
        '2024-01-01,DemoWidget,North,100.00,10,2\n'
        '2024-01-15,DemoWidget,South,200.00,10,3\n'
    )

    def setUp(self):
        cache.clear()
        with tempfile.TemporaryDirectory() as folder:
            self.path = pathlib.Path(folder) / 'demo.csv'
            self.path.write_text(self.CSV, encoding='utf-8')
            self.assertEqual(seed_demo_data(self.path), 2)
            self.assertEqual(seed_demo_data(self.path), 0)  # safe on every deploy
        self.demo = User.objects.get(username=DEMO_USERNAME)
        self.rows = SalesData.objects.filter(uploaded_by=self.demo)

    def test_one_click_entry_shows_data(self):
        response = self.client.get(reverse('demo'), follow=True)
        self.assertRedirects(response, reverse('dashboard'))
        self.assertContains(response, 'DemoWidget')
        self.assertContains(response, 'Live demo')

    def test_demo_account_has_no_password_or_admin_access(self):
        self.assertFalse(self.demo.has_usable_password())
        self.assertFalse(self.demo.is_staff or self.demo.is_superuser)

    def test_demo_cannot_upload_or_delete(self):
        self.client.get(reverse('demo'))
        for data in ({'delete_type': 'all'}, {'delete_type': 'filtered', 'region': 'North'}):
            response = self.client.post(reverse('delete_data'), data, follow=True)
            self.assertContains(response, 'read-only')
        upload = SimpleUploadedFile('x.csv', self.CSV.encode(), 'text/csv')
        self.client.post(reverse('upload_csv'), {'file': upload, 'import_mode': 'replace'})
        self.assertEqual(self.rows.count(), 2)
        self.assertEqual(CSVUpload.objects.count(), 0)

    def test_demo_does_not_replace_a_real_login(self):
        owner = User.objects.create_user('owner', password='test-pass-12345')
        self.client.force_login(owner)
        self.client.get(reverse('demo'))
        self.assertEqual(int(self.client.session['_auth_user_id']), owner.pk)

    def test_demo_visitor_can_open_signup_and_login(self):
        self.client.get(reverse('demo'))
        for page in ('signup', 'login'):
            self.assertEqual(self.client.get(reverse(page)).status_code, 200)

    def test_dates_stay_recent_and_keep_their_weekday(self):
        self.rows.filter(region='South').update(date=today() - timedelta(days=16))
        self.rows.filter(region='North').update(date=today() - timedelta(days=30))
        keep_demo_recent(self.demo)
        keep_demo_recent(self.demo)  # second call must not shift again
        self.assertEqual(self.rows.get(region='South').date, today() - timedelta(days=2))
        self.assertEqual(self.rows.get(region='North').date, today() - timedelta(days=16))

    def test_missing_demo_data_falls_back_to_signup(self):
        self.rows.delete()
        self.assertRedirects(self.client.get(reverse('demo')), reverse('signup'))

    def test_seed_never_takes_over_a_real_account(self):
        self.demo.set_password('test-pass-12345')
        self.demo.save()
        self.rows.delete()
        with self.assertRaises(ValueError):
            seed_demo_data(self.path)

    def test_demo_chat_limit_is_per_visitor(self):
        self.client.get(reverse('demo'))
        with patch('analytics.ai_utils.ask_ai', return_value='ok'), \
                override_settings(CLIENT_IP_HEADER='HTTP_X_REAL_IP'):
            def ask(ip):
                return self.client.post(
                    reverse('chat_query'), data=json.dumps({'question': 'Hi'}),
                    content_type='application/json', headers={'x-real-ip': ip},
                ).status_code
            self.assertEqual({ask('1.1.1.1') for _ in range(10)}, {200})
            self.assertEqual(ask('1.1.1.1'), 429)
            self.assertEqual(ask('2.2.2.2'), 200)


class ChatSessionTests(TestCase):
    """The chat must get JSON it can show, even when the login has expired."""

    def _ask(self, client, **headers):
        return client.post(
            reverse('chat_query'), data=json.dumps({'question': 'Hi'}),
            content_type='application/json', headers=headers,
        )

    def test_expired_session(self):
        with patch('analytics.ai_utils.ask_ai') as ask:
            for client, status in ((Client(), 401), (Client(enforce_csrf_checks=True), 403)):
                response = self._ask(client)
                self.assertEqual(response.status_code, status)
                self.assertTrue(response.json()['session_ended'])
            ask.assert_not_called()

    def test_stale_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(User.objects.create_user('stale', password='test-pass-12345'))
        response = self._ask(client, **{'x-csrftoken': 'x' * 64})
        self.assertTrue(response.json()['session_ended'])
