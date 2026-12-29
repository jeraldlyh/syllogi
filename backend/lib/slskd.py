import asyncio
import errno
import logging
import os
import shutil
from pathlib import Path
from typing import Any

import httpx

from lib.env import get_environment_variable
from lib.models.slskd import (
    SlskdDownloadDirectory,
    SlskdDownloadFile,
    SlskdDownloadResult,
    SlskdSearchFile,
    SlskdSearchResult,
    SlskdSearchStatus,
    SlskdTrackCandidate,
)
from lib.providers.metadata.musicbrainz import MusicBrainzMetadataProvider
from lib.utils import (
    find_downloaded_files,
    get_download_path,
    get_existing_track_path,
    is_track_exists_in_path,
    is_track_lossless,
    normalize_file_path,
    set_media_permissions,
)

logger = logging.getLogger(__name__)

SEARCH_POLL_INTERVAL = 10
SEARCH_MAX_RETRIES = 18

HEALTH_CHECK_TIMEOUT = 5

DOWNLOAD_RETRY_INTERVAL = 15
QUEUE_DOWNLOAD_MAX_RETRIES = 3
CHECK_DOWNLOAD_MAX_RETRIES = 40
MOVE_FILE_MAX_RETRIES = 3
MOVE_FILE_RETRY_INTERVAL = 5

TERMINAL_STATES = {
    "Completed, Cancelled",
    "Completed, TimedOut",
    "Completed, Errored",
    "Completed, Rejected",
}


async def _slskd(
    path: str,
    *,
    method: str = "GET",
    json: Any = None,
    timeout: float = 30,
) -> Any:
    """Make a request to the slskd API."""

    url = get_environment_variable("SLSKD_URL", ignore_error=False)
    api_key = get_environment_variable("SLSKD_API_KEY", ignore_error=False)

    headers = {"X-API-Key": str(api_key)}

    async with httpx.AsyncClient(verify=False, timeout=timeout) as client:
        response = await client.request(
            method=method, url=str(url).rstrip("/") + path, headers=headers, json=json
        )
        response.raise_for_status()

        if not response.content:
            return None

        content_type = response.headers.get("content-type", "")

        if "application/json" in content_type:
            return response.json()
        return response.text


async def is_slskd_reachable() -> bool:
    """Check whether slskd answers its health endpoint."""

    try:
        await _slskd("/health", timeout=HEALTH_CHECK_TIMEOUT)
        return True
    except httpx.HTTPError:
        return False


async def _search_slskd_track(search_text: str) -> str:
    """Initiate a search on slskd. Returns the search ID."""

    result = await _slskd(
        "/api/v0/searches", method="POST", json={"searchText": search_text}
    )

    return result["id"]


async def _search_track_status(search_id: str) -> SlskdSearchStatus:
    """Fetch the status of a search on slskd."""

    result = await _slskd(f"/api/v0/searches/{search_id}")

    return SlskdSearchStatus(
        id=result["id"],
        search_text=result["searchText"],
        state=result["state"],
        token=result["token"],
        file_count=result["fileCount"],
        locked_file_count=result["lockedFileCount"],
        response_count=result["responseCount"],
        is_complete=result["isComplete"],
        started_at=result["startedAt"],
        ended_at=result.get("endedAt"),
    )


async def _is_slskd_search_completed(search_id: str) -> bool:
    """Poll until search is complete. Returns True if available files were found."""

    for attempt in range(1, SEARCH_MAX_RETRIES + 1):
        search_status = await _search_track_status(search_id)

        if search_status.is_complete:
            return True

        logger.warning(
            f"[{attempt}/{SEARCH_MAX_RETRIES}] Search {search_id} not complete yet. State: {search_status.state}. "
        )
        await asyncio.sleep(SEARCH_POLL_INTERVAL)
    return False


