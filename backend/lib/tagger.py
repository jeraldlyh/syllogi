import base64
import logging
import os
import re
import unicodedata

from fastapi import HTTPException
from mutagen import MutagenError
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, UFID, USLT
from mutagen.mp3 import MP3
from mutagen.oggopus import OggOpus

from lib.cover_art import (
    download_cover_art,
    get_image_mime,
    search_cover_art_candidates,
)
from lib.models.library import AudioTags
from lib.providers.lyrics.lrclib import LRCLIBLyricsProvider
from lib.utils import as_list

logger = logging.getLogger(__name__)


LRC_TIMESTAMP = re.compile(r"(?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]\s*)+")
LRC_LINE_TIMESTAMP = re.compile(r"^\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")
MUSICBRAINZ_UFID_OWNER = "http://musicbrainz.org"
SUPPORTED_EXTENSIONS = (".flac", ".mp3", ".opus")
MAX_COVER_ART_ATTEMPTS = 3
VORBIS_FRAMES = {
    "title": "TITLE",
    "artist": "ARTIST",
    "album": "ALBUM",
    "date": "DATE",
    "genres": "GENRE",
    "lyrics": "LYRICS",
    "musicbrainz_id": "MUSICBRAINZ_TRACKID",
}
ID3_FRAMES = {
    "title": "TIT2",
    "artist": "TPE1",
    "album": "TALB",
    "date": "TDRC",
    "genres": "TCON",
    "lyrics": "USLT",
    "musicbrainz_id": "UFID",
}
CARRY_OVER_TAGS = {
    "artist": "ARTIST",
    "albumartist": "ALBUMARTIST",
    "tracknumber": "TRACKNUMBER",
    "tracktotal": "TRACKTOTAL",
    "totaltracks": "TRACKTOTAL",
    "discnumber": "DISCNUMBER",
    "disctotal": "DISCTOTAL",
    "totaldiscs": "DISCTOTAL",
}
MP3_TAGS = {
    "TPE1": "ARTIST",
    "TPE2": "ALBUMARTIST",
    "TRCK": "TRACKNUMBER",
    "TPOS": "DISCNUMBER",
}


def resolve_existing_path(file_path: str) -> str:
    """Returns the path that exists on disk, normalizing Unicode if necessary."""

    if os.path.exists(file_path):
        return file_path

    for form in ("NFC", "NFD"):
        candidate = unicodedata.normalize(form, file_path)

        if candidate != file_path and os.path.exists(candidate):
            return candidate
    return file_path


def get_extension(file_path: str) -> str:
    """Return the lowercased file extension."""

    return os.path.splitext(file_path)[1].lower()


def is_synced_lyrics(text: str) -> bool:
    """Check whether the lyrics carry LRC timestamps."""

    if not text:
        return False

    return any(LRC_LINE_TIMESTAMP.match(line.strip()) for line in text.splitlines())


def get_tag_frames(file_path: str) -> dict[str, str]:
    """Return the container's tag name for each editable field.

    FLAC and Opus store Vorbis comments; MP3 stores ID3v2 frames.
    """

    if get_extension(file_path) == ".mp3":
        return dict(ID3_FRAMES)
    return dict(VORBIS_FRAMES)


def get_lyrics_tag(tags) -> str | None:
    """Extract the LYRICS value from a mutagen Vorbis-style tag dict."""
    if tags is None:
        return None

    value = tags.get("LYRICS")

    if isinstance(value, (list, tuple)):
        return "\n".join(str(part) for part in value)
    return value if isinstance(value, str) else None


def is_valid_lyrics(text: str | None) -> bool:
    """Verifies if the text contains meaningful lyrics content."""
    if not text or not text.strip():
        return False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if LRC_TIMESTAMP.fullmatch(stripped):
            continue
        return True

    return False


def _get_first_value(value) -> str:
    """Read the first entry of a mutagen tag value, which may be a list or a scalar."""

    if value is None:
        return ""

    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value)


