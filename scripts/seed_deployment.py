"""Migrate PostgreSQL and seed the verified challenge catalogue."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from alembic import command
from alembic.config import Config

from backend.app.config import Settings
from scripts.import_catalogue import import_catalogue

DATASET_URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
DATASET_SHA256 = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
MAX_ARCHIVE_BYTES = 10 * 1024 * 1024


def download_catalogue(directory: Path) -> None:
    with urlopen(DATASET_URL, timeout=30) as response:
        archive = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(archive) > MAX_ARCHIVE_BYTES or sha256(archive).hexdigest() != DATASET_SHA256:
        raise ValueError("The challenge archive differs from the verified v1 release")

    with ZipFile(BytesIO(archive)) as zipped:
        for name in ("restaurants.json", "dishes.json"):
            candidates = [member for member in zipped.infolist() if PurePosixPath(member.filename).name == name]
            if len(candidates) != 1 or candidates[0].file_size > MAX_ARCHIVE_BYTES:
                raise ValueError(f"Challenge archive must contain exactly one valid {name}")
            (directory / name).write_bytes(zipped.read(candidates[0]))


def main() -> None:
    settings = Settings()
    with TemporaryDirectory() as directory:
        dataset = Path(directory)
        download_catalogue(dataset)
        command.upgrade(Config("alembic.ini"), "head")
        restaurants, dishes = import_catalogue(dataset, settings)
    print(f"Seeded {restaurants} restaurants and {dishes} dishes.")


if __name__ == "__main__":
    main()