async def _get_slskd_search_results(search_id: str) -> list[SlskdSearchResult]:
    """Fetch slskd search results for a completed search."""

    result = await _slskd(f"/api/v0/searches/{search_id}/responses")

    return [
        SlskdSearchResult(
            username=res.get("username", ""),
            files=[
                SlskdSearchFile(
                    filename=file.get("filename"),
                    size=file.get("size"),
                    is_locked=file.get("isLocked"),
                    length=file.get("length"),
                    sample_rate=file.get("sampleRate"),
                    bit_depth=file.get("bitDepth"),
                )
                for file in res.get("files")
            ],
            has_free_upload_slot=res.get("hasFreeUploadSlot"),
            locked_file_count=res.get("lockedFileCount"),
            queue_length=res.get("queueLength"),
            token=res.get("token"),
            upload_speed=res.get("uploadSpeed"),
        )
        for res in result
    ]


async def _queue_download(username: str, filename: str, size: int) -> bool:
    """Queue a download on slskd.

    Returns True if the download was successfully queued, False otherwise.
    """

    for attempt in range(1, QUEUE_DOWNLOAD_MAX_RETRIES + 1):
        try:
            logger.info(
                f"[{attempt}/{QUEUE_DOWNLOAD_MAX_RETRIES}] Queueing download for {filename} from user {username}"
            )

            await _slskd(
                f"/api/v0/transfers/downloads/{username}",
                method="POST",
                json=[{"filename": filename, "size": size}],
            )
            return True
        except httpx.HTTPError as e:
            logger.error(
                f"[{attempt}/{QUEUE_DOWNLOAD_MAX_RETRIES}] Failed to queue download for {filename}: {e}"
            )

        await asyncio.sleep(DOWNLOAD_RETRY_INTERVAL)
    return False


def _get_local_download_path(filename: str, remote_root: str | None = None) -> str:
    download_dir = str(get_environment_variable("DOWNLOAD_DIR"))
    parts = filename.replace("\\", "/").split("/")

    if remote_root is not None:
        if parts and parts[0] == remote_root:
            parts = parts[1:]
    elif len(parts) > 1:
        parts = parts[1:]

    if len(parts) >= 2:
        return os.path.join(download_dir, parts[-2], parts[-1])
    return os.path.join(download_dir, parts[-1])


async def _get_downloads() -> list[SlskdDownloadResult]:
    """Fetch current downloads from slskd."""

    result = await _slskd("/api/v0/transfers/downloads")

    downloads: list[SlskdDownloadResult] = []

    for entry in result:
        directories = entry.get("directories")
        slskd_directories: list[SlskdDownloadDirectory] = []

        for directory in directories:
            files = directory.get("files")
            slskd_files: list[SlskdDownloadFile] = []

            for file in files:
                filename = file.get("filename", "")
                dir_root = directory.get("directory", "")
                remote_root = dir_root.replace("\\", "/").split("/")[0]
                local_path = _get_local_download_path(filename, remote_root)

                slskd_files.append(
                    SlskdDownloadFile(
                        id=file.get("id"),
                        username=file.get("username"),
                        direction=file.get("direction"),
                        filename=filename,
                        size=file.get("size"),
                        start_offset=file.get("startOffset"),
                        state=file.get("state"),
                        state_description=file.get("stateDescription"),
                        requested_at=file.get("requestedAt"),
                        enqueued_at=file.get("enqueuedAt"),
                        started_at=file.get("startedAt"),
                        ended_at=file.get("endedAt"),
                        bytes_transferred=file.get("bytesTransferred"),
                        average_speed=file.get("averageSpeed"),
                        bytes_remaining=file.get("bytesRemaining"),
                        elapsed_time=file.get("elapsedTime"),
                        percent_complete=file.get("percentComplete"),
                        remaining_time=file.get("remainingTime"),
                        local_path=local_path,
                    )
                )
            slskd_directories.append(
                SlskdDownloadDirectory(
                    directory=directory.get("directory"),
                    file_count=directory.get("fileCount"),
                    files=slskd_files,
                )
            )
        downloads.append(
            SlskdDownloadResult(
                username=entry.get("username"),
                directories=slskd_directories,
            )
        )
    return downloads