def _read_vorbis_tags(tags) -> AudioTags:
    """Read editable tags from a Vorbis comment block (FLAC and Opus)."""

    if tags is None:
        return AudioTags()

    return AudioTags(
        title=_get_first_value(tags.get("TITLE")),
        artist=_get_first_value(tags.get("ARTIST")),
        album=_get_first_value(tags.get("ALBUM")),
        date=_get_first_value(tags.get("DATE")),
        genres=[str(genre) for genre in (tags.get("GENRE") or [])],
        lyrics=get_lyrics_tag(tags) or "",
        musicbrainz_id=_get_first_value(tags.get("MUSICBRAINZ_TRACKID")),
    )


def _read_id3_tags(tags: ID3 | None) -> AudioTags:
    """Read editable tags from an ID3v2 tag block (MP3)."""

    if tags is None:
        return AudioTags()

    def text(frame_id: str) -> str:
        frame = tags.get(frame_id)
        return str(frame.text[0]) if frame and frame.text else ""

    genre_frame = tags.get("TCON")
    genres = [str(genre) for genre in genre_frame.text] if genre_frame else []

    lyrics = ""
    for frame in tags.getall("USLT"):
        if frame.text:
            lyrics = str(frame.text)
            break

    musicbrainz_id = ""
    for frame in tags.getall("UFID"):
        if frame.owner == MUSICBRAINZ_UFID_OWNER:
            musicbrainz_id = frame.data.decode("utf-8", errors="ignore")
            break

    if not musicbrainz_id:
        for frame in tags.getall("TXXX"):
            if frame.desc == "MusicBrainz Track Id" and frame.text:
                musicbrainz_id = str(frame.text[0])
                break

    return AudioTags(
        title=text("TIT2"),
        artist=text("TPE1"),
        album=text("TALB"),
        date=text("TDRC"),
        genres=genres,
        lyrics=lyrics,
        musicbrainz_id=musicbrainz_id,
    )


def read_audio_tags(file_path: str) -> tuple[AudioTags, int] | None:
    """Read the editable tags and duration of an audio file.

    Returns a tuple of (tags, duration in seconds), or None if the file cannot be read.
    """

    try:
        readable_path = resolve_existing_path(file_path)
        extension = get_extension(file_path)

        if extension == ".flac":
            audio = FLAC(readable_path)
            tags = _read_vorbis_tags(audio.tags)
        elif extension == ".opus":
            audio = OggOpus(readable_path)
            tags = _read_vorbis_tags(audio.tags)
        elif extension == ".mp3":
            audio = MP3(readable_path)
            tags = _read_id3_tags(audio.tags)
        else:
            return None

        duration = int(audio.info.length) if audio.info else 0

        return tags, duration
    except MutagenError, OSError, KeyError, ValueError:
        logger.warning(f"Failed to read tags: {file_path}")
        return None


def _write_vorbis_tags(audio, tags: AudioTags) -> None:
    """Write the full editable tag set to a Vorbis comment block, clearing empty fields."""

    if audio.tags is None:
        audio.add_tags()

    values = {
        "TITLE": [tags.title] if tags.title else [],
        "ARTIST": [tags.artist] if tags.artist else [],
        "ALBUM": [tags.album] if tags.album else [],
        "DATE": [tags.date] if tags.date else [],
        "GENRE": tags.genres,
        "LYRICS": [tags.lyrics] if tags.lyrics else [],
        "MUSICBRAINZ_TRACKID": [tags.musicbrainz_id] if tags.musicbrainz_id else [],
    }

    for key, value in values.items():
        if value:
            audio[key] = value
        elif key in audio:
            del audio[key]

    audio.save()


def _write_id3_tags(audio: MP3, tags: AudioTags) -> None:
    """Write the full editable tag set to an ID3v2 tag block, clearing empty fields."""

    if audio.tags is None:
        audio.add_tags()

    assert audio.tags is not None
    id3: ID3 = audio.tags

    frames = {
        "TIT2": TIT2(encoding=3, text=[tags.title]) if tags.title else None,
        "TPE1": TPE1(encoding=3, text=[tags.artist]) if tags.artist else None,
        "TALB": TALB(encoding=3, text=[tags.album]) if tags.album else None,
        "TDRC": TDRC(encoding=3, text=[tags.date]) if tags.date else None,
        "TCON": TCON(encoding=3, text=tags.genres) if tags.genres else None,
        "USLT": USLT(encoding=3, lang="und", desc="", text=tags.lyrics)
        if tags.lyrics
        else None,
    }

    for frame_id, frame in frames.items():
        id3.delall(frame_id)

        if frame is not None:
            id3.add(frame)

    id3.pop(f"UFID:{MUSICBRAINZ_UFID_OWNER}", None)
    id3.delall("TXXX:MusicBrainz Track Id")

    if tags.musicbrainz_id:
        id3.add(
            UFID(
                owner=MUSICBRAINZ_UFID_OWNER,
                data=tags.musicbrainz_id.encode("utf-8"),
            )
        )

    audio.save()


