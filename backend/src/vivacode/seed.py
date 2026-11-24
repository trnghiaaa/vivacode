import argparse


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for seeding demo data (week-7 stub)."""
    parser = argparse.ArgumentParser(description="Seed VivaCode demo data.")
    parser.add_argument(
        "--load-test",
        action="store_true",
        help="Add load-test students and vivas to the demo course.",
    )
    parser.parse_args(argv)
    print(
        "Demo seed data is not implemented yet (scheduled for week 7). "
        "No database changes were made."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
