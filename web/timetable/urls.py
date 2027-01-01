from django.contrib.auth import views as auth
from django.urls import path, reverse_lazy
from django.views.i18n import set_language

from . import api, views
from .forms import LoginForm

urlpatterns = [
    path("", views.home, name="home"),
    path("language/", set_language, name="set_language"),
    path("login/", auth.LoginView.as_view(
        template_name="timetable/login.html", authentication_form=LoginForm, next_page="after_login",
        redirect_authenticated_user=True), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("welcome/", views.after_login, name="after_login"),
    path("password/", auth.PasswordChangeView.as_view(
        template_name="timetable/password.html", success_url=reverse_lazy("after_login")), name="password"),
    path("editor/", views.editor, name="editor"),
    path("editor/state/", views.editor_state, name="editor_state"),
    path("editor/options/", views.editor_options, name="editor_options"),
    path("editor/change/", views.editor_change, name="editor_change"),
    path("versions/", views.versions, name="versions"),
    path("summary/", views.teachers_summary, name="summary"),
    path("substitutions/", views.substitution_day, name="substitutions"),
    path("substitutions/<str:day>/<int:absence>/<int:period>/", views.substitution_choice, name="substitution_choice"),
    path("absences/new/", views.absence_edit, name="absence_new"),
    path("absences/<int:pk>/", views.absence_edit, name="absence_edit"),
    path("absences/<int:pk>/delete/", views.absence_delete, name="absence_delete"),
    path("stats/", views.statistics, name="stats"),
    path("stats/<slug:section>/", views.statistics, name="stats_section"),
    path("stats/<slug:section>/<slug:key>/", views.statistics, name="stats_detail"),
    path("excel/", views.excel_import, name="excel"),
    path("excel/data/", views.excel_download, {"what": "data"}, name="excel_data"),
    path("excel/template/", views.excel_download, {"what": "template"}, name="excel_template"),
    path("excel/timetable/", views.excel_download, {"what": "timetable"}, name="excel_timetable"),
    path("keys/", views.access_keys, name="access_keys"),
    path("mcp", api.mcp, name="mcp"),
    path("api/v1/openapi.json", api.openapi, name="openapi"),
    path("api/v1/<slug:name>", api.operation, name="operation"),
    path("data/<slug:kind>/", views.data_list, name="data_list"),
    path("data/<slug:kind>/new/", views.data_edit, name="data_new"),
    path("data/<slug:kind>/<int:pk>/", views.data_edit, name="data_edit"),
    path("data/<slug:kind>/<int:pk>/delete/", views.data_delete, name="data_delete"),
    path("settings/", views.school_settings, name="settings"),
    path("users/", views.users, name="users"),
    path("users/new/", views.user_edit, name="user_new"),
    path("users/<int:pk>/", views.user_edit, name="user_edit"),
    path("users/<int:pk>/password/", views.user_password, name="user_password"),
]
