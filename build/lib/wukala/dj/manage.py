"""Django management entry point (M85).

Usage: python3 -m wukala.dj.manage <command>
Handy commands: migrate, syncruns, createsuperuser, runserver.
The CLI's `serve` keeps using its threading WSGI server; this entry
point is for database and admin work.
"""
from __future__ import annotations

import os
import sys


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "wukala.dj.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
