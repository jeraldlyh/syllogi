import { TrackFormatBadge } from "@/components/common/track-format-badge";
import { Text } from "@/components/common/text";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  AudioTags,
  LibraryTrackDetail,
  RecordingMatch,
  TagField,
  TagSource,
} from "@/hooks/useLibrary";
import { useSlskdHealth } from "@/hooks/useSlskdHealth";
import {
  UPGRADE_SESSIONS_KEY,
  useUpgradeSessions,
} from "@/hooks/useUpgradeSessions";
import { api } from "@/lib/api";
import { cn, formatClock, formatSize, removeFileExtension } from "@/lib/utils";
import {
  ArrowUpCircle,
  Check,
  ExternalLink,
  ImageOff,
  Loader2,
  Save,
  Undo2,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { mutate } from "swr";
import { CoverArtPanel } from "./cover-art-panel";
import { LyricsPanel } from "./lyrics-panel";
import { RecordingPanel } from "./recording-panel";
import { TagRow } from "./tag-row";

type LookupTab = "recording" | "lyrics" | "cover-art";

const getLookupTabClass = (isPresent: boolean): string =>
  cn(
    "inline-flex items-center gap-1.5 rounded-md border border-transparent px-3 py-1.5 after:hidden",
    isPresent
      ? "bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/15 hover:text-emerald-300 data-[state=active]:border-emerald-500/50 data-[state=active]:bg-emerald-500/20 data-[state=active]:text-emerald-300"
      : "bg-red-500/10 text-red-400 hover:bg-red-500/15 hover:text-red-300 data-[state=active]:border-red-500/50 data-[state=active]:bg-red-500/20 data-[state=active]:text-red-300",
  );

interface Draft {
  title: string;
  artist: string;
  album: string;
  date: string;
  genresText: string;
  lyrics: string;
  musicbrainz_id: string;
}

const EDITABLE_FIELDS: TagField[] = [
  "title",
  "artist",
  "album",
  "date",
  "genres",
  "musicbrainz_id",
  "lyrics",
];

const TEXT_FIELDS: {
  field: TagField;
  key: keyof Draft;
  placeholder: string;
  className?: string;
}[] = [
  { field: "title", key: "title", placeholder: "Untitled" },
  { field: "artist", key: "artist", placeholder: "Unknown artist" },
  { field: "album", key: "album", placeholder: "No album" },
  {
    field: "date",
    key: "date",
    placeholder: "2020 or 2020-03-20",
    className: "font-mono",
  },
  {
    field: "genres",
    key: "genresText",
    placeholder: "Separate genres with commas",
  },
  {
    field: "musicbrainz_id",
    key: "musicbrainz_id",
    placeholder: "Pick a recording, or paste an MBID",
    className: "font-mono text-xs",
  },
];

const LRC_TIMESTAMP = /^\[\d{1,3}:\d{2}([.:]\d{1,3})?\]/;
const FLASH_MS = 1000;

const defaultSources = (): Record<TagField, TagSource> =>
  EDITABLE_FIELDS.reduce(
    (accumulator, field) => ({ ...accumulator, [field]: "file" }),
    {} as Record<TagField, TagSource>,
  );

const toDraft = (tags: AudioTags): Draft => ({
  title: tags.title,
  artist: tags.artist,
  album: tags.album,
  date: tags.date,
  genresText: tags.genres.join(", "),
  lyrics: tags.lyrics,
  musicbrainz_id: tags.musicbrainz_id,
});

interface IProps {
  detail: LibraryTrackDetail;
  onSaved: () => void;
  onDirtyChange: (isDirty: boolean) => void;
}

export const EditorBody = ({ detail, onSaved, onDirtyChange }: IProps) => {
  const [draft, setDraft] = useState<Draft>(() => toDraft(detail.tags));
  const [baseline, setBaseline] = useState<Draft>(() => toDraft(detail.tags));
  const [sources, setSources] = useState(defaultSources);
  const [flashing, setFlashing] = useState<TagField[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [isUpgrading, setIsUpgrading] = useState(false);
  const [upgradeSessionId, setUpgradeSessionId] = useState<string | null>(null);
  const [activeLookup, setActiveLookup] = useState<LookupTab>("recording");
  const [hasCoverArt, setHasCoverArt] = useState(detail.has_cover_art);
  const [coverArtVersion, setCoverArtVersion] = useState(0);
  const flashTimer = useRef<NodeJS.Timeout | undefined>(undefined);
  const rootRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const { data: slskd, isLoading: isSlskdLoading } = useSlskdHealth();
  const { data: upgradeSessions } = useUpgradeSessions();
  const upgradeSession = upgradeSessionId
    ? upgradeSessions?.find((session) => session.id === upgradeSessionId)
    : undefined;
  const isUpgradeRequested =
    upgradeSessionId !== null && upgradeSession?.status !== "failed";

  const isChanged = (key: keyof Draft): boolean => draft[key] !== baseline[key];
  const isDirty = EDITABLE_FIELDS.some((field) =>
    field === "genres"
      ? isChanged("genresText")
      : isChanged(field as keyof Draft),
  );
  const searchQuery = [draft.artist, draft.title].filter(Boolean).join(" ");
  const coverArtQuery =
    baseline.musicbrainz_id || baseline.artist
      ? {
          musicbrainz_id: baseline.musicbrainz_id || undefined,
          artist_name: baseline.artist || undefined,
          album_name: baseline.album || undefined,
        }
      : null;
  const hasUpgradeTags = Boolean(
    baseline.artist.trim() && baseline.title.trim(),
  );
  const getUpgradeDisabledReason = (): string | undefined => {
    if (isUpgradeRequested) return "Upgrade already started";
    if (isUpgrading) return "Starting upgrade...";
    if (isSlskdLoading && !slskd) return "Checking slskd...";
    if (!slskd?.configured) return "slskd is not configured";
    if (!slskd.connected) return "slskd is not reachable";
    if (!hasUpgradeTags) return "Add artist and title tags first";
    if (isDirty) return "Save your changes first";

    return undefined;
  };

  const isUpgradeImpossible =
    !isUpgradeRequested &&
    !isUpgrading &&
    !(isSlskdLoading && !slskd) &&
    (!slskd?.configured || !slskd?.connected || !hasUpgradeTags);
  const upgradeDisabledReason = getUpgradeDisabledReason();
  const isUpgradeDisabled = Boolean(upgradeDisabledReason);

  useEffect(() => {
    return () => {
      if (flashTimer.current) clearTimeout(flashTimer.current);
    };
  }, []);

  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    if (!isDirty) return;

    const root = rootRef.current;
    const bar = barRef.current;
    const active = document.activeElement;

    if (
      !root ||
      !bar ||
      !bar.offsetHeight ||
      !(active instanceof HTMLElement) ||
      !root.contains(active)
    ) {
      return;
    }

    const barRect = bar.getBoundingClientRect();
    const activeRect = active.getBoundingClientRect();
    if (activeRect.bottom <= barRect.top || activeRect.top >= barRect.bottom) {
      return;
    }

    const scrollerTop = root.parentElement?.getBoundingClientRect().top ?? 0;
    if (activeRect.height > barRect.top - scrollerTop) return;

    active.scrollIntoView({ block: "nearest" });
  }, [isDirty]);

  const flash = (fields: TagField[]): void => {
    if (flashTimer.current) clearTimeout(flashTimer.current);

    setFlashing(fields);
    flashTimer.current = setTimeout(() => setFlashing([]), FLASH_MS);
  };

  const setField = (key: keyof Draft, value: string, field: TagField): void => {
    setDraft((previous) => ({ ...previous, [key]: value }));
    setSources((previous) => ({
      ...previous,
      [field]: value === baseline[key] ? "file" : "you",
    }));
  };

  const applyRecording = (match: RecordingMatch): void => {
    const applied: TagField[] = [
      "title",
      "artist",
      "album",
      "date",
      "musicbrainz_id",
    ];

    setDraft((previous) => ({
      ...previous,
      title: match.title || previous.title,
      artist: match.artist_name || previous.artist,
      album: match.album_name || previous.album,
      date: match.release_date || match.year || previous.date,
      genresText: match.genres.length
        ? match.genres.join(", ")
        : previous.genresText,
      musicbrainz_id: match.id,
    }));

    if (match.genres.length) applied.push("genres");

    setSources((previous) => ({
      ...previous,
      ...applied.reduce(
        (accumulator, field) => ({ ...accumulator, [field]: "musicbrainz" }),
        {},
      ),
    }));
    flash(applied);
    toast.success("Recording applied", {
      description:
        "Review the fields, then save changes to write them to disk.",
    });
  };

  const applyLyrics = (lyrics: string): void => {
    setDraft((previous) => ({ ...previous, lyrics }));
    setSources((previous) => ({ ...previous, lyrics: "lrclib" }));
    flash(["lyrics"]);
    toast.success("Lyrics applied", {
      description: "Save changes to write them to the file.",
    });
  };

  const discard = (): void => {
    setDraft(baseline);
    setSources(defaultSources);
    flash([]);
  };

  const handleCoverArtApplied = (): void => {
    setHasCoverArt(true);
    setCoverArtVersion((previous) => previous + 1);
    onSaved();
  };

  const handleCoverArtRemoved = (): void => {
    setHasCoverArt(false);
    setCoverArtVersion((previous) => previous + 1);
    onSaved();
  };

  const save = async (): Promise<void> => {
    setIsSaving(true);

    try {
      const response = await api<LibraryTrackDetail>({
        method: "PUT",
        service: "library",
        path: "track",
        body: {
          path: detail.path,
          title: draft.title,
          artist: draft.artist,
          album: draft.album,
          date: draft.date,
          genres: draft.genresText
            .split(",")
            .map((genre) => genre.trim())
            .filter(Boolean),
          lyrics: draft.lyrics,
          musicbrainz_id: draft.musicbrainz_id,
        },
      });

      if (response.statusCode !== 200 || !response.data) {
        toast.error("Could not save tags", {
          description: response.error?.message || detail.filename,
        });
        return;
      }

      const saved = toDraft(response.data.tags);

      setDraft(saved);
      setBaseline(saved);
      setSources(defaultSources);
      onSaved();
      toast.success("Tags saved", {
        description: `${detail.filename} rewritten on disk.`,
      });
    } catch {
      toast.error("Could not save tags", {
        description: "Unable to reach the server right now.",
      });
    } finally {
      setIsSaving(false);
    }
  };

  const upgrade = async (): Promise<void> => {
    setIsUpgrading(true);

    try {
      const response = await api<{ id: string; path: string; status: string }>({
        method: "POST",
        service: "library",
        path: "upgrade",
        body: { path: detail.path },
      });

      if (response.statusCode !== 200 || !response.data) {
        toast.error("Could not start upgrade", {
          description: response.error?.message || detail.filename,
        });
        return;
      }

      setUpgradeSessionId(response.data.id);
      mutate(UPGRADE_SESSIONS_KEY);
      toast.success("Upgrade started", {
        description: `Searching Soulseek for a FLAC of ${detail.filename}. The original is replaced only once the download finishes.`,
      });
    } catch {
      toast.error("Could not start upgrade", {
        description: "Unable to reach the server right now.",
      });
    } finally {
      setIsUpgrading(false);
    }
  };

  const upgradeButton = (
    <Button
      type="button"
      variant="outline"
      size="sm"
      className="gap-1.5"
      disabled={isUpgradeDisabled}
      onClick={upgrade}
    >
      {isUpgrading ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <ArrowUpCircle className="h-3.5 w-3.5" />
      )}
      Upgrade to FLAC
    </Button>
  );

  const discardButton = (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="gap-1.5 max-md:h-10"
      disabled={!isDirty || isSaving}
      onClick={discard}
    >
      <Undo2 className="h-3.5 w-3.5 max-[359px]:hidden" />
      Discard
    </Button>
  );

  const saveButton = (
    <Button
      type="button"
      size="sm"
      className="gap-1.5 max-md:h-10"
      disabled={!isDirty || isSaving}
      aria-label="Save changes"
      onClick={save}
    >
      {isSaving ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <Save className="h-3.5 w-3.5" />
      )}
      <span className="md:hidden">Save</span>
      <span className="hidden md:inline">Save changes</span>
    </Button>
  );

  const summariseLyrics = (lyrics: string): string => {
    const lines = lyrics.split("\n");
    const written = lines.filter((line) => line.trim()).length;

    if (written === 0) return "No lyrics on this file";

    const isSynced = lines.some((line) => LRC_TIMESTAMP.test(line.trim()));

    return `${written} lines | ${isSynced ? "synced" : "plain"}`;
  };

  return (
    <div
      ref={rootRef}
      className="flex flex-col max-md:[&_:focus-visible]:scroll-mb-20"
    >
      <span role="status" aria-live="polite" className="sr-only">
        {isDirty ? "Unsaved changes" : ""}
      </span>
      <div className="flex flex-col gap-3 border-b border-border px-4 pb-4 pt-2 md:flex-row md:items-start md:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <button
            type="button"
            onClick={() => setActiveLookup("cover-art")}
            aria-label="Change cover art"
            className="h-20 w-20 shrink-0 overflow-hidden rounded-md border border-border bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:h-24 lg:w-24"
          >
            {hasCoverArt ? (
              <img
                src={`/api/library/cover-art?path=${encodeURIComponent(detail.path)}&v=${coverArtVersion}`}
                alt="Cover art"
                className="h-full w-full object-cover"
              />
            ) : (
              <span className="flex h-full w-full flex-col items-center justify-center gap-1 px-2 text-center text-xs text-muted-foreground">
                <ImageOff className="h-4 w-4" />
                No cover art
              </span>
            )}
          </button>
          <div className="min-w-0">
            <h2 className="truncate text-xl font-semibold tracking-tight">
              {draft.title || removeFileExtension(detail.filename)}
            </h2>
            <Text mono muted className="mt-1 truncate" value={detail.path} />
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <TrackFormatBadge format={detail.format} />
              <Badge
                variant="outline"
                className="whitespace-nowrap border-border font-mono text-xs uppercase text-muted-foreground"
              >
                {formatClock(detail.duration)}
              </Badge>
              <Badge
                variant="outline"
                className="whitespace-nowrap border-border font-mono text-xs uppercase text-muted-foreground"
              >
                {formatSize(detail.size)}
              </Badge>
            </div>
          </div>
        </div>
        {detail.format !== "flac" && (
          <div className="-mx-4 -mb-4 border-t border-border md:hidden">
            {isUpgradeImpossible ? (
              <p className="px-4 py-2 text-xs leading-4 text-muted-foreground">
                FLAC upgrade unavailable: {upgradeDisabledReason}
              </p>
            ) : (
              <div className="flex items-center justify-between gap-3 px-4 py-2.5">
                <div className="min-w-0">
                  <p className="text-sm font-medium leading-5">
                    Upgrade to FLAC
                  </p>
                  <p className="mt-0.5 truncate text-xs leading-4 text-muted-foreground">
                    {upgradeDisabledReason ??
                      "Search Soulseek for a lossless copy"}
                  </p>
                </div>
                <div className="flex h-10 w-[66px] shrink-0 items-center justify-end">
                  {isUpgrading ? (
                    <Loader2
                      className="h-4 w-4 animate-spin text-muted-foreground"
                      aria-hidden="true"
                    />
                  ) : isUpgradeRequested ? (
                    <span className="text-xs font-medium text-emerald-400">
                      Started
                    </span>
                  ) : upgradeDisabledReason ? null : (
                    <Button
                      type="button"
                      size="sm"
                      className="h-10 px-2 text-xs"
                      aria-label="Upgrade to FLAC"
                      onClick={upgrade}
                    >
                      Upgrade
                    </Button>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
        <div className="hidden items-center self-end gap-2 md:flex">
          {isDirty && (
            <span className="text-xs text-amber-400">Unsaved changes</span>
          )}
          {detail.format !== "flac" &&
            (upgradeDisabledReason ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span
                    tabIndex={0}
                    className="inline-flex"
                    aria-disabled="true"
                    aria-label={`Upgrade to FLAC unavailable: ${upgradeDisabledReason}`}
                  >
                    {upgradeButton}
                  </span>
                </TooltipTrigger>
                <TooltipContent>{upgradeDisabledReason}</TooltipContent>
              </Tooltip>
            ) : (
              upgradeButton
            ))}
          {discardButton}
          {saveButton}
        </div>
      </div>
      <div className="flex flex-col gap-5 px-4 pb-8 pt-4 lg:grid lg:h-editor lg:grid-cols-2 lg:gap-6">
        <div className="min-h-0 lg:overflow-y-auto lg:pr-2 no-scrollbar">
          {TEXT_FIELDS.map(({ field, key, placeholder, className }) => (
            <TagRow
              key={field}
              field={field}
              frame={detail.frames[field]}
              source={sources[field]}
              isChanged={isChanged(key)}
              isFlashing={flashing.includes(field)}
              hint={
                field === "musicbrainz_id" && draft.musicbrainz_id ? (
                  <a
                    href={`https://musicbrainz.org/recording/${draft.musicbrainz_id}`}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-2 inline-flex items-center gap-1 text-xs text-sky-400 underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  >
                    Open on MusicBrainz
                    <ExternalLink className="h-3 w-3" />
                  </a>
                ) : undefined
              }
            >
              <Input
                id={`tag-${field}`}
                value={draft[key]}
                onChange={(event) => setField(key, event.target.value, field)}
                placeholder={placeholder}
                className={className}
              />
            </TagRow>
          ))}
          <TagRow
            field="lyrics"
            frame={detail.frames.lyrics}
            source={sources.lyrics}
            isChanged={isChanged("lyrics")}
            isFlashing={flashing.includes("lyrics")}
            hint={
              <Text
                mono
                muted
                className="mt-2"
                value={summariseLyrics(draft.lyrics)}
              />
            }
          >
            <Textarea
              id="tag-lyrics"
              value={draft.lyrics}
              onChange={(event) =>
                setField("lyrics", event.target.value, "lyrics")
              }
              onFocus={() => setActiveLookup("lyrics")}
              placeholder="Paste lyrics, or take a match from LRCLIB"
              className="min-h-48 resize-y font-mono text-xs leading-relaxed no-scrollbar"
            />
          </TagRow>
        </div>
        <Tabs
          value={activeLookup}
          onValueChange={(value) => setActiveLookup(value as LookupTab)}
          className="flex h-full max-h-[70vh] min-h-0 w-full flex-col rounded-md border border-border bg-card lg:max-h-none"
        >
          <TabsList className="shrink-0 items-center gap-2 px-3 py-2">
            <TabsTrigger
              value="recording"
              className={getLookupTabClass(Boolean(draft.musicbrainz_id))}
            >
              Recording
              {draft.musicbrainz_id ? (
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="sr-only">
                {" "}
                {draft.musicbrainz_id ? "linked" : "not linked"}
              </span>
            </TabsTrigger>
            <TabsTrigger
              value="lyrics"
              className={getLookupTabClass(Boolean(draft.lyrics.trim()))}
            >
              Lyrics
              {draft.lyrics.trim() ? (
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="sr-only">
                {" "}
                {draft.lyrics.trim() ? "set" : "not set"}
              </span>
            </TabsTrigger>
            <TabsTrigger
              value="cover-art"
              className={getLookupTabClass(hasCoverArt)}
            >
              Cover art
              {hasCoverArt ? (
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="sr-only">
                {" "}
                {hasCoverArt ? "set" : "not set"}
              </span>
            </TabsTrigger>
          </TabsList>
          <TabsContent
            value="recording"
            forceMount
            hidden={activeLookup !== "recording"}
            className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
          >
            <RecordingPanel
              initialQuery={searchQuery}
              linkedId={draft.musicbrainz_id}
              trackDuration={detail.duration}
              onApply={applyRecording}
            />
          </TabsContent>
          <TabsContent
            value="lyrics"
            forceMount
            hidden={activeLookup !== "lyrics"}
            className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
          >
            <LyricsPanel
              initialQuery={searchQuery}
              trackDuration={detail.duration}
              onApply={applyLyrics}
            />
          </TabsContent>
          <TabsContent
            value="cover-art"
            forceMount
            hidden={activeLookup !== "cover-art"}
            className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
          >
            <CoverArtPanel
              path={detail.path}
              hasCoverArt={hasCoverArt}
              version={coverArtVersion}
              query={coverArtQuery}
              onApplied={handleCoverArtApplied}
              onRemoved={handleCoverArtRemoved}
            />
          </TabsContent>
        </Tabs>
      </div>
      {isDirty && (
        <div
          ref={barRef}
          className="sticky bottom-0 z-10 flex items-center justify-between gap-2 border-t border-border bg-background px-4 py-2.5 md:hidden"
        >
          <span className="whitespace-nowrap text-xs text-amber-400">
            Unsaved changes
          </span>
          <div className="flex items-center gap-2">
            {discardButton}
            {saveButton}
          </div>
        </div>
      )}
    </div>
  );
};
