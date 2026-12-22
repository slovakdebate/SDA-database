from django.urls import path

from . import views


urlpatterns = [
    path("v1/feedback/", views.feedback_api, name="api_v1_feedback"),
    path("v1/activity/", views.activity_api, name="api_v1_activity"),
    path("v1/results/", views.results_api, name="api_v1_results"),
    path("v1/season-breaks/", views.season_breaks_api, name="api_v1_season_breaks"),
    path("v1/judge-profile/", views.judge_profile_api, name="api_v1_judge_profile"),
]
