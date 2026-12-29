import glob
import json
import logging
import os
import re
import traceback
import unicodedata
from datetime import datetime
from pathlib import Path
from time import gmtime, strftime

import pytz

from lib.env import get_environment_variable
from lib.models.provider import ProviderAuthError

DEBUG_DIRECTORY = "debug"
LOSSLESS_EXTENSIONS = {".flac"}
NON_AUDIO_EXTENSIONS = {
    ".ass",
    ".avif",
    ".bmp",
    ".cue",
    ".gif",
    ".heic",
    ".html",
    ".ico",
    ".jpeg",
    ".jpg",
    ".json",
    ".log",
    ".lrc",
    ".md5",
    ".m3u",
    ".m3u8",
    ".nfo",
    ".pdf",
    ".pls",
    ".png",
    ".sfv",
    ".srt",
    ".ssa",
    ".sub",
    ".svg",
    ".tif",
    ".tiff",
    ".txt",
    ".url",
    ".vtt",
    ".webp",
    ".xml",
}

logger = logging.getLogger(__name__)


def get_clean_name(name: str) -> str:
    """Clean a name by removing accents, special characters, and normalizing case."""

    normalized = unicodedata.normalize("NFKC", name)
    stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    lower = stripped.casefold()
    cleaned = re.compile(r"[^\w]+").sub("", lower)
    cleaned = cleaned.replace("_", "")

    return cleaned


def dump_results(file_name: str, data: dict) -> None:
    """Dump results to a JSON file for debugging purposes."""

    if not os.path.exists(DEBUG_DIRECTORY):
        os.makedirs(DEBUG_DIRECTORY)

    sanitized_file_name = re.sub(r"[^\w\-]", "_", file_name)
    debug_path = os.path.join(DEBUG_DIRECTORY, f"{sanitized_file_name}.json")
    with open(debug_path, "w") as file:
        json.dump(data, file, indent=4)


def convert_seconds_to_readable_time(seconds: float) -> str:
    """Convert seconds to a human-readable format (HH:MM:SS)."""

    return strftime("%H:%M:%S", gmtime(seconds))


def get_now() -> datetime:
    """Get the current time in the specified timezone."""

    return datetime.now(pytz.timezone(os.getenv("TZ", "Asia/Singapore")))


def format_time_with_locale(date: datetime | None) -> datetime | None:
    """Format a datetime object to the specified timezone."""

    if not date:
        return None

    return date.astimezone(pytz.timezone(os.getenv("TZ", "Asia/Singapore")))


def parse_cron_expression(cron_expression: str) -> dict:
    """Parse a cron expression into its components."""

    parts = cron_expression.split()

    if len(parts) != 5:
        raise ValueError("Invalid cron expression. Expected 5 parts.")

    return {
        "minute": parts[0],
        "hour": parts[1],
        "day": parts[2],
        "month": parts[3],
        "day_of_week": parts[4],
    }


def sanitize_filename(name: str) -> str:
    """Sanitize a filename by removing or replacing characters that are not allowed in file names."""

    illegal_chars = '\\/:*?"<>|'
    return "".join(
        char for char in unicodedata.normalize("NFD", name) if char not in illegal_chars
    ).strip()


def get_download_path(artist_name: str, track_name: str, album_name: str = "") -> str:
    """Get the directory path where a song should be downloaded based on artist and album."""
    sanitized_artist_name = sanitize_filename(name=artist_name)
    sanitized_track_name = sanitize_filename(name=track_name)

    download_dir = str(get_environment_variable("DOWNLOAD_DIR"))

    if album_name:
        sanitized_album_name = sanitize_filename(name=album_name)
        return f"{Path(download_dir)}/{sanitized_artist_name}/{sanitized_album_name}/{sanitized_track_name}"
    return f"{Path(download_dir)}/{sanitized_artist_name}/{sanitized_track_name}"


def _get_matching_track_paths(
    artist_name: str, track_name: str, album_name: str = ""
) -> list[str]:
    download_path = get_download_path(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    )
    directory = os.path.dirname(download_path)
    target_stem = unicodedata.normalize("NFC", os.path.basename(download_path))

    try:
        entries = os.listdir(directory)
    except OSError:
        return []

    matches: list[str] = []

    for entry in entries:
        path = os.path.join(directory, entry)
        if not os.path.isfile(path):
            continue

        if Path(entry).suffix.lower() in NON_AUDIO_EXTENSIONS:
            continue

        if unicodedata.normalize("NFC", Path(entry).stem) == target_stem:
            matches.append(path)

    return sorted(matches)


