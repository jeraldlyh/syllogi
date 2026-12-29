import { fetcher } from "@/lib/api";
import { ApiResponse } from "@/lib/types";
import { useEffect, useRef, useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";

export const TAG_FIELDS = [
  "title",
  "artist",
  "album",
  "date",
  "genres",
  "lyrics",
  "musicbrainz_id",
] as const;

export type TagField = (typeof TAG_FIELDS)[number];

export const TAG_FIELD_LABELS: Record<TagField, string> = {
  title: "Title",
  artist: "Artist",
  album: "Album",
  date: "Date",
  genres: "Genre",
  lyrics: "Lyrics",
  musicbrainz_id: "Recording",
};

export type LibraryFormat = "flac" | "mp3" | "opus";

export type TagSource = "file" | "musicbrainz" | "lrclib" | "you";

export interface AudioTags {
  title: string;
  artist: string;
  album: string;
  date: string;
  genres: string[];
  lyrics: string;
  musicbrainz_id: string;
}

export interface LibraryTrack {
  path: string;
  filename: string;
  directory: string;
  format: LibraryFormat;
  size: number;
  duration: number;
  mtime: number;
  has_lyrics: boolean;
  is_synced_lyrics: boolean;
  filled_fields: TagField[];
  tags: Omit<AudioTags, "lyrics">;
}

export interface LibraryTrackDetail extends Omit<LibraryTrack, "tags"> {
  tags: AudioTags;
  frames: Record<TagField, string>;
  has_cover_art: boolean;
}

export interface LibrarySummary {
  total: number;
  missing_lyrics: number;
  missing_musicbrainz_id: number;
  lossless: number;
  duplicates: number;
  empty_directories: number;
}

export interface LibraryFolder {
  path: string;
}

export interface DeletedFolders {
  deleted: string[];
  kept: string[];
}

export interface DuplicateGroup {
  title: string;
  artist: string;
  tracks: LibraryTrack[];
}

export interface DeletedTracks {
  deleted: string[];
  kept: string[];
}

export interface LibraryResponse {
  directory: string;
  scanning: boolean;
  last_scanned_at: string | null;
  error: string | null;
  summary: LibrarySummary;
  matched: number;
  tracks: LibraryTrack[];
}

export interface LyricsCandidate {
  id: number;
  track_name: string;
  artist_name: string;
  album_name: string;
  duration: number;
  instrumental: boolean;
  plain_lyrics: string;
  synced_lyrics: string;
}

export interface RecordingMatch {
  id: string;
  title: string;
  artist_name: string;
  album_name: string;
  release_date: string;
  year: string;
  duration: number;
  disambiguation: string;
  genres: string[];
  score: number;
  url: string;
}

export interface CoverArtCandidate {
  source: "coverartarchive" | "deezer";
  url: string;
  thumbnail_url: string;
  title: string;
  artist_name: string;
}

export interface CoverArtQuery {
  artist_name?: string;
  album_name?: string;
  musicbrainz_id?: string;
}

export interface LibraryFilters {
  query: string;
  format: LibraryFormat | "";
  missing: "" | "lyrics" | "musicbrainz_id" | "any";
}

export type LibrarySort = "path" | "mtime";
export type LibraryOrder = "asc" | "desc";

export const LIBRARY_PAGE_SIZE = 50;
export const SEARCH_DEBOUNCE_MS = 300;
export const SCAN_POLL_MS = 3000;

const useDebounced = <T>(value: T, delay: number): T => {
  const [settled, setSettled] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);

    return () => clearTimeout(timer);
  }, [value, delay]);

  return settled;
};

export const useLibraryTracks = (
  filters: LibraryFilters,
  page: number,
  sort: LibrarySort = "mtime",
  order: LibraryOrder = "desc",
) => {
  const query = useDebounced(filters.query, SEARCH_DEBOUNCE_MS);
  const params = new URLSearchParams({
    limit: String(LIBRARY_PAGE_SIZE),
    offset: String(page * LIBRARY_PAGE_SIZE),
    sort,
    order,
  });

  if (query.trim()) params.set("q", query.trim());
  if (filters.format) params.set("file_format", filters.format);
  if (filters.missing) params.set("missing", filters.missing);

  const { data, error, isLoading, mutate } = useSWR<
    ApiResponse<LibraryResponse>
  >(`/library/tracks?${params.toString()}`, fetcher, {
    keepPreviousData: true,
    revalidateOnFocus: false,
    refreshInterval: (latest?: ApiResponse<LibraryResponse>) =>
      latest?.data?.scanning ? SCAN_POLL_MS : 0,
  });

  return {
    data: data?.data,
    isLoading,
    isError: error,
    refresh: mutate,
  };
};