def write_audio_tags(file_path: str, tags: AudioTags) -> None:
    """Write the full editable tag set to an audio file.

    Every field is written, so a field submitted empty clears the tag on disk.

    Raises:
        ValueError: If the file format is not supported.
        MutagenError, OSError: If the file cannot be written.
    """

    writable_path = resolve_existing_path(file_path)
    extension = get_extension(file_path)

    if extension == ".flac":
        _write_vorbis_tags(FLAC(writable_path), tags)
    elif extension == ".opus":
        _write_vorbis_tags(OggOpus(writable_path), tags)
    elif extension == ".mp3":
        _write_id3_tags(MP3(writable_path), tags)
    else:
        raise ValueError(f"Unsupported file format: {file_path}")

    logger.info(f"Wrote tags: {file_path}")


def _cover_art_mime(data: bytes, mime: str | None) -> str:
    """Return the stored cover art MIME type, else the sniffed type, else JPEG."""

    return mime or get_image_mime(data) or "image/jpeg"


def _parse_vorbis_pictures(values) -> list[Picture]:
    pictures: list[Picture] = []

    for encoded in as_list(values):
        try:
            pictures.append(Picture(base64.b64decode(encoded)))
        except MutagenError, ValueError, TypeError:
            continue

    return pictures


def _select_front_picture(pictures: list) -> Picture | APIC | None:
    """Prefer a front cover art (type 3), falling back to the first picture."""

    for picture in pictures:
        if picture.type == 3:
            return picture
    return pictures[0] if pictures else None


def read_cover_art(file_path: str) -> tuple[bytes, str] | None:
    """Read the embedded front cover art bytes and MIME type from an audio file."""

    try:
        readable_path = resolve_existing_path(file_path)
        extension = get_extension(file_path)

        if extension == ".flac":
            picture = _select_front_picture(FLAC(readable_path).pictures)

            if picture is None:
                return None

            data = bytes(picture.data)
            return data, _cover_art_mime(data, picture.mime)

        if extension == ".mp3":
            audio = MP3(readable_path)
            frames = audio.tags.getall("APIC") if audio.tags is not None else []
            frame = _select_front_picture(frames)

            if frame is None:
                return None

            data = bytes(frame.data)
            return data, _cover_art_mime(data, frame.mime)

        if extension == ".opus":
            audio = OggOpus(readable_path)
            pictures = _parse_vorbis_pictures(audio.get("metadata_block_picture"))
            picture = _select_front_picture(pictures)

            if picture is not None:
                data = bytes(picture.data)
                return data, _cover_art_mime(data, picture.mime)

            legacy = as_list(audio.get("coverart"))

            if legacy:
                data = base64.b64decode(legacy[0])
                mime = _get_first_value(audio.get("coverartmime"))

                return data, _cover_art_mime(data, mime)

            return None
        return None
    except MutagenError, OSError, KeyError, ValueError, TypeError:
        logger.warning(f"Failed to read cover art: {file_path}")
        return None


def _new_picture(data: bytes, mime: str) -> Picture:
    picture = Picture()
    picture.type = 3
    picture.mime = mime
    picture.desc = "Cover"
    picture.data = data
    return picture


