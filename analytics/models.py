from django.db import models
from django.contrib.auth.models import User


class SalesData(models.Model):
    uploaded_by = models.ForeignKey(User, on_delete=models.CASCADE)
    date = models.DateField(db_index=True)
    product = models.CharField(max_length=200, db_index=True)
    region = models.CharField(max_length=100, db_index=True)
    revenue = models.DecimalField(max_digits=15, decimal_places=2)
    leads = models.PositiveIntegerField(default=0)
    conversions = models.PositiveIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date']
        indexes = [
            models.Index(fields=['uploaded_by', 'date']),
            models.Index(fields=['uploaded_by', 'product']),
            models.Index(fields=['uploaded_by', 'region']),
            models.Index(fields=['uploaded_by', 'date', 'product']),
            models.Index(fields=['uploaded_by', 'date', 'region']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(revenue__gte=0),
                name='salesdata_revenue_gte_0',
            ),
            models.CheckConstraint(
                condition=models.Q(conversions__lte=models.F('leads')),
                name='salesdata_conversions_lte_leads',
            ),
        ]

    def __str__(self):
        return f"{self.product} - {self.date}"


class CSVUpload(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    file = models.FileField(upload_to='uploads/')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    rows_imported = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"Upload by {self.user.username} at {self.uploaded_at}"
