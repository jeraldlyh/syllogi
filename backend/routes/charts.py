import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query
from pydantic import BaseModel, Field

from db.download_session import create_download_session, get_download_sessions
from db.models.download_session import DownloadSession, DownloadSessionStatus
from db.session import SessionDep
from lib.download import download_single_track
from lib.env import is_lastfm_configured
from lib.models.common import ExternalTrack
from lib.models.provider import ProviderAuthError
from lib.providers import get_provider
from lib.providers.metadata.deezer import DeezerMetadataProvider
from lib.providers.metadata.lastfm import LastFMMetadataProvider
from lib.providers.metadata.musicbrainz import MusicBrainzMetadataProvider
from lib.track import is_track_in_provider

logger = logging.getLogger(__name__)

router = APIRouter()


class DownloadTrackRequest(BaseModel):
    artist_name: str = Field(min_length=1)
    track_name: str = Field(min_length=1)
    image_url: str = Field(default="", max_length=2048)


@router.get(
    path="/trending",
    summary="Get trending tracks",
    description="Retrieve the current top trending tracks.",
    responses={
        200: {
            "description": "List of trending tracks retrieved successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": [
                            {
                                "artist_name": "The Weeknd",
                                "track_name": "Blinding Lights",
                                "duration": 200,
                                "listeners": 5000000,
                                "playcount": 100000000,
                                "musicbrainz_id": "abc123",
                                "image_url": "https://cdn-images.dzcdn.net/images/cover/abc/500x500-000000-80-0-0.jpg",
                                "exists": False,
                            }
                        ],
                    }
                }
            },
        }
    },
)
async def _get_trending_tracks(
    limit: Annotated[
        int, Query(description="Number of tracks to return", ge=1, le=100)
    ] = 50,
) -> list[dict]:
    provider = get_provider()

    if is_lastfm_configured():
        try:
            tracks = await LastFMMetadataProvider().get_chart_top_tracks(limit=limit)
        except ProviderAuthError:
            logger.warning(
                "Last.fm rejected the API key; falling back to Deezer for charts"
            )
            tracks = await DeezerMetadataProvider().get_chart_top_tracks(limit=limit)
        else:
            await asyncio.gather(*[track.ensure_metadata() for track in tracks])
    else:
        tracks = await DeezerMetadataProvider().get_chart_top_tracks(limit=limit)

    provider_statuses = await asyncio.gather(
        *[
            is_track_in_provider(
                provider=provider,
                artist_name=track.artist_name,
                track_name=track.track_name,
                album_name=track.album_name,
                duration=track.duration,
            )
            for track in tracks
        ]
    )
    return [
        {**track.to_dict(), "exists": exists}
        for track, exists in zip(tracks, provider_statuses)
    ]


@router.post(
    path="/track",
    summary="Download a track",
    description="Trigger a background download for a single track by artist and title.",
    responses={
        200: {
            "description": "Download started successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"message": "Download started"},
                    }
                }
            },
        }
    },
)
async def _download_track(
    item: DownloadTrackRequest,
    background_tasks: BackgroundTasks,
    session: SessionDep,
) -> dict[str, str]:
    provider = get_provider()
    track = ExternalTrack(
        artist_name=item.artist_name,
        track_name=item.track_name,
        album_name="",
        year="",
        duration=0,
    )
    download_session = DownloadSession(
        artist_name=item.artist_name,
        track_name=item.track_name,
        image_url=item.image_url,
        status=DownloadSessionStatus.pending,
    )
    create_download_session(session, download_session)
    background_tasks.add_task(
        download_single_track,
        download_session_id=download_session.id,
        track=track,
        provider=provider,
    )
    return {"message": "Download started"}


@router.get(
    path="/downloads",
    summary="Get chart downloads",
    description="Retrieve recent chart download requests and their statuses.",
    responses={
        200: {
            "description": "Chart downloads retrieved successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": [
                            {
                                "id": "2baf7b6b-87de-4289-bdd8-42f138f8c9e1",
                                "artist_name": "The Weeknd",
                                "track_name": "Blinding Lights",
                                "status": "completed",
                            }
                        ],
                    }
                }
            },
        }
    },
)
async def _get_download_sessions(session: SessionDep) -> list[dict]:
    downloads = get_download_sessions(session, limit=20)
    return [download.to_dict() for download in downloads]