def write_cover_art(file_path: str, data: bytes, mime: str) -> None:
    """Replace every embedded picture with a single front cover art image."""

    writable_path = resolve_existing_path(file_path)
    extension = get_extension(file_path)

    if extension == ".flac":
        audio = FLAC(writable_path)
        audio.clear_pictures()
        audio.add_picture(_new_picture(data, mime))
        audio.save()
    elif extension == ".mp3":
        audio = MP3(writable_path)

        if audio.tags is None:
            audio.add_tags()

        id3 = audio.tags

        if id3 is None:
            raise ValueError(f"Unable to add tags: {file_path}")

        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))

        audio.save()
    elif extension == ".opus":
        audio = OggOpus(writable_path)

        if audio.tags is None:
            audio.add_tags()

        encoded = base64.b64encode(_new_picture(data, mime).write()).decode("ascii")
        audio["metadata_block_picture"] = [encoded]

        for legacy in ("coverart", "coverartmime"):
            if legacy in audio:
                del audio[legacy]

        audio.save()
    else:
        raise ValueError(f"Unsupported file format: {file_path}")

    logger.info(f"Wrote cover art: {file_path}")


def remove_cover_art(file_path: str) -> None:
    """Remove every embedded picture from an audio file."""

    writable_path = resolve_existing_path(file_path)
    extension = get_extension(file_path)

    if extension == ".flac":
        audio = FLAC(writable_path)

        if audio.pictures:
            audio.clear_pictures()
            audio.save()

    elif extension == ".mp3":
        audio = MP3(writable_path)

        if audio.tags is not None:
            audio.tags.delall("APIC")
            audio.save()
    elif extension == ".opus":
        audio = OggOpus(writable_path)

        if audio.tags is not None:
            changed = False
            for key in ("metadata_block_picture", "coverart", "coverartmime"):
                if key in audio:
                    del audio[key]
                    changed = True
            if changed:
                audio.save()
    else:
        raise ValueError(f"Unsupported file format: {file_path}")

    logger.info(f"Removed cover art: {file_path}")


