import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import { LyricsCandidate } from "@/hooks/useLibrary";
import { cn, formatClock } from "@/lib/utils";
import { Check } from "lucide-react";
import { useRef, useState } from "react";

type LyricsMode = "synced" | "plain";

interface ILyricLine {
  time: string;
  text: string;
}

const getLyricsMode = (
  candidate: LyricsCandidate,
  preferred: LyricsMode,
): LyricsMode | null => {
  if (candidate.instrumental) return null;
  if (!candidate.synced_lyrics && !candidate.plain_lyrics) return null;
  if (preferred === "synced" && candidate.synced_lyrics) return "synced";
  if (preferred === "plain" && candidate.plain_lyrics) return "plain";

  return candidate.synced_lyrics ? "synced" : "plain";
};

const getLyricsBody = (
  candidate: LyricsCandidate,
  mode: LyricsMode | null,
): string => {
  if (mode === "synced") return candidate.synced_lyrics;
  if (mode === "plain") return candidate.plain_lyrics;

  return "";
};

const formatStampTime = (seconds: number): string =>
  seconds === 0 ? "0:00" : formatClock(seconds);

const parseSyncedLine = (line: string): ILyricLine | null => {
  const text = line.trim();

  if (!text) return null;
  if (!line.startsWith("[")) return { time: "", text };

  const end = line.indexOf("]");

  if (end === -1) return { time: "", text };

  const [minutes, seconds] = line.slice(1, end).split(":");
  const total = Number(minutes) * 60 + Number(seconds);

  if (!minutes || !seconds || !Number.isFinite(total) || total < 0) {
    return { time: "", text };
  }

  const body = line.slice(end + 1).trim();

  return body ? { time: formatStampTime(total), text: body } : null;
};

const parseSyncedLines = (lyrics: string): ILyricLine[] =>
  lyrics
    .split("\n")
    .map(parseSyncedLine)
    .filter((line): line is ILyricLine => line !== null);

const orderByClosestDuration = (
  candidates: LyricsCandidate[],
  trackDuration: number,
): LyricsCandidate[] => {
  if (!trackDuration) return [...candidates];

  let bestIndex = -1;
  let bestDelta = Infinity;

  candidates.forEach((candidate, index) => {
    const canUse =
      !candidate.instrumental &&
      Boolean(candidate.synced_lyrics || candidate.plain_lyrics);
    const delta = Math.abs(candidate.duration - trackDuration);

    if (!canUse || !candidate.duration) return;
    if (delta >= bestDelta) return;

    bestIndex = index;
    bestDelta = delta;
  });

  if (bestIndex <= 0) return [...candidates];

  const best = candidates[bestIndex];

  return [best, ...candidates.filter((_, index) => index !== bestIndex)];
};

const isExactDurationMatch = (
  duration: number,
  trackDuration: number,
): boolean =>
  Boolean(duration) && Boolean(trackDuration) && duration === trackDuration;

const SyncedLines = ({ lyrics }: { lyrics: string }) => (
  <div className="flex flex-col">
    {parseSyncedLines(lyrics).map((line, index) => (
      <div key={index} className="flex gap-3">
        <span className="w-10 shrink-0 select-none text-right font-mono text-xs leading-5 tabular-nums text-muted-foreground">
          {line.time}
        </span>
        <span className="min-w-0 flex-1 break-words text-sm leading-5">
          {line.text}
        </span>
      </div>
    ))}
  </div>
);

interface IProps {
  candidates: LyricsCandidate[];
  trackDuration: number;
  onApply: (lyrics: string) => void;
}