def get_existing_track_path(
    artist_name: str, track_name: str, album_name: str = ""
) -> str | None:
    """Return the full path of an existing track file, or None if not found."""

    existing_paths = _get_matching_track_paths(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    )
    return existing_paths[0] if existing_paths else None


def is_track_exists_in_path(
    artist_name: str, track_name: str, album_name: str = ""
) -> bool:
    """Check if a track already exists at the download path."""

    existing_path = get_existing_track_path(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    )

    return bool(existing_path)


def is_track_lossless(artist_name: str, track_name: str, album_name: str = "") -> bool:
    """Check if the existing track at the download path is in a lossless format (FLAC)."""

    existing_paths = _get_matching_track_paths(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    )

    return any(Path(p).suffix.lower() in LOSSLESS_EXTENSIONS for p in existing_paths)


def normalize_file_path(path: str) -> str:
    """Normalize a path for robust comparison across symlinks and Unicode forms."""

    return unicodedata.normalize("NFC", os.path.realpath(path))


def find_downloaded_files(
    filename: str,
    size: int | None = None,
    exclude: set[str] | None = None,
) -> list[str]:
    """Find files in DOWNLOAD_DIR matching a download's stem, extension and optional size."""

    download_dir = str(get_environment_variable("DOWNLOAD_DIR"))
    basename = os.path.basename(filename.replace("\\", "/"))
    stem = Path(basename).stem
    extension = Path(basename).suffix.lower()
    excluded = {normalize_file_path(path) for path in exclude or set()}

    candidates = glob.glob(
        os.path.join(glob.escape(download_dir), "**", glob.escape(stem) + "*"),
        recursive=True,
    )
    matches: list[str] = []

    for candidate in candidates:
        candidate_path = Path(candidate)
        if not candidate_path.is_file():
            continue

        if candidate_path.suffix.lower() != extension:
            continue

        if candidate_path.stem != stem:
            if not candidate_path.stem.startswith(stem):
                continue

            remainder = candidate_path.stem[len(stem) :]
            if not remainder or remainder[0] not in " ([_-":
                continue

        if normalize_file_path(candidate) in excluded:
            continue

        if size is not None:
            try:
                if candidate_path.stat().st_size != size:
                    continue
            except OSError:
                continue

        matches.append(candidate)

    return sorted(matches)


def find_downloaded_file(
    filename: str, size: int, exclude: set[str] | None = None
) -> str | None:
    """Find a downloaded file in DOWNLOAD_DIR by its basename, extension and size.

    Returns the full local path if exactly one match is found, None otherwise.
    """

    matches = find_downloaded_files(filename=filename, size=size, exclude=exclude)

    if len(matches) == 1:
        return matches[0]

    if len(matches) > 1:
        basename = os.path.basename(filename.replace("\\", "/"))
        stem = Path(basename).stem
        extension = Path(basename).suffix.lower()
        download_dir = str(get_environment_variable("DOWNLOAD_DIR"))
        logger.warning(
            f"Ambiguous: {len(matches)} files matching '{stem}*{extension}' with size "
            f"{size} found in {download_dir}"
        )
    return None


def set_media_permissions(path: str) -> None:
    """Set permissions on a media file and its parent directories."""

    download_dir = Path(str(get_environment_variable("DOWNLOAD_DIR"))).resolve()
    target = Path(path).resolve()

    if target.is_file():
        os.chmod(target, 0o664)

    current = target.parent
    while current != download_dir:
        os.chmod(current, 0o775)
        current = current.parent


def normalize(text: str) -> str:
    """Normalize text for Unicode-aware, case-insensitive comparison."""

    return unicodedata.normalize("NFKC", text).casefold().strip()


def normalize_unicode(text: str) -> str:
    """Normalize text to NFC, the form used for everything stored in the database.

    NFD file names such as `아이` arrives as a base letter plus combining jamo.
    """

    return unicodedata.normalize("NFC", text)


def truncate(text: str, max_length: int) -> str:
    """Truncate text to a maximum length."""

    if len(text) <= max_length:
        return text
    return text[:max_length]


def as_list(value) -> list:
    """Normalize a scalar, list/tuple or None into a list."""

    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def format_exception(e: BaseException, max_length: int = 1024) -> str:
    """Format an exception with its traceback."""

    text = (
        str(e)
        if isinstance(e, ProviderAuthError)
        else "".join(traceback.format_exception(e)).strip() or repr(e)
    )
    if len(text) <= max_length:
        return text
    return "...\n" + text[-(max_length - 4) :]