async def _is_download_completed(username: str, filename: str) -> bool:
    """Poll until the download completes or fails.

    Returns True if the download completed successfully, False otherwise.
    """

    for attempt in range(1, CHECK_DOWNLOAD_MAX_RETRIES + 1):
        try:
            downloaded_file = await _get_downloaded_file(username, filename)

            if downloaded_file:
                if downloaded_file.is_downloaded():
                    await asyncio.sleep(
                        5
                    )  # Extra wait to ensure file is fully available on disk after completion
                    return True

                if downloaded_file.state in TERMINAL_STATES:
                    return False
            logger.warning(
                f"[{attempt}/{CHECK_DOWNLOAD_MAX_RETRIES}] Download for {filename} from user {username} not completed yet. State: {downloaded_file.state if downloaded_file else 'N/A'}."
            )
        except httpx.HTTPError as e:
            logger.error(f"Failed to poll download status: {e}")

        await asyncio.sleep(DOWNLOAD_RETRY_INTERVAL)
    return False


async def _get_downloaded_file(
    username: str, filename: str
) -> SlskdDownloadFile | None:
    """Fetch the downloaded file info from slskd after completion."""

    try:
        downloads = await _get_downloads()

        for download in downloads:
            if download.username != username:
                continue

            for directory in download.directories:
                for file in directory.files:
                    if file.filename == filename:
                        return file
    except httpx.HTTPError as e:
        logger.warning(f"Error fetching downloaded file info: {e}")

    return None


def _cleanup_empty_dirs(src: Path, dest: Path) -> None:
    """Remove empty directories walking up from start, stopping at (not including) stop_at."""

    current = src.resolve()
    dest = dest.resolve()

    while current != dest and current != current.parent:
        try:
            current.rmdir()
            logger.debug(f"Removed empty directory: {current}")
            current = current.parent
        except OSError:
            break


def _get_preexisting_download_paths(filename: str) -> set[str]:
    paths = set(find_downloaded_files(filename=filename))
    guessed_path = _get_local_download_path(filename)
    if os.path.isfile(guessed_path):
        paths.add(guessed_path)

    return {normalize_file_path(path) for path in paths}


def _resolve_downloaded_file(
    downloaded_file: SlskdDownloadFile,
    preexisting_paths: set[str] | None = None,
) -> str | None:
    if downloaded_file.size is None:
        return None

    excluded = {normalize_file_path(path) for path in preexisting_paths or set()}
    extension = Path(downloaded_file.filename.replace("\\", "/")).suffix.lower()
    local_path = downloaded_file.local_path or None

    if (
        local_path
        and os.path.isfile(local_path)
        and normalize_file_path(local_path) not in excluded
        and Path(local_path).suffix.lower() == extension
    ):
        try:
            if os.path.getsize(local_path) == downloaded_file.size:
                return local_path
        except OSError:
            pass

    matches = find_downloaded_files(
        filename=downloaded_file.filename,
        size=downloaded_file.size,
        exclude=excluded,
    )

    if len(matches) == 1:
        return matches[0]

    if len(matches) > 1:
        logger.warning(
            f"Ambiguous: {len(matches)} downloaded files match {downloaded_file.filename}"
        )
    return None


