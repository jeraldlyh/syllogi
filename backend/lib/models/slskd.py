from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from lib.track import FEAT_CREDIT_SEPARATORS, artist_matches_credit, normalize


def _starts_with_feat_word(text: str) -> bool:
    lower = text.lower()

    for word in ("featuring", "feat", "ft"):
        if not lower.startswith(word):
            continue

        remainder = lower[len(word) :]
        if not remainder or not remainder[0].isalnum():
            return True

    return False


def _strip_bracketed_feat(text: str) -> str:
    value = text.strip()

    while value:
        updated: str | None = None

        for opener, closer in (("(", ")"), ("[", "]")):
            if not value.endswith(closer):
                continue

            start = value.rfind(opener)
            if start == -1:
                continue

            inner = value[start + 1 : -1].strip()
            if _starts_with_feat_word(inner):
                candidate = value[:start].rstrip()
                if candidate:
                    updated = candidate
                break

        if updated is None or updated == value:
            break

        value = updated

    return value


def _is_file_feat_token(lower: str, index: int) -> bool:
    for word in ("featuring", "feat.", "ft."):
        if not lower.startswith(word, index):
            continue

        end = index + len(word)
        if end == len(lower) or not lower[end].isalnum():
            return True

    return False


def _strip_trailing_feat_file(text: str) -> str:
    value = text.strip()

    while value:
        lower = value.lower()
        updated: str | None = None

        for index in range(len(lower) - 1, -1, -1):
            if index > 0 and not lower[index - 1].isspace():
                continue

            if not _is_file_feat_token(lower, index):
                continue

            candidate = value[:index].rstrip()
            if candidate:
                updated = candidate
            break

        if updated is None or updated == value:
            break

        value = updated

    return value


def _is_track_number_digits(digits: str, durations_known: bool) -> bool:
    if not digits.isdigit():
        return False

    if len(digits) > 1 and digits.startswith("0"):
        return True

    return len(digits) == 2 and durations_known


def _is_track_number_segment(segment: str, durations_known: bool) -> bool:
    value = _strip_bracketed_feat(segment).strip()
    if not value:
        return False

    if value.isdigit():
        return _is_track_number_digits(value, durations_known)

    left, separator, right = value.partition("-")
    return bool(separator and left.isdigit() and right.isdigit())


def _strip_track_prefix(text: str, durations_known: bool) -> str:
    value = text.strip()
    digits_end = 0

    while digits_end < len(value) and value[digits_end].isdigit():
        digits_end += 1

    if digits_end == 0 or digits_end >= len(value):
        return value

    digits = value[:digits_end]
    rest = value[digits_end:]

    if rest.startswith("-") and len(rest) > 1 and rest[1].isdigit():
        track_end = 1
        while track_end < len(rest) and rest[track_end].isdigit():
            track_end += 1

        after = rest[track_end:]
        stripped_after = after.lstrip()
        if stripped_after.startswith((".", "-")):
            candidate = stripped_after[1:].lstrip()
            if candidate:
                return candidate

        if after[:1].isspace():
            candidate = after.lstrip()
            if candidate:
                return candidate

        return value

    stripped_rest = rest.lstrip()
    if stripped_rest.startswith((".", "-")):
        candidate = stripped_rest[1:].lstrip()
        if candidate:
            return candidate

    if rest[:1] in (" ", "_") and _is_track_number_digits(digits, durations_known):
        candidate = rest[1:].lstrip(" _")
        if candidate:
            return candidate

    return value


def _strip_trailing_brackets(text: str) -> str:
    value = text.strip()

    while value:
        if value.endswith(")"):
            start = value.rfind("(")
        elif value.endswith("]"):
            start = value.rfind("[")
        else:
            break

        if start <= 0:
            break

        value = value[:start].rstrip()

    return value


def _component_matches_artist(
    component: str, artist_names: list[str], durations_known: bool
) -> bool:
    pending = [component.strip()]
    seen: set[str] = set()

    while pending:
        value = pending.pop()
        if not value or value in seen:
            continue

        seen.add(value)
        if any(
            artist_matches_credit(
                artist,
                value,
                first_part_separators=FEAT_CREDIT_SEPARATORS,
            )
            for artist in artist_names
        ):
            return True

        without_brackets = _strip_trailing_brackets(value)
        if without_brackets != value:
            pending.append(without_brackets)

        without_prefix = _strip_track_prefix(value, durations_known)
        if without_prefix != value:
            pending.append(without_prefix)

    return False


