"""Module entrypoint supporting `python3 -m media_pipeline`."""

from media_pipeline.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