export const LyricsReader = ({
  candidates,
  trackDuration,
  onApply,
}: IProps) => {
  const orderedCandidates = orderByClosestDuration(candidates, trackDuration);
  const [selectedId, setSelectedId] = useState<number>(
    orderedCandidates[0].id,
  );
  const [mode, setMode] = useState<LyricsMode>("synced");
  const listRef = useRef<HTMLDivElement>(null);
  const selected =
    orderedCandidates.find((candidate) => candidate.id === selectedId) ??
    orderedCandidates[0];

  const selectIndex = (index: number): void => {
    const clamped = Math.min(Math.max(index, 0), orderedCandidates.length - 1);
    const next = orderedCandidates[clamped];

    if (next.id !== selectedId) {
      setSelectedId(next.id);
      setMode("synced");
    }

    listRef.current
      ?.querySelectorAll<HTMLElement>('[role="option"]')
      [clamped]?.focus();
  };

  const handleKeyDown = (
    event: React.KeyboardEvent<HTMLDivElement>,
    index: number,
  ): void => {
    if (event.key === " ") {
      event.preventDefault();
      return;
    }

    const targets: Partial<Record<string, number>> = {
      ArrowDown: index + 1,
      ArrowUp: index - 1,
      Home: 0,
      End: orderedCandidates.length - 1,
    };
    const target = targets[event.key];

    if (target === undefined) return;

    event.preventDefault();
    selectIndex(target);
  };

  const renderLength = (candidate: LyricsCandidate): React.JSX.Element => {
    const isDurationMatch = isExactDurationMatch(
      candidate.duration,
      trackDuration,
    );

    if (!candidate.duration) {
      return (
        <Text
          muted
          className="shrink-0 text-right tabular-nums"
          value="—"
        />
      );
    }

    if (isDurationMatch) {
      return (
        <span className="inline-flex shrink-0 items-center justify-end gap-1 text-emerald-400">
          <Check className="h-3 w-3" aria-hidden="true" />
          <Text
            className="tabular-nums text-emerald-400"
            title="Matches the file length"
            value={formatClock(candidate.duration)}
          />
          <span className="sr-only">, matches the file length</span>
        </span>
      );
    }

    return (
      <Text
        className="shrink-0 text-right tabular-nums text-foreground"
        value={formatClock(candidate.duration)}
      />
    );
  };

  const activeMode = getLyricsMode(selected, mode);
  const activeLyrics = getLyricsBody(selected, activeMode);
  const hasBothModes = Boolean(selected.synced_lyrics && selected.plain_lyrics);
  const secondary = [selected.artist_name, selected.album_name]
    .filter(Boolean)
    .join(" - ");
  const emptyMessage = selected.instrumental
    ? "Marked instrumental, no lyrics to copy."
    : "No lyrics in this entry.";
  const useLabel = `Use ${activeMode} lyrics for ${selected.track_name}${
    selected.artist_name ? ` by ${selected.artist_name}` : ""
  }`;

  return (
    <div className="flex min-h-0 flex-1 flex-col xl:flex-row">
      <div
        ref={listRef}
        role="listbox"
        aria-label="Lyrics results"
        className="min-h-0 max-h-40 shrink-0 overflow-y-auto border-b border-border no-scrollbar lg:h-[35%] lg:max-h-none xl:h-auto xl:w-2/5 xl:flex-none xl:border-b-0 xl:border-r"
      >
        {orderedCandidates.map((candidate, index) => {
          const isSelected = candidate.id === selected.id;
          const listSecondary = candidate.album_name || candidate.artist_name;

          return (
            <div
              key={candidate.id}
              role="option"
              aria-selected={isSelected}
              tabIndex={isSelected ? 0 : -1}
              onClick={() => selectIndex(index)}
              onKeyDown={(event) => handleKeyDown(event, index)}
              className={cn(
                "flex cursor-pointer items-center gap-2 border-b border-border px-3 py-2 transition-colors last:border-b-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                isSelected ? "bg-secondary" : "hover:bg-muted/40",
              )}
            >
              <div className="min-w-0 flex-1">
                <Text
                  variant="sm"
                  className={cn("truncate", isSelected && "font-medium")}
                  value={candidate.track_name}
                  title={candidate.track_name}
                />
                {listSecondary && (
                  <Text
                    muted
                    className="truncate"
                    value={listSecondary}
                    title={listSecondary}
                  />
                )}
              </div>
              {renderLength(candidate)}
            </div>
          );
        })}
      </div>
      <div className="flex min-h-52 min-w-0 flex-1 flex-col">
        <div className="flex shrink-0 items-start justify-between gap-2 border-b border-border px-3 py-2.5">
          <div className="min-w-0">
            <Text
              variant="sm"
              className="truncate font-medium"
              value={selected.track_name}
              title={selected.track_name}
            />
            {secondary && (
              <Text
                muted
                className="truncate"
                value={secondary}
                title={secondary}
              />
            )}
          </div>
          {hasBothModes && (
            <div
              role="group"
              aria-label="Lyrics format"
              className="inline-flex shrink-0 rounded-md border border-border bg-background p-0.5"
            >
              {(["synced", "plain"] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={activeMode === option}
                  onClick={() => setMode(option)}
                  className={cn(
                    "rounded-sm px-2 py-0.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    activeMode === option
                      ? "bg-secondary text-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {option === "synced" ? "Synced" : "Plain"}
                </button>
              ))}
            </div>
          )}
        </div>
        <div
          key={`${selected.id}-${activeMode ?? "none"}`}
          role="region"
          aria-label="Lyrics preview"
          tabIndex={0}
          className="min-h-0 flex-1 overflow-y-auto px-3 py-2.5 no-scrollbar focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        >
          {activeMode === "synced" && <SyncedLines lyrics={activeLyrics} />}
          {activeMode === "plain" && (
            <p className="whitespace-pre-wrap break-words text-sm leading-5">
              {activeLyrics.trim()}
            </p>
          )}
          {activeMode === null && (
            <Text muted className="py-6 text-center" value={emptyMessage} />
          )}
        </div>
        {activeMode && (
          <div className="shrink-0 border-t border-border p-3">
            <Button
              type="button"
              size="sm"
              className="h-8 w-full text-xs"
              aria-label={useLabel}
              onClick={() => onApply(activeLyrics)}
            >
              Use {activeMode} lyrics
            </Button>
          </div>
        )}
      </div>
    </div>
  );
};
