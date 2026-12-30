import asyncio
import logging
import os
import uuid
from pathlib import Path

from fastapi import HTTPException, status

from db.download_session import get_download_session_by_id, update_download_session
from db.models.download_session import DownloadSession, DownloadSessionStatus
from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.session import get_isolated_session
from db.upgrade_session import get_upgrade_session_by_id, update_upgrade_session
from lib.env import is_slskd_configured
from lib.library import get_library_directory, trigger_library_sweep
from lib.models.common import ExternalTrack
from lib.models.provider import ProviderTrack
from lib.playlist_restore import (
    PlaylistEntrySnapshot,
    restore_playlists,
    snapshot_playlists,
)
from lib.providers.metadata.musicbrainz import MusicBrainzMetadataProvider
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.slskd import download_track_slskd
from lib.tagger import carry_over_metadata, tag_audio_file
from lib.track import find_track
from lib.utils import (
    LOSSLESS_EXTENSIONS,
    format_exception,
    get_existing_track_path,
    get_now,
    is_track_exists_in_path,
    is_track_lossless,
    normalize_unicode,
)
from lib.youtube import download_track_youtube

logger = logging.getLogger(__name__)


MAX_ERROR_MESSAGE_LENGTH = 1024

_upgrade_lock = asyncio.Lock()


class LosslessUpgradeError(Exception):
    """Raised when a lossless upgrade cannot safely replace the original file."""


def _truncate_error_message(message: str) -> str:
    if len(message) <= MAX_ERROR_MESSAGE_LENGTH:
        return message

    return f"{message[: MAX_ERROR_MESSAGE_LENGTH - 1]}…"


def _format_playlist_error(failed_playlists: list[str]) -> str:
    return _truncate_error_message(
        f"Could not restore to: {', '.join(failed_playlists)}"
    )


def _exception_summary(e: Exception) -> str:
    return str(e) or type(e).__name__


def _library_relative_path(path: str | None) -> str:
    if not path:
        return ""

    try:
        return normalize_unicode(
            str(Path(path).resolve().relative_to(get_library_directory()))
        )
    except OSError, RuntimeError, TypeError, ValueError:
        return ""


async def download_missing_tracks(
    *,
    missing_tracks: list[ExternalTrack],
) -> tuple[list[ExternalTrack], list[ExternalTrack]]:
    """Download a list of missing songs.

    Attempts to download each track in the following order:
    1. slskd
    2. yt-dlp (fallback)

    Returns a tuple of (successfully downloaded, still missing).
    """
    logger.info(f"Attempting to download {len(missing_tracks)} missing tracks...")

    is_slskd_enabled = is_slskd_configured()
    found_tracks_after_download: list[ExternalTrack] = []
    missing_tracks_after_download: list[ExternalTrack] = []

    for song in missing_tracks:
        artist_name = song.artist_name
        track_name = song.track_name
        album_name = song.album_name
        duration = song.duration

        if album_name is None:
            formatted_name = f"{artist_name} {track_name}"
        else:
            formatted_name = f"{artist_name} {album_name}: {track_name}"

        if is_track_exists_in_path(
            artist_name=artist_name, track_name=track_name, album_name=album_name
        ):
            logger.info(f"{formatted_name}: ALREADY EXISTS")
            found_tracks_after_download.append(song)
            continue

        is_download_success = False

        if is_slskd_enabled:
            logger.info(f"Downloading with slskd: {formatted_name}")
            is_download_success = await download_track_slskd(
                artist_name=artist_name,
                track_name=track_name,
                album_name=album_name,
                duration=duration,
            )

        if not is_download_success:
            if is_slskd_enabled:
                logger.info(
                    f"slskd failed, falling back to yt-dlp for: {formatted_name}"
                )
            is_download_success = await download_track_youtube(
                artist_name=artist_name,
                track_name=track_name,
                album_name=album_name,
            )

        if is_download_success:
            found_tracks_after_download.append(song)
            existing_path = get_existing_track_path(
                artist_name=artist_name, track_name=track_name, album_name=album_name
            )

            if existing_path:
                provider = MusicBrainzMetadataProvider()
                mb_track = await provider.get_artist_track(
                    artist_name=artist_name, track_name=track_name
                )
                await tag_audio_file(
                    file_path=existing_path,
                    artist_name=artist_name,
                    track_name=mb_track.track_name if mb_track else track_name,
                    album_name=mb_track.album_name if mb_track else album_name,
                    year=song.year,
                    genres=mb_track.genres if mb_track else [],
                    duration=duration,
                    musicbrainz_id=mb_track.id if mb_track else "",
                )
            logger.info(f"{formatted_name}: DOWNLOADED")
        else:
            missing_tracks_after_download.append(song)
            logger.warning(f"{formatted_name}: STILL MISSING")

    return found_tracks_after_download, missing_tracks_after_download


