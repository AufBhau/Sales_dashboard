from django import forms
from .models import CSVUpload, SalesData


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

        if file.size > 10 * 1024 * 1024:
            raise forms.ValidationError("File too large (max 10MB).")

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

        products = (
            SalesData.objects.filter(uploaded_by=user)
            .values_list('product', flat=True)
            .distinct()
            .order_by('product')
        )
        regions = (
            SalesData.objects.filter(uploaded_by=user)
            .values_list('region', flat=True)
            .distinct()
            .order_by('region')
        )
        self.fields['product'].choices = [('', 'All Products')] + [(p, p) for p in products]
        self.fields['region'].choices = [('', 'All Regions')] + [(r, r) for r in regions]
