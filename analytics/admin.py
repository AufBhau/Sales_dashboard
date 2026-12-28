from django.contrib import admin
from .models import SalesData, CSVUpload


@admin.register(SalesData)
class SalesDataAdmin(admin.ModelAdmin):
    list_display = ('date', 'product', 'region', 'revenue', 'leads', 'conversions', 'uploaded_by')
    list_filter = ('region', 'date')
    search_fields = ('product', 'region')
    raw_id_fields = ('uploaded_by',)
    list_select_related = ('uploaded_by',)


@admin.register(CSVUpload)
class CSVUploadAdmin(admin.ModelAdmin):
    list_display = ('user', 'uploaded_at', 'rows_imported', 'file')
    list_filter = ('uploaded_at',)
    raw_id_fields = ('user',)
    list_select_related = ('user',)
