from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    path('register/', views.register_view, name='register'),
    path('login/', views.user_login_view, name='login'),
    path('csrf-token/', views.csrf_token_view, name='csrf_token'),
    path('logout/', views.user_logout_view, name='logout'),
    path('dashboard/', views.student_dashboard_view, name='dashboard'),
]