async def upgrade_track(
    *,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
    existing_path: str,
) -> str | None:
    """Attempt to upgrade a single track to FLAC via slskd.

    The existing file is only removed after the lossless download succeeds and
    its tags and cover art have been carried over.
    """

    if not is_slskd_configured():
        return None

    formatted_name = f"{artist_name} - {album_name}: {track_name}"
    logger.info(f"{formatted_name}: Attempting lossless upgrade via slskd")

    if is_track_lossless(
        artist_name=artist_name, track_name=track_name, album_name=album_name
    ):
        raise LosslessUpgradeError(
            "A FLAC file already exists at the target; refusing to overwrite it"
        )

    flac_path = await download_track_slskd(
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        duration=duration,
        lossless_only=True,
    )

    if not flac_path:
        logger.info(f"{formatted_name}: LOSSLESS UPGRADE FAILED, keeping original file")
        return None

    if Path(flac_path).suffix.lower() not in LOSSLESS_EXTENSIONS or not os.path.exists(
        flac_path
    ):
        raise LosslessUpgradeError(
            "Lossless download finished but the FLAC file could not be located; original file kept"
        )

    try:
        await carry_over_metadata(
            existing_path, flac_path, artist_name=artist_name, album_name=album_name
        )
    except Exception as e:
        logger.warning(
            f"{formatted_name}: Failed to carry over metadata to {flac_path}: {e}"
        )
        try:
            os.remove(flac_path)
        except OSError as remove_error:
            logger.warning(
                f"{formatted_name}: Failed to remove untagged FLAC: {remove_error}"
            )
            raise LosslessUpgradeError(
                "Downloaded FLAC could not be tagged and could not be removed; original file kept"
            ) from remove_error

        raise LosslessUpgradeError(
            "Downloaded FLAC could not be tagged and was removed; original file kept"
        ) from e

    if Path(existing_path).suffix.lower() not in LOSSLESS_EXTENSIONS:
        try:
            os.remove(existing_path)
        except OSError as e:
            logger.warning(f"{formatted_name}: Failed to remove non-lossless file: {e}")

    logger.info(f"{formatted_name}: UPGRADED TO LOSSLESS")

    return flac_path


async def upgrade_non_lossless_tracks(
    *,
    tracks: list[ProviderTrack],
) -> list[ProviderTrack]:
    """Attempt to upgrade non-lossless tracks to FLAC via slskd.

    For each track that exists on disk in a non-lossless format, a lossless
    download is attempted. The old file is only removed after the download
    succeeds, so a failed upgrade keeps the original file.

    Returns a list of tracks that were successfully upgraded.
    """
    if not is_slskd_configured():
        return []

    upgraded: list[ProviderTrack] = []

    for track in tracks:
        artist_name = track.artists[0] if track.artists else ""
        track_name = track.track_name
        album_name = track.album_name
        duration = int(track.duration_ticks / 10_000_000) if track.duration_ticks else 0

        if not is_track_exists_in_path(
            artist_name=artist_name, track_name=track_name, album_name=album_name
        ):
            continue

        if is_track_lossless(
            artist_name=artist_name, track_name=track_name, album_name=album_name
        ):
            continue

        existing_path = get_existing_track_path(
            artist_name=artist_name, track_name=track_name, album_name=album_name
        )

        if not existing_path:
            continue

        try:
            is_success = await upgrade_track(
                artist_name=artist_name,
                track_name=track_name,
                album_name=album_name,
                duration=duration,
                existing_path=existing_path,
            )
        except LosslessUpgradeError as e:
            logger.warning(
                f"Failed to upgrade {artist_name} - {album_name}: {track_name}: {e}"
            )
            continue

        if is_success:
            upgraded.append(track)

    return upgraded


async def download_single_track(
    *,
    provider: MusicPlaylistProvider,
    download_session_id: uuid.UUID,
    track: ExternalTrack,
) -> None:
    """Download a single chart track."""

    download_session: DownloadSession | None = None

    with get_isolated_session() as session:
        try:
            download_session = get_download_session_by_id(session, download_session_id)
            if not download_session:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Unable to find download session with ID: {download_session_id}",
                )

            download_session.status = DownloadSessionStatus.downloading
            update_download_session(session, download_session)

            is_exist_locally = is_track_exists_in_path(
                artist_name=track.artist_name,
                track_name=track.track_name,
                album_name=track.album_name,
            )

            if is_exist_locally:
                provider_track = await find_track(
                    provider=provider,
                    artist_name=track.artist_name,
                    track_name=track.track_name,
                    album_name=track.album_name,
                    year=track.year,
                    duration=track.duration,
                )
                if provider_track.is_not_found():
                    await provider.rescan_library()
                download_session.status = DownloadSessionStatus.existed
            else:
                found, _ = await download_missing_tracks(missing_tracks=[track])

                if found:
                    await provider.rescan_library()

                download_session.status = (
                    DownloadSessionStatus.completed
                    if found
                    else DownloadSessionStatus.failed
                )

            download_session.finished_at = get_now()

        except Exception as e:
            logger.exception("Download session failed")
            if download_session:
                download_session.status = DownloadSessionStatus.failed
                download_session.finished_at = get_now()
                download_session.error_message = format_exception(e)
        finally:
            if download_session:
                update_download_session(session, download_session)


