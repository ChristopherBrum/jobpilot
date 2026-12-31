"""CLI command to tailor and pre-fill multiple selected job applications in one browser window."""
from django.core.management.base import BaseCommand, CommandError

from core.models import BatchApplySession, Job
from core.services.applier import run_batch_prefill_session
from core.services.tailoring import generate_tailored_packet


class Command(BaseCommand):
    help = "Open multiple job applications in tabs, pre-fill each with tailored PDFs, and pause before Submit."

    def add_arguments(self, parser) -> None:
        parser.add_argument("job_ids", nargs="*", type=int, help="Database IDs of Jobs to pre-fill together.")
        parser.add_argument("--session-id", type=int, default=0, help="Load jobs from a saved BatchApplySession.")
        parser.add_argument("--headed", action="store_true", help="Open a visible browser window and pause before Submit.")
        parser.add_argument("--wait-close", action="store_true", help="Keep tabs open until closed instead of prompting in terminal.")
        parser.add_argument("--retailor", action="store_true", help="Force regenerating tailored packets first.")
        parser.add_argument(
            "--demo-base-url",
            type=str,
            default="",
            help="Optional sandbox base URL (e.g. http://127.0.0.1:8000/demo-apply/) for safe testing.",
        )

    def handle(self, *args, **options) -> None:
        jobs: list[Job] = []
        session: BatchApplySession | None = None
        if options["session_id"]:
            try:
                session = BatchApplySession.objects.prefetch_related("jobs").get(pk=options["session_id"])
            except BatchApplySession.DoesNotExist as exc:
                raise CommandError(f"BatchApplySession #{options['session_id']} not found.") from exc
            jobs = list(session.jobs.all())
        elif options["job_ids"]:
            jobs = list(Job.objects.filter(pk__in=options["job_ids"]))
        if not jobs:
            raise CommandError("Provide one or more job IDs or --session-id <ID>.")

        for job in jobs:
            if not job.active_packet or options["retailor"]:
                self.stdout.write(f"Tailoring [#{job.pk}] {job.title} @ {job.company}...")
                generate_tailored_packet(job)

        headed = bool(options["headed"])
        wait_close = bool(options["wait_close"])
        attempts = run_batch_prefill_session(
            jobs,
            headed=headed,
            demo_base_url=options["demo_base_url"] or None,
            interactive_wait=headed and not wait_close,
            wait_for_close=headed and wait_close,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Batch complete: {len(attempts)} tab(s) processed."
            )
        )
        for att in attempts:
            self.stdout.write(
                f"  - [#{att.job_id}] {att.job.company}: {att.status} ({len(att.filled_fields_json)} fields filled)"
            )
        if session and all(j.status == "applied" for j in jobs):
            session.status = "completed"
            session.save(update_fields=["status"])