def _artist_components(
    filename: str, basename: str, excluded_stem_indexes: set[int]
) -> list[str]:
    directories = [part for part in filename.replace("\\", "/").split("/")[:-1] if part]
    components = [
        candidate.strip()
        for directory in directories
        for candidate in [directory, *directory.split(" - ")]
        if candidate.strip()
    ]
    components.extend(
        part.strip()
        for index, part in enumerate(Path(basename).stem.split(" - "))
        if index not in excluded_stem_indexes and part.strip()
    )
    return components


def _normalize_segment(text: str) -> str:
    return normalize(_strip_bracketed_feat(text))


def _segment_is_artist(segment: str, artist_names: list[str]) -> bool:
    normalized_segment = _normalize_segment(segment)
    if not normalized_segment:
        return False

    return any(
        normalized_segment == _normalize_segment(artist)
        for artist in artist_names
        if _normalize_segment(artist)
    )


EDITION_WORDS = {
    "anniversary",
    "bonus",
    "deluxe",
    "edition",
    "expanded",
    "remaster",
    "remastered",
}


def _contains_edition_word(text: str) -> bool:
    words = "".join(char if char.isalnum() else " " for char in text.lower()).split()
    return any(word in EDITION_WORDS for word in words)


def _strip_edition_suffix(segment: str) -> str:
    value = segment.strip()

    if value.endswith(")"):
        start = value.rfind("(")
    elif value.endswith("]"):
        start = value.rfind("[")
    else:
        return segment

    if start == -1:
        return segment

    if not _contains_edition_word(value[start + 1 : -1]):
        return segment

    base = value[:start].rstrip()
    return base if base else segment


def _album_segment_matches(segment: str, normalized_album: str) -> bool:
    if not normalized_album:
        return True

    if normalize(segment) == normalized_album:
        return True

    base = _strip_edition_suffix(segment)
    return base != segment and normalize(base) == normalized_album


def _is_recognized_prefix(
    parts: list[str],
    artist_names: list[str],
    normalized_album: str,
    durations_known: bool,
) -> bool:
    if not parts:
        return False

    if len(parts) > 1 and _is_track_number_segment(parts[0], durations_known):
        return _is_recognized_prefix(
            parts[1:], artist_names, normalized_album, durations_known
        )

    stripped_first = _strip_track_prefix(parts[0], durations_known)
    if stripped_first != parts[0] and stripped_first:
        return _is_recognized_prefix(
            [stripped_first, *parts[1:]],
            artist_names,
            normalized_album,
            durations_known,
        )

    if len(parts) == 1:
        segment = parts[0]
        return _segment_is_artist(segment, artist_names) or _is_track_number_segment(
            segment, durations_known
        )

    if not _segment_is_artist(parts[0], artist_names):
        return False

    rest = parts[1:]

    if len(rest) == 1:
        segment = rest[0]
        if _is_track_number_segment(segment, durations_known):
            return True

        return bool(normalized_album) and _album_segment_matches(
            segment, normalized_album
        )

    if len(rest) == 2:
        first, second = rest
        if _is_track_number_segment(second, durations_known) and _album_segment_matches(
            first, normalized_album
        ):
            return True

        return _is_track_number_segment(
            first, durations_known
        ) and _album_segment_matches(second, normalized_album)

    return False


