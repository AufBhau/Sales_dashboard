from django import forms
from django.conf import settings
from django.core.cache import cache

from .models import CSVUpload, SalesData


def invalidate_filter_choices(user_id):
    cache.delete(f'filter_choices:{user_id}')


class CSVUploadForm(forms.ModelForm):

    class Meta:
        model = CSVUpload
        fields = ['file']
        widgets = {
            'file': forms.FileInput(attrs={'class': 'form-control', 'accept': '.csv'})
        }

    def clean_file(self):
        file = self.cleaned_data['file']

        if not file.name.lower().endswith('.csv'):
            raise forms.ValidationError("Only CSV files are allowed.")

        if file.size > settings.MAX_UPLOAD_BYTES:
            limit = settings.MAX_UPLOAD_BYTES / 1_000_000
            raise forms.ValidationError(f"File too large (max {limit:g} MB).")

        return file


class FilterForm(forms.Form):
    start_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control form-control-sm'}),
    )
    end_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control form-control-sm'}),
    )
    product = forms.ChoiceField(
        required=False,
        choices=[('', 'All Products')],
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )
    region = forms.ChoiceField(
        required=False,
        choices=[('', 'All Regions')],
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is None:
            return

        cache_key = f'filter_choices:{user.id}'
        cached = cache.get(cache_key)
        if cached is None:
            base = SalesData.objects.filter(uploaded_by=user).order_by()
            products = list(
                base.values_list('product', flat=True).distinct().order_by('product')
            )
            regions = list(
                base.values_list('region', flat=True).distinct().order_by('region')
            )
            cached = {'products': products, 'regions': regions}
            cache.set(cache_key, cached, 600)

        self.fields['product'].choices = (
            [('', 'All Products')] + [(p, p) for p in cached['products']]
        )
        self.fields['region'].choices = (
            [('', 'All Regions')] + [(r, r) for r in cached['regions']]
        )
