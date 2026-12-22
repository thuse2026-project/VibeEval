"""Run separately from the web service. Set VIBEEVAL_ONLINE_AUTHORING=1."""

import argparse
import logging
import time

from app.authoring.worker import configured, work
from app.db.session import get_session_factory


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    factory = get_session_factory()
    with configured() as settings:
        while True:
            try:
                found = work(factory, settings)
            except Exception as error:
                # Database and transport errors can include private connection strings.
                logging.error("Authoring queue unavailable (%s)", type(error).__name__)
                if args.once:
                    return 1
                time.sleep(10)
                continue
            if args.once:
                return 0
            if not found:
                time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