export const rescanLibrary = async (): Promise<void> => {
  await fetcher("/library/scan", { method: "POST" });
};

export const useEmptyFolders = (enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<
    ApiResponse<LibraryFolder[]>
  >(enabled ? "/library/folders" : null, fetcher, { revalidateOnFocus: false });

  return {
    data: data?.data,
    isLoading,
    isError: error,
    refresh: mutate,
  };
};

export const deleteEmptyFolders = async (): Promise<DeletedFolders> => {
  const response = await fetcher<ApiResponse<DeletedFolders>>(
    "/library/folders",
    { method: "DELETE" },
  );

  return response.data as DeletedFolders;
};

export const useDuplicateTracks = (enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<
    ApiResponse<DuplicateGroup[]>
  >(enabled ? "/library/duplicates" : null, fetcher, {
    revalidateOnFocus: false,
  });

  return {
    data: data?.data,
    isLoading,
    isError: error,
    refresh: mutate,
  };
};

export const deleteLibraryTracks = async (
  paths: string[],
): Promise<DeletedTracks> => {
  const response = await fetcher<ApiResponse<DeletedTracks>>(
    "/library/tracks",
    { method: "DELETE", body: JSON.stringify({ paths }) },
  );

  return response.data as DeletedTracks;
};

export const libraryTrackKey = (path: string): string =>
  `/library/track?path=${encodeURIComponent(path)}`;

export const useLibraryTrack = (path: string | null) => {
  const key = path ? libraryTrackKey(path) : null;
  const { data, error, isLoading, mutate } = useSWR<
    ApiResponse<LibraryTrackDetail>
  >(key, fetcher, {
    revalidateOnFocus: false,
  });
  const previousKey = useRef<string | null>(null);
  const pendingClear = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (pendingClear.current) {
      clearTimeout(pendingClear.current);
      pendingClear.current = null;
    }

    if (previousKey.current && previousKey.current !== key) {
      // revalidate: true drops SWR's deduped FETCH marker; no subscriber remains.
      globalMutate(previousKey.current, undefined, { revalidate: true });
    }

    previousKey.current = key;

    if (!key) return;

    return () => {
      pendingClear.current = setTimeout(() => {
        pendingClear.current = null;
        globalMutate(key, undefined, { revalidate: true });
      }, 0);
    };
  }, [key]);

  return {
    data: data?.data,
    isLoading,
    isError: error,
    refresh: mutate,
  };
};

export const useRecordingMatches = (query: string | null) => {
  const { data, error, isLoading } = useSWR<ApiResponse<RecordingMatch[]>>(
    query ? `/library/recordings?q=${encodeURIComponent(query)}` : null,
    fetcher,
    { revalidateOnFocus: false, keepPreviousData: true },
  );

  return {
    data: data?.data,
    isLoading: Boolean(query) && isLoading,
    isError: error,
  };
};

export const useLyricsCandidates = (query: string | null) => {
  const { data, error, isLoading } = useSWR<ApiResponse<LyricsCandidate[]>>(
    query ? `/library/lyrics?q=${encodeURIComponent(query)}` : null,
    fetcher,
    { revalidateOnFocus: false, keepPreviousData: true },
  );

  return {
    data: data?.data,
    isLoading: Boolean(query) && isLoading,
    isError: error,
  };
};

export const useCoverArtCandidates = (params: CoverArtQuery | null) => {
  const search = new URLSearchParams();

  if (params?.artist_name) search.set("artist_name", params.artist_name);
  if (params?.album_name) search.set("album_name", params.album_name);
  if (params?.musicbrainz_id) {
    search.set("musicbrainz_id", params.musicbrainz_id);
  }

  const query =
    params && (params.musicbrainz_id || params.artist_name)
      ? `/library/cover-art/candidates?${search.toString()}`
      : null;
  const { data, error, isLoading } = useSWR<ApiResponse<CoverArtCandidate[]>>(
    query,
    fetcher,
    { revalidateOnFocus: false, keepPreviousData: true },
  );

  return {
    data: data?.data,
    isLoading: Boolean(query) && isLoading,
    isError: error,
  };
};
