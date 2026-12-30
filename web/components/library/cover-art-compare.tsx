import { TableSkeleton } from "@/components/common/table-skeleton";
import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import { CoverArtCandidate } from "@/hooks/useLibrary";
import { cn } from "@/lib/utils";
import { ImageOff, Loader2, Trash2 } from "lucide-react";
import { useState } from "react";
import { PanelMessage } from "./source-panel";

const NOTE =
  "Cover art changes apply right away, separately from Save changes.";

const SOURCE_LABELS: Record<CoverArtCandidate["source"], string> = {
  coverartarchive: "Cover Art Archive",
  deezer: "Deezer",
};

export const candidateKey = (candidate: CoverArtCandidate): string =>
  `${candidate.source}:${candidate.url}`;

const SQUARE_BASE =
  "relative aspect-square overflow-hidden rounded-md border border-border bg-muted";

const PLACEHOLDER_BASE =
  "flex aspect-square flex-col items-center justify-center gap-1 overflow-hidden rounded-md border border-dashed border-border bg-muted/30 px-2 text-center text-xs text-muted-foreground";

const COMPARE_WIDTH =
  "w-full max-w-[min(100%,40vh)] lg:w-[min(100cqw,100cqh)] lg:max-w-none";

const LONE_WIDTH = "w-[min(100%,256px,40vh)] lg:w-[min(100cqw,100cqh,256px)]";

const CELL_CLASS =
  "flex min-w-0 flex-1 items-center justify-center lg:min-h-0 lg:[container-type:size]";

const STRIP_CLASS =
  "-mx-1.5 flex shrink-0 items-start gap-2 overflow-x-auto px-1.5 py-1.5 [scrollbar-color:hsl(var(--muted-foreground))_hsl(var(--muted))] [scrollbar-width:thin]";

interface IProps {
  currentUrl: string | null;
  candidates: CoverArtCandidate[];
  hasQuery: boolean;
  isLoading: boolean;
  isError: boolean;
  hasResults: boolean;
  isApplying: boolean;
  isRemoving: boolean;
  onApply: (candidate: CoverArtCandidate) => void;
  onRemove: () => void;
  onHideCandidate: (candidate: CoverArtCandidate) => void;
}

const CoverImage = ({
  url,
  thumbnailUrl,
  alt,
  onFail,
}: {
  url: string;
  thumbnailUrl: string;
  alt: string;
  onFail?: () => void;
}) => {
  const [isLoaded, setIsLoaded] = useState(false);

  return (
    <div className="relative h-full w-full overflow-hidden bg-muted">
      {thumbnailUrl !== url && (
        <img
          src={thumbnailUrl}
          alt=""
          aria-hidden="true"
          className={cn(
            "absolute inset-0 h-full w-full object-contain transition-opacity",
            isLoaded && "opacity-0",
          )}
        />
      )}
      <img
        src={url}
        alt={alt}
        onLoad={() => setIsLoaded(true)}
        onError={onFail}
        className={cn(
          "absolute inset-0 h-full w-full object-contain transition-opacity",
          isLoaded ? "opacity-100" : "opacity-0",
        )}
      />
    </div>
  );
};

const CurrentCover = ({
  url,
  className,
}: {
  url: string | null;
  className: string;
}) => {
  const [hasFailed, setHasFailed] = useState(false);

  if (url === null || hasFailed) {
    return (
      <div className={cn(PLACEHOLDER_BASE, className)}>
        <ImageOff className="h-4 w-4" aria-hidden="true" />
        {url === null ? "No cover art" : "Cover art could not be loaded"}
      </div>
    );
  }

  return (
    <div className={cn(SQUARE_BASE, className)}>
      <CoverImage
        key={url}
        url={url}
        thumbnailUrl={url}
        alt="Current cover art"
        onFail={() => setHasFailed(true)}
      />
    </div>
  );
};

