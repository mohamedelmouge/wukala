#!/usr/bin/env python3
"""Django's command-line entry point for wukala_django.

    python3 manage.py migrate
    python3 manage.py createsuperuser
    python3 manage.py wukala_serve
    python3 manage.py wukala_run "فكرة العميل" --provider mock
"""
import os
import sys


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