def _matching_title_stem_indexes(
    track_name: str,
    basename: str,
    *,
    artist_names: list[str],
    album_name: str,
    durations_known: bool,
) -> set[int] | None:
    normalized_title = normalize(_strip_bracketed_feat(track_name))
    if not normalized_title:
        return None

    normalized_album = normalize(album_name) if album_name else ""
    stem = Path(basename).stem
    parts = stem.split(" - ")
    matched_indexes: set[int] = set()

    def add_variant(value: str, indexes: range) -> None:
        value = value.strip()
        if not value:
            return

        candidates = {normalize(value)}
        bracketed = _strip_bracketed_feat(value)
        if bracketed != value:
            candidates.add(normalize(bracketed))

        for base in {value, bracketed}:
            stripped = _strip_trailing_feat_file(base)
            if stripped != base:
                candidates.add(normalize(stripped))

        if normalized_title in candidates:
            matched_indexes.update(indexes)

    all_indexes = range(len(parts))
    add_variant(stem, all_indexes)
    add_variant(_strip_track_prefix(stem, durations_known), all_indexes)

    for index in range(1, len(parts)):
        if not _is_recognized_prefix(
            parts[:index], artist_names, normalized_album, durations_known
        ):
            continue

        suffix = " - ".join(parts[index:]).strip()
        indexes = range(index, len(parts))
        add_variant(suffix, indexes)
        add_variant(_strip_track_prefix(suffix, durations_known), indexes)

    return matched_indexes if matched_indexes else None


@dataclass
class SlskdSearchStatus:
    """A search result status from Soulseek endpoint.

    {{url}}/api/v0/searches/{search_id}
    """

    def __init__(
        self,
        id: str,
        search_text: str,
        state: str,
        token: int,
        file_count: int,
        locked_file_count: int,
        response_count: int,
        is_complete: bool,
        started_at: str,
        ended_at: str | None = None,
    ):
        self.id = id
        self.search_text = search_text
        self.state = state
        self.token = token
        self.file_count = file_count
        self.locked_file_count = locked_file_count
        self.response_count = response_count
        self.is_complete = is_complete
        self.started_at = started_at
        self.ended_at = ended_at

    def has_available_files(self) -> bool:
        return self.file_count > 0 and self.file_count > self.locked_file_count

    def to_dict(self) -> dict[str, str | int | bool | None]:
        return {
            "id": self.id,
            "search_text": self.search_text,
            "state": self.state,
            "token": self.token,
            "file_count": self.file_count,
            "locked_file_count": self.locked_file_count,
            "response_count": self.response_count,
            "is_complete": self.is_complete,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
        }


@dataclass
class SlskdSearchFile:
    """A file from Soulseek search results."""

    PREFERRED_EXTENSIONS: ClassVar[list[str]] = ["flac", "mp3", "opus"]

    def __init__(
        self,
        filename: str,
        size: int,
        is_locked: bool,
        length: int | None = None,
        sample_rate: int | None = None,
        bit_depth: int | None = None,
    ):
        self.filename = filename
        self.size = size
        self.is_locked = is_locked
        self.length = length
        self.sample_rate = sample_rate
        self.bit_depth = bit_depth

    def is_music_file(self) -> bool:
        return any(
            self.filename.lower().endswith(ext) for ext in self.PREFERRED_EXTENSIONS
        )

    def is_lossless(self) -> bool:
        return self.filename.lower().endswith(".flac")

    def is_available(self) -> bool:
        return not self.is_locked and self.is_music_file()

    def is_matching(
        self,
        artist_name: str,
        track_name: str,
        duration: int,
        lossless_only: bool = False,
        artist_alias: str | None = None,
        album_name: str = "",
    ) -> bool:
        if duration and self.length and abs(self.length - duration) > 10:
            return False

        if lossless_only:
            artists = [artist_name]
            if artist_alias:
                artists.append(artist_alias)

            basename = self.filename.replace("\\", "/").rsplit("/", 1)[-1]
            durations_known = bool(duration and self.length)
            matched_title_indexes = _matching_title_stem_indexes(
                track_name,
                basename,
                artist_names=artists,
                album_name=album_name,
                durations_known=durations_known,
            )
            if matched_title_indexes is None:
                return False

            return any(
                _component_matches_artist(component, artists, durations_known)
                for component in _artist_components(
                    self.filename, basename, matched_title_indexes
                )
            )

        normalized_filename = normalize(self.filename)

        return (
            normalize(track_name) in normalized_filename
            or normalize(artist_name) in normalized_filename
        )

    def to_dict(self) -> dict[str, str | int | bool | None]:
        return {
            "filename": self.filename,
            "size": self.size,
            "length": self.length,
            "sample_rate": self.sample_rate,
            "bit_depth": self.bit_depth,
            "is_locked": self.is_locked,
        }

    def __lt__(self, other) -> bool:
        return self.bit_depth < other.bit_depth