export const CoverArtCompare = ({
  currentUrl,
  candidates,
  hasQuery,
  isLoading,
  isError,
  hasResults,
  isApplying,
  isRemoving,
  onApply,
  onRemove,
  onHideCandidate,
}: IProps) => {
  const [pickedKey, setPickedKey] = useState<string | null>(null);
  const isReady = hasQuery && !isLoading && !isError;
  const picked = isReady
    ? (candidates.find(
        (candidate) => candidateKey(candidate) === pickedKey,
      ) ??
      candidates[0] ??
      null)
    : null;
  const busy = isApplying || isRemoving;
  const hasCurrent = currentUrl !== null;
  const meta = picked
    ? [picked.artist_name, SOURCE_LABELS[picked.source]]
        .filter(Boolean)
        .join(" - ")
    : "";
  const message = !hasQuery
    ? "Save artist and album tags to search for cover art."
    : isError
      ? "Cover art services did not respond. Try again in a moment."
      : hasResults
        ? "The cover previews could not be loaded."
        : "No cover art matches the saved artist and album.";
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-3 no-scrollbar">
        {picked === null ? (
          <>
            <div className="flex min-h-0 flex-1 items-center justify-center py-2 lg:min-h-[8rem] lg:[container-type:size]">
              <CurrentCover
                key={currentUrl ?? "none"}
                url={currentUrl}
                className={LONE_WIDTH}
              />
            </div>
            <div className="min-w-0">
              {isLoading ? (
                <TableSkeleton rows={2} />
              ) : (
                <PanelMessage value={message} />
              )}
            </div>
          </>
        ) : (
          <>
            <div className="flex flex-col gap-1.5 lg:flex-1">
              <div className="grid shrink-0 grid-cols-2 gap-3">
                <Text muted className="text-center" value="Current" />
                <Text muted className="text-center" value="New" />
              </div>
              <div className="flex gap-3 lg:min-h-[8rem] lg:flex-1">
                <div className={CELL_CLASS}>
                  <CurrentCover
                    key={currentUrl ?? "none"}
                    url={currentUrl}
                    className={COMPARE_WIDTH}
                  />
                </div>
                <div className={CELL_CLASS}>
                  <div className={cn(SQUARE_BASE, COMPARE_WIDTH)}>
                    <CoverImage
                      key={picked.url}
                      url={picked.url}
                      thumbnailUrl={picked.thumbnail_url}
                      alt={`${picked.title} cover art`}
                    />
                  </div>
                </div>
              </div>
              <div className="grid shrink-0 grid-cols-2 gap-3">
                <div className="col-start-2 min-w-0 text-center">
                  <Text
                    className="truncate font-medium"
                    value={picked.title}
                    title={picked.title}
                  />
                  <Text muted className="truncate" value={meta} title={meta} />
                </div>
              </div>
            </div>
            <div className={STRIP_CLASS}>
              {candidates.map((candidate, index) => {
                const key = candidateKey(candidate);
                const isPicked = key === candidateKey(picked);
                const label = `${SOURCE_LABELS[candidate.source]} cover art: ${candidate.title}`;

                return (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={isPicked}
                    aria-label={`${label}, ${index + 1} of ${candidates.length}`}
                    title={label}
                    disabled={busy}
                    onClick={() => setPickedKey(key)}
                    className="relative aspect-square w-[72px] min-w-[48px] shrink overflow-hidden rounded-md border border-border bg-muted transition-colors hover:border-muted-foreground/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
                  >
                    <img
                      src={candidate.thumbnail_url}
                      alt=""
                      loading="lazy"
                      onError={() => onHideCandidate(candidate)}
                      className="h-full w-full object-cover"
                    />
                    {isPicked && (
                      <span
                        aria-hidden="true"
                        className="pointer-events-none absolute inset-0 rounded-[5px] ring-2 ring-primary ring-inset"
                      />
                    )}
                  </button>
                );
              })}
            </div>
          </>
        )}
        <Text muted value={NOTE} />
      </div>
      {(hasCurrent || picked !== null) && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-border p-3">
          <div>
            {hasCurrent && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-8 gap-1.5 text-xs hover:bg-destructive hover:text-destructive-foreground focus-visible:bg-destructive focus-visible:text-destructive-foreground focus-visible:ring-destructive"
                disabled={busy}
                aria-label="Remove current cover art"
                onClick={onRemove}
              >
                {isRemoving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                Remove current
              </Button>
            )}
          </div>
          {picked !== null && (
            <Button
              type="button"
              size="sm"
              className="h-8 gap-1.5 text-xs"
              disabled={busy}
              aria-label={`${
                hasCurrent ? "Replace cover" : "Use this cover"
              }: ${picked.title}`}
              onClick={() => onApply(picked)}
            >
              {isApplying && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {hasCurrent ? "Replace cover" : "Use this cover"}
            </Button>
          )}
        </div>
      )}
    </div>
  );
};
