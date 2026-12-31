"""URL routes for JobPilot."""
from django.urls import path
from . import views

app_name = "core"

urlpatterns = [
    path("", views.jobs_list, name="jobs_list"),
    path("applications/", views.applications_list, name="applications_list"),
    path("pipeline/run/", views.trigger_pipeline, name="trigger_pipeline"),
    path("jobs/<int:job_id>/", views.job_detail, name="job_detail"),
    path("jobs/<int:job_id>/status/", views.update_job_status, name="update_job_status"),
    path("jobs/<int:job_id>/tailor/", views.tailor_job, name="tailor_job"),
    path("jobs/<int:job_id>/regenerate-cover/", views.regenerate_cover_letter, name="regenerate_cover_letter"),
    path("jobs/<int:job_id>/draft-answer/", views.draft_open_ended_answer, name="draft_open_ended_answer"),
    path("jobs/<int:job_id>/prefill-preview/", views.prefill_preview, name="prefill_preview"),
    path("jobs/<int:job_id>/launch-apply/", views.launch_browser_apply, name="launch_browser_apply"),
    path("packets/<int:packet_id>/pdf/<str:kind>/", views.packet_pdf, name="packet_pdf"),
    path("packets/<int:packet_id>/edit/", views.edit_packet, name="edit_packet"),
    path("attempts/<int:attempt_id>/screenshot/", views.attempt_screenshot, name="attempt_screenshot"),
    path("import/", views.manual_import, name="manual_import"),
    path("sources/", views.sources_view, name="sources"),
    path("sources/bulk-import/", views.bulk_import_sources_view, name="bulk_import_sources"),
    path("sources/<int:source_id>/toggle/", views.toggle_source, name="toggle_source"),
    path("sources/<int:source_id>/delete/", views.delete_source, name="delete_source"),
    path("profile/", views.profile_view, name="profile"),
    path("profile/import-resume/", views.import_resume_view, name="import_resume"),
    path("profile/test-llm/", views.test_llm_connection, name="test_llm"),
    path("profile/save-answer/", views.save_common_answer, name="save_common_answer"),
    path("batch/action/", views.batch_action, name="batch_action"),
    path("batches/", views.batches_list, name="batches_list"),
    path("batch/<int:batch_id>/", views.batch_detail, name="batch_detail"),
    path("batch/<int:batch_id>/prefill-demo/", views.batch_prefill_demo, name="batch_prefill_demo"),
    path("batch/<int:batch_id>/launch-apply/", views.batch_launch_browser_apply, name="batch_launch_browser_apply"),
    path("batch/<int:batch_id>/mark-applied/", views.batch_mark_applied, name="batch_mark_applied"),
    path("demo-apply/", views.demo_apply_form, name="demo_apply"),
]
