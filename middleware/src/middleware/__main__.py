"""``python -m middleware``: run the server or one of its commands."""

import argparse
import os
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description="StudyLoop’s server and its commands")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "literature", "templates", "seed-example"],
        help="serve (default); literature: bring the library of published studies up "
        "to date now; templates: check them; seed-example: add the example study",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite DB path (overrides MIDDLEWARE_DB; "
        "ignored when DATABASE_URL is set)",
    )
    args = parser.parse_args()

    if args.db and not os.environ.get("DATABASE_URL"):
        os.environ["MIDDLEWARE_DB"] = args.db

    if args.command == "serve":
        import uvicorn

        from middleware.app import create_app
        from middleware.settings import Settings

        settings = Settings()
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)

    elif args.command == "literature":
        import logging

        from middleware import literature
        from middleware.db import make_session_factory
        from middleware.settings import Settings

        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        factory = make_session_factory(Settings().db_url)
        with factory() as s:
            literature.plant(s)
            s.commit()
        failed = literature.refresh(factory)
        with factory() as s:
            now = literature.status(s)
        print(
            f"{now['papers']:,} papers from {now['venuesRead']} of {now['venues']} "
            f"venues, up to {now['updated'] or 'never'}"
        )
        sys.exit(1 if failed else 0)

    elif args.command == "templates":
        from middleware import designs

        try:
            found = designs.catalogue()
        except designs.DesignError as problem:
            sys.exit(str(problem))
        for design in found:
            people = design["protocol"]["participants"]["planned"]
            print(f"{design['id']}: {design['title']}, {people} people")

    elif args.command == "seed-example":
        from middleware.example_study import seed_example

        try:
            result = seed_example()
        except RuntimeError as exc:
            print(f"seed-example: {exc}", file=sys.stderr)
            sys.exit(1)
        if not result["created"]:
            print(f"{result['studyId']}: already present, nothing changed")
        else:
            print(
                f"{result['studyId']}: {result['title']}\n"
                f"  {result['participantLinks']} participant links, "
                f"{result['sessions']} simulated sessions, "
                f"{result['events']} events, all marked synthetic\n"
                "  Everything exported from it says that nobody took part."
            )
        sys.exit(0)


if __name__ == "__main__":
    main()