@router.get(
    path="/search",
    summary="Search for artists and tracks",
    description="Free-text search for artists and tracks. Returns matching artists from MusicBrainz and tracks from Deezer.",
    responses={
        200: {
            "description": "Search results retrieved successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {
                            "artists": [
                                {
                                    "id": "a74b1b7f-71a5-4028-9831-c43e3266b76e",
                                    "name": "Radiohead",
                                    "image_url": "https://cdn-images.dzcdn.net/images/artist/abc/500x500-000000-80-0-0.jpg",
                                }
                            ],
                            "tracks": [
                                {
                                    "artist_name": "Radiohead",
                                    "track_name": "Creep",
                                    "album_name": "Pablo Honey",
                                    "duration": 238,
                                    "image_url": "https://cdn-images.dzcdn.net/images/cover/abc/500x500-000000-80-0-0.jpg",
                                    "exists": False,
                                }
                            ],
                        },
                    }
                }
            },
        }
    },
)
async def _search_catalog(
    q: Annotated[
        str, Query(description="Free-text search query", min_length=1, max_length=200)
    ],
) -> dict:
    mb_provider = MusicBrainzMetadataProvider()
    deezer_provider = DeezerMetadataProvider()
    provider = get_provider()

    artists, tracks = await asyncio.gather(
        mb_provider.search_artists(query=q, limit=5),
        deezer_provider.search_tracks(artist_name="", track_name=q, limit=10),
    )

    await asyncio.gather(*[artist.ensure_metadata() for artist in artists])

    track_exists = await asyncio.gather(
        *[
            is_track_in_provider(
                provider=provider,
                artist_name=track.artist_name,
                track_name=track.track_name,
                album_name=track.album_name,
                duration=track.get_duration(),
            )
            for track in tracks
        ]
    )

    return {
        "artists": [artist.to_dict() for artist in artists],
        "tracks": [
            {
                "artist_name": track.artist_name,
                "track_name": track.track_name,
                "album_name": track.album_name,
                "duration": track.get_duration(),
                "image_url": track.image_url,
                "exists": exists,
            }
            for track, exists in zip(tracks, track_exists)
        ],
    }


@router.get(
    path="/artist/{artist_name}",
    summary="Get artist metadata",
    description="Retrieve artist metadata and tracks from MusicBrainz by artist name. Returns artist: null when not found.",
    responses={
        200: {
            "description": "Artist metadata (or null if not found)",
            "content": {
                "application/json": {
                    "examples": {
                        "found": {
                            "summary": "Artist found",
                            "value": {
                                "artist": {
                                    "id": "a74b1b7f-71a5-4028-9831-c43e3266b76e",
                                    "name": "Radiohead",
                                    "type": "Group",
                                    "country": "GB",
                                    "gender": "",
                                    "life_span": {
                                        "begin": "1985",
                                        "end": None,
                                    },
                                    "area": "United Kingdom",
                                    "begin_area": "Abingdon",
                                    "tags": [
                                        "alternative rock",
                                        "art rock",
                                        "electronic",
                                    ],
                                    "aliases": ["On a Friday"],
                                },
                                "tracks": [
                                    {
                                        "title": "Creep",
                                        "duration": 238,
                                        "exists": False,
                                    },
                                    {
                                        "title": "Karma Police",
                                        "duration": 264,
                                        "exists": True,
                                    },
                                ],
                                "albums": [
                                    {
                                        "id": "3d9f90fa-5d7c-38c2-9a1e-3dbf3d0c1e6a",
                                        "title": "Pablo Honey",
                                        "type": "Album",
                                        "secondary_types": [],
                                        "release_date": "1993-02-22",
                                        "year": "1993",
                                        "image_url": "https://coverartarchive.org/release-group/3d9f90fa-5d7c-38c2-9a1e-3dbf3d0c1e6a/front-250",
                                    }
                                ],
                            },
                        },
                        "not_found": {
                            "summary": "Artist not found",
                            "value": {"artist": None, "tracks": [], "albums": []},
                        },
                    },
                }
            },
        },
    },
)
async def _get_artist_info(
    artist_name: str,
    locale: str | None = Query(
        default=None,
        description="Browser locale (e.g. en-US, ja). Excludes aliases matching the user's language.",
    ),
) -> dict:
    mb_provider = MusicBrainzMetadataProvider()
    artist_info = await mb_provider.get_artist_info(
        artist_name=artist_name, locale=locale
    )

    if not artist_info:
        return {"artist": None, "tracks": [], "albums": []}

    _, (mb_tracks, albums) = await asyncio.gather(
        artist_info.ensure_metadata(),
        mb_provider.get_artist_recordings_and_albums(
            artist_mbid=artist_info.id, limit=100
        ),
    )
    mb_tracks = list(set(mb_tracks))

    await asyncio.gather(*[track.ensure_metadata() for track in mb_tracks])

    tracks = await asyncio.gather(*[track.to_dict() for track in mb_tracks])

    return {
        "artist": artist_info.to_dict(),
        "tracks": tracks,
        "albums": [album.to_dict() for album in albums],
    }


@router.get(
    path="/album",
    summary="Get album info",
    description="Retrieve album metadata and tracklist by artist and album name.",
    responses={
        200: {
            "description": "Album metadata retrieved successfully",
        }
    },
)
async def _get_album_info(
    artist_name: str = Query(description="Artist name"),
    album_name: str = Query(description="Album name"),
) -> dict:
    mb_provider = MusicBrainzMetadataProvider()
    album_info = await mb_provider.get_album_info(
        artist_name=artist_name, album_name=album_name
    )

    if not album_info:
        return {"album": None, "tracks": []}

    await album_info.ensure_metadata()
    return await album_info.to_dict()