async def upgrade_track_task(
    *,
    provider: MusicPlaylistProvider,
    upgrade_session_id: uuid.UUID,
    existing_path: str,
    duration: int,
) -> None:
    """Upgrade a single library track to lossless."""

    async with _upgrade_lock:
        upgrade_session: UpgradeSession | None = None
        final_status = UpgradeSessionStatus.failed
        final_error_message: str | None = None
        final_restored_playlists = 0
        final_finished_at = None

        with get_isolated_session() as session:
            try:
                upgrade_session = get_upgrade_session_by_id(session, upgrade_session_id)
                if not upgrade_session:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Unable to find upgrade session with ID: {upgrade_session_id}",
                    )

                final_restored_playlists = upgrade_session.restored_playlists
                upgrade_session.status = UpgradeSessionStatus.downloading
                update_upgrade_session(session, upgrade_session)

                old_track_id: str | None = None
                snapshots: list[PlaylistEntrySnapshot] = []
                snapshot_failed = False
                snapshot_failed_playlists: list[str] = []
                snapshot_track_missing = False

                try:
                    (
                        old_track_id,
                        snapshots,
                        snapshot_failed_playlists,
                    ) = await snapshot_playlists(
                        provider,
                        artist_name=upgrade_session.artist_name,
                        track_name=upgrade_session.track_name,
                        album_name=upgrade_session.album_name,
                        duration=duration,
                        path=upgrade_session.path,
                    )
                    snapshot_track_missing = old_track_id is None
                except Exception:
                    logger.exception("Failed to snapshot playlists")
                    old_track_id, snapshots = None, []
                    snapshot_failed = True

                new_track_path = await upgrade_track(
                    artist_name=upgrade_session.artist_name,
                    track_name=upgrade_session.track_name,
                    album_name=upgrade_session.album_name,
                    duration=duration,
                    existing_path=existing_path,
                )

                if new_track_path:
                    final_status = UpgradeSessionStatus.completed
                    new_relative_path = _library_relative_path(new_track_path)
                    error_parts: list[str] = []

                    if snapshot_failed:
                        error_parts.append(
                            "Playlist snapshot failed; playlists were not updated"
                        )
                    elif snapshot_track_missing:
                        error_parts.append(
                            "Could not identify the track on the music server; playlists were not updated"
                        )

                    rescan_error: str | None = None

                    try:
                        await provider.wait_for_rescan()
                    except Exception as e:
                        logger.exception("Failed to rescan library after upgrade")
                        rescan_error = f"Library rescan failed: {_exception_summary(e)}"

                    try:
                        restored_count, failed_playlists = await restore_playlists(
                            provider,
                            snapshots,
                            old_track_id=old_track_id or "",
                            artist_name=upgrade_session.artist_name,
                            track_name=upgrade_session.track_name,
                            album_name=upgrade_session.album_name,
                            duration=duration,
                            path=new_relative_path,
                        )
                    except Exception:
                        logger.exception("Failed to restore playlists")
                        restored_count = 0
                        failed_playlists = list(
                            dict.fromkeys(
                                snapshot.playlist_name for snapshot in snapshots
                            )
                        )

                    final_restored_playlists = restored_count
                    failed_playlists = list(
                        dict.fromkeys(snapshot_failed_playlists + failed_playlists)
                    )

                    if failed_playlists:
                        error_parts.append(_format_playlist_error(failed_playlists))

                    if rescan_error:
                        error_parts.append(rescan_error)

                    try:
                        trigger_library_sweep(force=True)
                    except Exception:
                        logger.exception(
                            "Failed to trigger library sweep after upgrade"
                        )
                        error_parts.append("Library sweep failed to start")

                    final_error_message = (
                        _truncate_error_message("; ".join(error_parts))
                        if error_parts
                        else None
                    )
                else:
                    final_status = UpgradeSessionStatus.failed
                    final_error_message = (
                        "No lossless match found on Soulseek; original file kept"
                    )

                final_finished_at = get_now()

            except LosslessUpgradeError as e:
                logger.warning(f"Upgrade session failed: {e}")
                if upgrade_session:
                    final_status = UpgradeSessionStatus.failed
                    final_finished_at = get_now()
                    final_error_message = _truncate_error_message(str(e))
            except Exception as e:
                logger.exception("Upgrade session failed")
                if upgrade_session:
                    if final_status == UpgradeSessionStatus.completed:
                        final_error_message = _truncate_error_message(
                            f"Upgrade completed but a later step failed: "
                            f"{format_exception(e)}"
                        )
                    else:
                        final_status = UpgradeSessionStatus.failed
                        final_error_message = _truncate_error_message(
                            format_exception(e)
                        )

                    final_finished_at = get_now()
            finally:
                if upgrade_session:
                    session.rollback()
                    upgrade_session.status = final_status
                    upgrade_session.finished_at = final_finished_at
                    upgrade_session.error_message = final_error_message
                    upgrade_session.restored_playlists = final_restored_playlists
                    update_upgrade_session(session, upgrade_session)
