"""The rules map, the exact block a stage gets, or one area's rules.

    python3 manage.py wukala_rules --map
    python3 manage.py wukala_rules --for "app with login" --stack flask --stage build
    python3 manage.py wukala_rules Licensing

Same output as the original `python3 -m wukala rules`, so the command he
uses today keeps working from the Django side too.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from wk_teams import rules


class Command(BaseCommand):
    help = "the part -> rules map, the block a stage gets, or one area's rules"

    def add_arguments(self, parser):
        parser.add_argument(
            "area",
            nargs="?",
            help="Password | Session | Login | Logout | Access | Reset | Errors | "
            "Tests | Motion | Licensing | rule id",
        )
        parser.add_argument("--map", action="store_true", help="print the part -> rules map")
        parser.add_argument(
            "--for",
            dest="idea",
            metavar="IDEA",
            help="show the block the pipeline would inject for this idea",
        )
        parser.add_argument(
            "--stack", default="", help="django | flask | fastapi | node | ... (adds stack notes)"
        )
        parser.add_argument(
            "--stage",
            default="build",
            choices=["design", "build", "review", "qa"],
        )

    def handle(self, *args, **opts):
        if opts["map"]:
            self.stdout.write(rules.map_text())
            return
        if opts["idea"]:
            block = rules.block_for(opts["stack"], opts["idea"], opts["stage"])
            if not block:
                self.stderr.write(
                    "الفكرة دي مفيهاش أجزاء متغطية بالقواعد، فمفيش قواعد بتتحمّل."
                )
                return
            self.stdout.write(block)
            self.stderr.write(
                f"[{len(block)} chars, ~{len(block) // 4} tokens, stage {opts['stage']}]"
            )
            return
        if opts["area"]:
            body = rules.text_for(opts["area"], opts["stack"])
            if not body:
                self.stderr.write(
                    "مفيش قواعد بالاسم ده. المتاح: " + ", ".join(rules.areas())
                )
                return
            self.stdout.write(body)
            return
        self.stdout.write("استخدم --map، أو --for \"فكرة\"، أو اسم مجال.")
