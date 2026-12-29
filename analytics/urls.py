from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'), 
    path('demo/', views.demo_view, name='demo'),
    path('login/', views.login_view, name='login'),
    path('signup/', views.signup_view, name='signup'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('ml_dashboard/', views.ml_dashboard, name='ml_dashboard'),    
    path('upload/', views.upload_csv, name='upload_csv'),
    path('sample-csv/', views.sample_csv, name='sample_csv'),
    path('export/', views.export_report, name='export_report'),
    path('export-excel/', views.export_excel, name='export_excel'),
    path('export-pdf/', views.export_pdf, name='export_pdf'),
    path('delete/', views.delete_data, name='delete_data'),
    path('chat/', views.chat_query, name='chat_query'),
]