async def _rename_slskd_download(
    downloaded_file: SlskdDownloadFile,
    artist_name: str,
    track_name: str,
    album_name: str,
    lossless_only: bool = False,
    resolved_path: str | None = None,
    preexisting_paths: set[str] | None = None,
) -> str | None:
    """Move a completed slskd download to the standard download path.

    Mirrors the format used by the YouTube downloader:
      {DOWNLOAD_DIR}/{artist}/{album}/{track}.{ext}
    or
      {DOWNLOAD_DIR}/{artist}/{track}.{ext}

    Returns the path of the moved file, or None if no file was placed.
    """
    if resolved_path is None:
        resolved_path = _resolve_downloaded_file(downloaded_file, preexisting_paths)

    if not resolved_path:
        logger.warning(
            f"Could not locate downloaded slskd file: {downloaded_file.local_path}"
        )
        return None

    old_dir = Path(resolved_path).parent
    ext = Path(resolved_path).suffix
    target_path = get_download_path(artist_name, track_name, album_name) + ext

    if os.path.exists(target_path) and (
        normalize_file_path(resolved_path) == normalize_file_path(target_path)
        or os.path.samefile(resolved_path, target_path)
    ):
        logger.info(
            f"slskd download already at target for: {artist_name} - {track_name}"
        )
        return target_path

    track_exists = is_track_lossless if lossless_only else is_track_exists_in_path

    if track_exists(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    ):
        if lossless_only:
            logger.warning(
                f"FLAC already exists at target for: {artist_name} - {track_name}; refusing to overwrite"
            )
            return None

        logger.info(
            f"slskd file already at correct location for: {artist_name} - {track_name}"
        )
        return get_existing_track_path(
            artist_name=artist_name, track_name=track_name, album_name=album_name
        )

    if os.path.exists(target_path):
        logger.warning(
            f"Target path already exists for: {artist_name} - {track_name}; refusing to overwrite"
        )
        return None

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    is_target_path_exist = os.path.exists(target_path)

    for attempt in range(1, MOVE_FILE_MAX_RETRIES + 1):
        try:
            shutil.move(resolved_path, target_path)
            break
        except OSError as e:
            if (
                not is_target_path_exist
                and os.path.exists(target_path)
                and not os.path.samefile(resolved_path, target_path)
            ):
                os.remove(target_path)

            if e.errno == errno.EBUSY and attempt < MOVE_FILE_MAX_RETRIES:
                logger.warning(
                    f"[{attempt}/{MOVE_FILE_MAX_RETRIES}] File busy, retrying move in {MOVE_FILE_RETRY_INTERVAL}s: {resolved_path}"
                )
                await asyncio.sleep(MOVE_FILE_RETRY_INTERVAL)

    if not os.path.isfile(target_path):
        logger.error(f"Failed to move download: {resolved_path} -> {target_path}")
        return None

    set_media_permissions(target_path)
    logger.debug(f"Renamed download: {resolved_path} -> {target_path}")

    download_dir = Path(str(get_environment_variable("DOWNLOAD_DIR")))
    _cleanup_empty_dirs(src=old_dir, dest=download_dir)

    return target_path


def _get_ranked_candidates(
    entries: list[SlskdSearchResult],
    artist_name: str,
    track_name: str,
    duration: int,
    lossless_only: bool = False,
    artist_alias: str | None = None,
    album_name: str = "",
) -> list[SlskdTrackCandidate]:
    """Return all valid candidates from slskd search results, sorted by quality (best first)."""

    candidates: list[SlskdTrackCandidate] = []

    for entry in entries:
        if not entry.has_free_upload_slot:
            continue

        for file in entry.files:
            if lossless_only and not file.is_lossless():
                continue

            if file.is_available() and file.is_matching(
                artist_name=artist_name,
                track_name=track_name,
                duration=duration,
                lossless_only=lossless_only,
                artist_alias=artist_alias,
                album_name=album_name,
            ):
                candidates.append(
                    SlskdTrackCandidate(username=entry.username, file=file)
                )

    return sorted(
        candidates,
        key=lambda c: (c.file.bit_depth or 0, c.file.sample_rate or 0),
        reverse=True,
    )


def _delete_downloaded_file(
    downloaded_file: SlskdDownloadFile,
    resolved_path: str | None = None,
    preexisting_paths: set[str] | None = None,
) -> None:
    """Delete a downloaded file from disk.

    Used to clean up files that were successfully downloaded but could not be
    renamed to the standard path, so they do not live in an improper location.
    """
    if resolved_path is None:
        resolved_path = _resolve_downloaded_file(downloaded_file, preexisting_paths)

    if resolved_path:
        try:
            os.remove(resolved_path)
        except OSError as e:
            logger.warning(
                f"Failed to delete improperly named file {resolved_path}: {e}"
            )


async def _delete_slskd_search(search_id: str) -> None:
    """Delete a completed/failed search from slskd."""

    try:
        await _slskd(f"/api/v0/searches/{search_id}", method="DELETE")
    except httpx.HTTPError as e:
        logger.debug(f"Failed to delete search {search_id}: {e}")


async def _delete_slskd_download(user_id: str, file_id: str) -> None:
    """Delete completed/failed downloads from slskd."""

    try:
        await _slskd(
            f"/api/v0/transfers/downloads/{user_id}/{file_id}?remove=true",
            method="DELETE",
        )
    except httpx.HTTPError as e:
        logger.error(
            f"Failed to delete download for user {user_id} and file {file_id}: {e}"
        )


