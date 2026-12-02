from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from enterprise import views


urlpatterns = [
    path("", RedirectView.as_view(pattern_name="inicio", permanent=False)),
    path(
        "acceso/",
        auth_views.LoginView.as_view(template_name="enterprise/login.html"),
        name="login",
    ),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
    path("inicio/", views.HomeView.as_view(), name="inicio"),
    path("departamentos/", views.DepartmentListView.as_view(), name="departamentos"),
    path(
        "departamentos/nuevo/",
        views.DepartmentCreateView.as_view(),
        name="departamento_nuevo",
    ),
    path(
        "departamentos/<int:pk>/editar/",
        views.DepartmentUpdateView.as_view(),
        name="departamento_editar",
    ),
    path("colas/", views.QueueListView.as_view(), name="colas"),
    path("colas/nueva/", views.QueueCreateView.as_view(), name="cola_nueva"),
    path("colas/<int:pk>/editar/", views.QueueUpdateView.as_view(), name="cola_editar"),
    path("reglas/", views.RuleListView.as_view(), name="reglas"),
    path("reglas/nueva/", views.RuleCreateView.as_view(), name="regla_nueva"),
    path(
        "reglas/<int:pk>/editar/",
        views.RuleUpdateView.as_view(),
        name="regla_editar",
    ),
    path("politica/", views.PolicyUpdateView.as_view(), name="politica"),
    path("simulacion/", views.DecisionView.as_view(), name="simulacion"),
    path("golden-set/", views.GoldenSetView.as_view(), name="golden_set"),
    path("auditoria/", views.AuditListView.as_view(), name="auditoria"),
    path("boveda/", views.SecretVaultView.as_view(), name="boveda"),
]
