"""CLI command to launch a human-in-the-loop Playwright pre-fill session for a job."""
from django.core.management.base import BaseCommand, CommandError

from core.models import Job
from core.services.applier import run_prefill_session
from core.services.tailoring import generate_tailored_packet


class Command(BaseCommand):
    help = "Tailor (if needed) and pre-fill a job application in Playwright, pausing before Submit."

    def add_arguments(self, parser) -> None:
        parser.add_argument("job_id", type=int, help="Database ID of the Job to apply for.")
        parser.add_argument(
            "--headed",
            action="store_true",
            help="Launch a visible browser window and pause in the terminal before Submit.",
        )
        parser.add_argument(
            "--wait-close",
            action="store_true",
            help="Keep the browser open until closed instead of prompting in the terminal.",
        )
        parser.add_argument(
            "--retailor",
            action="store_true",
            help="Force regenerating a fresh TailoredPacket before launching Playwright.",
        )
        parser.add_argument(
            "--url",
            type=str,
            default="",
            help="Optional override URL (useful for testing against a local demo form).",
        )

    def handle(self, *args, **options) -> None:
        job_id = options["job_id"]
        try:
            job = Job.objects.get(pk=job_id)
        except Job.DoesNotExist as exc:
            raise CommandError(f"Job #{job_id} not found.") from exc

        packet = job.active_packet
        if not packet or options["retailor"]:
            self.stdout.write(f"Generating tailored resume & cover letter for {job.title} @ {job.company}...")
            packet = generate_tailored_packet(job)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Packet v{packet.version} ready ({packet.generator_mode}): "
                    f"keywords {packet.keyword_match_before}% -> {packet.keyword_match_after}%"
                )
            )

        headed = bool(options["headed"])
        wait_close = bool(options["wait_close"])
        attempt = run_prefill_session(
            job,
            packet,
            headed=headed,
            target_url=options["url"] or None,
            interactive_wait=headed and not wait_close,
            wait_for_close=headed and wait_close,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Attempt #{attempt.pk} [{attempt.status}] — filled {len(attempt.filled_fields_json)} field(s). "
                f"{attempt.notes}"
            )
        )
        if attempt.screenshot_path:
            self.stdout.write(f"Screenshot saved to: {attempt.screenshot_path}")
