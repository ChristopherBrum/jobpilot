"""CLI command to execute the JobPilot ingestion pipeline."""
from django.core.management.base import BaseCommand

from core.services.pipeline import run_ingestion_pipeline


class Command(BaseCommand):
    help = "Fetch open software engineering roles from all active job sources and score them."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--source-id",
            type=int,
            action="append",
            dest="source_ids",
            help="Optional JobSource ID(s) to sync instead of all active sources.",
        )

    def handle(self, *args, **options) -> None:
        run = run_ingestion_pipeline(source_ids=options.get("source_ids"))
        self.stdout.write(
            self.style.SUCCESS(
                f"Pipeline Run #{run.pk} finished with status={run.status}: "
                f"checked={run.sources_checked}, fetched={run.jobs_fetched}, "
                f"added={run.jobs_added}, updated={run.jobs_updated}, filtered_out={run.jobs_filtered_out}"
            )
        )
        for entry in run.summary_log:
            if entry["status"] == "ok":
                self.stdout.write(
                    f"  [OK] {entry['source']} ({entry['type']}): "
                    f"+{entry['added']} new, {entry['updated']} updated ({entry['filtered_out']} non-SWE filtered)"
                )
            else:
                self.stdout.write(
                    self.style.WARNING(f"  [ERR] {entry['source']} ({entry['type']}): {entry.get('error', '')}")
                )
