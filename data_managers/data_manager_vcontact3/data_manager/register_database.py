import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        description="Register a vCONTACT3 reference database in Galaxy."
    )
    parser.add_argument("--database", required=True)
    parser.add_argument("--requested-version", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    database = Path(args.database)

    versions = sorted(
        path.stem
        for path in database.glob("*.json")
        if path.stem.isdigit()
        and (database / f"v{path.stem}").is_dir()
    )

    if len(versions) != 1:
        raise SystemExit(
            "ERROR: Expected exactly one downloaded vCONTACT3 "
            "database version."
        )

    version = versions[0]

    if (
        args.requested_version != "latest"
        and args.requested_version != version
    ):
        raise SystemExit(
            "ERROR: Downloaded database version does not match "
            "the requested version."
        )

    with (database / f"{version}.json").open() as handle:
        json.load(handle)

    version_dir = database / f"v{version}"

    if not any(path.is_file() for path in version_dir.rglob("*")):
        raise SystemExit(
            "ERROR: Extracted database directory is empty."
        )

    data = {
        "data_tables": {
            "vcontact3": [
                {
                    "value": version,
                    "name": f"Version {version}",
                    "version": version,
                    "path": "database",
                }
            ]
        }
    }

    with Path(args.output).open("w") as handle:
        json.dump(data, handle, indent=2)

    print(f"Registered vCONTACT3 database version {version}")


if __name__ == "__main__":
    main()