def _tag_key(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _add_values(values: dict[str, list[str]], field: str, raw: list[str]) -> None:
    cleaned = [str(item) for item in raw if str(item)]
    if cleaned:
        bucket = values.setdefault(field, [])
        bucket.extend(item for item in dict.fromkeys(cleaned) if item not in bucket)


def _read_carry_over_tags(path: str) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    if get_extension(path) == ".mp3":
        audio = MP3(path)
        for frame in audio.tags.values() if audio.tags else ():
            field = MP3_TAGS.get(frame.FrameID)
            if field:
                _add_values(values, field, frame.text)
        return values
    audio = FLAC(path) if get_extension(path) == ".flac" else OggOpus(path)
    for key, raw in audio.tags.as_dict().items() if audio.tags else ():
        field = CARRY_OVER_TAGS.get(_tag_key(key))
        if field:
            _add_values(values, field, raw)
    return values


def _split_number(values: list[str], explicit_total: list[str]):
    parts = [value.partition("/") for value in values]
    numbers = list(dict.fromkeys(part[0].strip() for part in parts if part[0].strip()))
    totals = list(dict.fromkeys(part[2].strip() for part in parts if part[2].strip()))
    return numbers, (explicit_total or totals)[:1]


async def carry_over_metadata(
    source_path: str,
    target_path: str,
    *,
    artist_name: str,
    album_name: str,
) -> None:
    """Copy curated tags and cover art from source onto target.

    Source tags win where non-empty; source cover art is copied only when the
    target has none, then cover art is fetched if still missing.

    Raises:
        ValueError: If either file's tags cannot be read.
        MutagenError, OSError: If the target cannot be written.
    """

    original = read_audio_tags(source_path)
    original_cover = read_cover_art(source_path)
    target = read_audio_tags(target_path)

    if original is None or target is None:
        raise ValueError("Unable to read tags for metadata carry-over")

    original_tags, _ = original
    target_tags, _ = target
    merged = AudioTags(
        title=original_tags.title or target_tags.title,
        artist=original_tags.artist or target_tags.artist,
        album=original_tags.album or target_tags.album,
        date=original_tags.date or target_tags.date,
        genres=original_tags.genres or target_tags.genres,
        lyrics=original_tags.lyrics or target_tags.lyrics,
        musicbrainz_id=original_tags.musicbrainz_id or target_tags.musicbrainz_id,
    )

    source_fields = _read_carry_over_tags(resolve_existing_path(source_path))
    target_fields = _read_carry_over_tags(resolve_existing_path(target_path))
    updates: dict[str, list[str]] = {}
    artist_values = source_fields.get("ARTIST") or target_fields.get("ARTIST")

    if artist_values:
        updates["ARTIST"] = artist_values

    if source_fields.get("ALBUMARTIST"):
        updates["ALBUMARTIST"] = source_fields["ALBUMARTIST"]

    for number_field, total_field in (
        ("TRACKNUMBER", "TRACKTOTAL"),
        ("DISCNUMBER", "DISCTOTAL"),
    ):
        numbers, totals = _split_number(
            source_fields.get(number_field, []), source_fields.get(total_field, [])
        )

        if numbers and not totals and not target_fields.get(total_field):
            totals = _split_number(target_fields.get(number_field, []), [])[1]

        if numbers:
            updates[number_field] = numbers

        if totals:
            updates[total_field] = totals

    write_audio_tags(target_path, merged)

    if updates:
        audio = FLAC(resolve_existing_path(target_path))
        for field, values in updates.items():
            for key in list(audio.tags.keys()):
                if CARRY_OVER_TAGS.get(_tag_key(key)) == field:
                    del audio[key]
            audio[field] = values
        audio.save()

    if read_cover_art(target_path) is None and original_cover:
        write_cover_art(target_path, *original_cover)

    await ensure_cover_art(
        target_path,
        artist_name=merged.artist or artist_name,
        album_name=merged.album or album_name,
        musicbrainz_id=merged.musicbrainz_id,
    )


async def ensure_cover_art(
    file_path: str,
    *,
    artist_name: str,
    album_name: str,
    musicbrainz_id: str,
) -> bool:
    """Embed cover art if the file has none, returning whether art is present."""

    try:
        if read_cover_art(file_path) is not None:
            return True

        if not artist_name and not musicbrainz_id:
            logger.warning(
                f"Cannot search cover art without artist or MBID: {file_path}"
            )
            return False

        candidates = await search_cover_art_candidates(
            artist_name=artist_name,
            album_name=album_name,
            musicbrainz_id=musicbrainz_id,
        )

        for candidate in candidates[:MAX_COVER_ART_ATTEMPTS]:
            try:
                data, mime = await download_cover_art(candidate.url)
                write_cover_art(file_path, data, mime)
            except (HTTPException, MutagenError, OSError, ValueError) as e:
                logger.debug(f"Failed to embed cover art from {candidate.url}: {e}")
                continue

            logger.info(f"Embedded cover art: {file_path}")
            return True

        return False
    except Exception:
        logger.exception(f"Unexpected error ensuring cover art: {file_path}")
        return False


async def tag_audio_file(
    file_path: str,
    artist_name: str,
    track_name: str,
    album_name: str,
    year: str,
    genres: list[str],
    musicbrainz_id: str,
    duration: int = 0,
) -> bool:
    """Write metadata to a freshly downloaded file, fetching missing lyrics and art."""

    existing = read_audio_tags(file_path)

    if existing is None:
        logger.warning(f"Unable to tag unsupported or unreadable file: {file_path}")
        return False

    current, _ = existing
    lyrics = current.lyrics

    if not is_valid_lyrics(lyrics):
        provider = LRCLIBLyricsProvider()
        candidates = await provider.search_lyrics(
            artist_name=artist_name,
            track_name=track_name,
            album_name=album_name,
        )
        lyrics = provider.select_lyrics(candidates=candidates, duration=duration)

    tags = AudioTags(
        title=track_name or current.title,
        artist=artist_name or current.artist,
        album=album_name or current.album or track_name,
        date=year or current.date,
        genres=genres or current.genres,
        lyrics=lyrics,
        musicbrainz_id=current.musicbrainz_id or musicbrainz_id,
    )

    try:
        write_audio_tags(file_path=file_path, tags=tags)
    except MutagenError, OSError, ValueError:
        logger.error(f"Failed to tag: {file_path}")
        return False

    await ensure_cover_art(
        file_path,
        artist_name=tags.artist,
        album_name=tags.album,
        musicbrainz_id=tags.musicbrainz_id,
    )

    return True
