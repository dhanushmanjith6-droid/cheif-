"""Allow `python -m chief_app <subcommand>`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