@dataclass
class SlskdSearchResult:
    """A search result from Soulseek endpoint.

    {{url}}/api/v0/searches/{search_id}/responses
    """

    def __init__(
        self,
        username: str,
        files: list[SlskdSearchFile],
        has_free_upload_slot: bool,
        locked_file_count: int,
        queue_length: int,
        token: int,
        upload_speed: int,
    ):
        self.username = username
        self.files = files
        self.has_free_upload_slot = has_free_upload_slot
        self.locked_file_count = locked_file_count
        self.queue_length = queue_length
        self.token = token
        self.upload_speed = upload_speed

    def to_dict(self) -> dict[str, str | int | bool | list[dict]]:
        return {
            "username": self.username,
            "files": [file.to_dict() for file in self.files],
            "has_free_upload_slot": self.has_free_upload_slot,
            "locked_file_count": self.locked_file_count,
            "queue_length": self.queue_length,
            "token": self.token,
            "upload_speed": self.upload_speed,
        }


@dataclass
class SlskdTrackCandidate:
    """A track candidate from Soulseek search results that matches the target track metadata."""

    def __init__(
        self,
        username: str,
        file: SlskdSearchFile,
    ):
        self.username = username
        self.file = file

    def to_dict(self) -> dict[str, str | int | bool | dict]:
        return {
            "username": self.username,
            "file": self.file.to_dict(),
        }


@dataclass
class SlskdDownloadFile:
    """A file from Soulseek downloads."""

    def __init__(
        self,
        id: str,
        username: str,
        direction: str,
        filename: str,
        size: int,
        start_offset: int,
        state: str,
        state_description: str,
        requested_at: str,
        enqueued_at: str,
        started_at: str,
        ended_at: str,
        bytes_transferred: int,
        average_speed: float,
        bytes_remaining: int,
        elapsed_time: str,
        percent_complete: int,
        remaining_time: str,
        local_path: str,
    ):
        self.id = id
        self.username = username
        self.direction = direction
        self.filename = filename
        self.size = size
        self.start_offset = start_offset
        self.state = state
        self.state_description = state_description
        self.requested_at = requested_at
        self.enqueued_at = enqueued_at
        self.started_at = started_at
        self.ended_at = ended_at
        self.bytes_transferred = bytes_transferred
        self.average_speed = average_speed
        self.bytes_remaining = bytes_remaining
        self.elapsed_time = elapsed_time
        self.percent_complete = percent_complete
        self.remaining_time = remaining_time
        self.local_path = local_path

    def is_downloaded(self) -> bool:
        return self.state == "Completed, Succeeded" or self.percent_complete == 100

    def to_dict(self) -> dict[str, str | int | float]:
        return {
            "id": self.id,
            "username": self.username,
            "direction": self.direction,
            "filename": self.filename,
            "size": self.size,
            "start_offset": self.start_offset,
            "state": self.state,
            "state_description": self.state_description,
            "requested_at": self.requested_at,
            "enqueued_at": self.enqueued_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "bytes_transferred": self.bytes_transferred,
            "average_speed": self.average_speed,
            "bytes_remaining": self.bytes_remaining,
            "elapsed_time": self.elapsed_time,
            "percent_complete": self.percent_complete,
            "remaining_time": self.remaining_time,
            "local_path": self.local_path,
        }


@dataclass
class SlskdDownloadDirectory:
    """A directory from Soulseek downloads."""

    def __init__(
        self,
        directory: str,
        file_count: int,
        files: list[SlskdDownloadFile],
    ):
        self.directory = directory
        self.file_count = file_count
        self.files = files

    def to_dict(self) -> dict[str, str | int | list[dict]]:
        return {
            "directory": self.directory,
            "file_count": self.file_count,
            "files": [file.to_dict() for file in self.files],
        }


@dataclass
class SlskdDownloadResult:
    """A download result from Soulseek endpoint after queuing a download.

    {{url}}/api/v0/transfers/downloads
    """

    def __init__(
        self,
        username: str,
        directories: list[SlskdDownloadDirectory],
    ):
        self.username = username
        self.directories = directories

    def to_dict(self) -> dict[str, str | list[dict]]:
        return {
            "username": self.username,
            "directories": [directory.to_dict() for directory in self.directories],
        }