async def download_track_slskd(
    artist_name: str,
    track_name: str,
    album_name: str = "",
    duration: int = 0,
    lossless_only: bool = False,
) -> str | None:
    """Search for a track on Soulseek via slskd and download it.

    Returns the path of the downloaded file, or None if the download failed.
    """

    search_id: str | None = None
    artist_alias: str | None = None
    search_query = f"{artist_name} {track_name}"

    try:
        search_id = await _search_slskd_track(search_text=search_query)

        if not await _is_slskd_search_completed(search_id=search_id):
            return None

        results = await _get_slskd_search_results(search_id)

        if not results:
            await _delete_slskd_search(search_id)

            musicbrainz = MusicBrainzMetadataProvider()
            artist_alias = await musicbrainz.get_artist_alias(artist_name=artist_name)

            if not artist_alias or artist_alias.lower() == artist_name.lower():
                logger.warning(f"No artist alias found for {artist_name}")
                return None

            search_query = f"{artist_alias} {track_name}"

            logger.info(
                f"Retrying search with artist alias {artist_alias} for artist {artist_name!r}"
            )

            search_id = await _search_slskd_track(search_text=search_query)

            if not await _is_slskd_search_completed(search_id=search_id):
                return None

            results = await _get_slskd_search_results(search_id)

        candidates = _get_ranked_candidates(
            entries=results,
            artist_name=artist_name,
            track_name=track_name,
            duration=duration,
            lossless_only=lossless_only,
            artist_alias=artist_alias,
            album_name=album_name,
        )

        if not candidates:
            logger.warning(f"No suitable file found for: {search_query}")
            return None

        logger.info(f"Found {len(candidates)} candidate(s) for: {search_query}")

        for i, candidate in enumerate(candidates, start=1):
            downloaded_file: SlskdDownloadFile | None = None
            preexisting_paths = _get_preexisting_download_paths(candidate.file.filename)

            try:
                logger.info(
                    f"[{i}/{len(candidates)}] Downloading candidate from {candidate.username}: {candidate.file.filename}"
                )

                if not await _queue_download(
                    username=candidate.username,
                    filename=candidate.file.filename,
                    size=candidate.file.size,
                ):
                    logger.warning(
                        f"[{i}/{len(candidates)}] Failed to queue download, skipping candidate"
                    )
                    continue

                is_download_completed = await _is_download_completed(
                    candidate.username, candidate.file.filename
                )

                downloaded_file = await _get_downloaded_file(
                    candidate.username, candidate.file.filename
                )

                if is_download_completed and downloaded_file:
                    resolved_path = _resolve_downloaded_file(
                        downloaded_file, preexisting_paths
                    )
                    if not resolved_path:
                        logger.warning(
                            f"[{i}/{len(candidates)}] Could not locate downloaded file, deleting nothing"
                        )
                        continue

                    placed_path = await _rename_slskd_download(
                        downloaded_file=downloaded_file,
                        artist_name=artist_name,
                        track_name=track_name,
                        album_name=album_name,
                        lossless_only=lossless_only,
                        resolved_path=resolved_path,
                    )

                    if placed_path:
                        return placed_path

                    logger.error(
                        f"[{i}/{len(candidates)}] Download succeeded but failed to rename track, deleting candidate"
                    )
                    _delete_downloaded_file(
                        downloaded_file, resolved_path=resolved_path
                    )
                else:
                    logger.warning(
                        f"[{i}/{len(candidates)}] Download failed or incomplete, skipping candidate"
                    )
            finally:
                if downloaded_file:
                    await _delete_slskd_download(
                        downloaded_file.username, downloaded_file.id
                    )
        logger.warning(
            f"All {len(candidates)} candidate(s) exhausted for: {search_query}"
        )
        return None
    except (httpx.HTTPError, ValueError, KeyError) as e:
        logger.error(f"Failed to download '{search_query}': {e}")

        return None
    finally:
        if search_id:
            await _delete_slskd_search(search_id)
