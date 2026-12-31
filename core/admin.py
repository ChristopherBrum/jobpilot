from django.contrib import admin
from .models import (
    ApplicationAttempt,
    BatchApplySession,
    CandidateProfile,
    Job,
    JobSource,
    PipelineRun,
    TailoredPacket,
)


@admin.register(CandidateProfile)
class CandidateProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "location", "min_salary", "prefer_remote", "is_placeholder", "updated_at")


@admin.register(JobSource)
class JobSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "source_type", "identifier", "is_active", "last_status", "jobs_found_count", "last_synced_at")
    list_filter = ("source_type", "is_active", "last_status")
    search_fields = ("name", "identifier")


@admin.register(PipelineRun)
class PipelineRunAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "sources_checked", "jobs_fetched", "jobs_added", "jobs_updated", "started_at")
    list_filter = ("status",)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("title", "company", "fit_score", "location_bucket", "remote_type", "salary_display", "status", "applied_at", "posted_at")
    list_filter = ("status", "location_bucket", "remote_type", "ats_type", "meets_salary_floor", "is_relevant")
    search_fields = ("title", "company", "location", "description_text")


@admin.register(TailoredPacket)
class TailoredPacketAdmin(admin.ModelAdmin):
    list_display = ("job", "version", "generator_mode", "keyword_match_before", "keyword_match_after", "is_active", "created_at")


@admin.register(ApplicationAttempt)
class ApplicationAttemptAdmin(admin.ModelAdmin):
    list_display = ("job", "mode", "status", "created_at")
    list_filter = ("mode", "status")


@admin.register(BatchApplySession)
class BatchApplySessionAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "created_at")
    list_filter = ("status",)
