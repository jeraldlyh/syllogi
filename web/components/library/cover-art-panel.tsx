import { TableSkeleton } from "@/components/common/table-skeleton";
import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import {
  CoverArtCandidate,
  CoverArtQuery,
  useCoverArtCandidates,
} from "@/hooks/useLibrary";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Check, ImageOff, Loader2, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { PanelMessage } from "./source-panel";

const SOURCE_LABELS: Record<CoverArtCandidate["source"], string> = {
  coverartarchive: "Cover Art Archive",
  deezer: "Deezer",
};

const candidateKey = (candidate: CoverArtCandidate): string =>
  `${candidate.source}:${candidate.url}`;

interface IProps {
  path: string;
  hasCoverArt: boolean;
  query: CoverArtQuery | null;
  onSaved: () => void;
}

export const CoverArtPanel = ({ path, hasCoverArt, query, onSaved }: IProps) => {
  const [showCoverArt, setShowCoverArt] = useState(hasCoverArt);
  const [version, setVersion] = useState(0);
  const [failed, setFailed] = useState<Set<string>>(() => new Set());
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [isApplying, setIsApplying] = useState(false);
  const [isRemoving, setIsRemoving] = useState(false);
  const { data, isLoading, isError } = useCoverArtCandidates(query);

  const candidates = (data ?? []).filter(
    (candidate) => !failed.has(candidateKey(candidate)),
  );
  const selected = candidates.find(
    (candidate) => candidateKey(candidate) === selectedKey,
  );

  const apply = async (): Promise<void> => {
    if (!selected) return;

    setIsApplying(true);

    try {
      const response = await api<{ path: string; has_cover_art: boolean }>({
        method: "PUT",
        service: "library",
        path: "cover-art",
        body: { path, url: selected.url },
      });

      if (response.statusCode !== 200 || !response.data) {
        toast.error("Could not apply cover art", {
          description: response.error?.message || path,
        });
        return;
      }

      setShowCoverArt(true);
      setVersion((previous) => previous + 1);
      onSaved();
      toast.success("Cover art applied", {
        description: "Cover art updated for this track.",
      });
    } catch {
      toast.error("Could not apply cover art", {
        description: "Unable to reach the server right now.",
      });
    } finally {
      setIsApplying(false);
    }
  };

  const remove = async (): Promise<void> => {
    setIsRemoving(true);

    try {
      const response = await api<{ path: string; has_cover_art: boolean }>({
        method: "DELETE",
        service: "library",
        path: "cover-art",
        query: { path },
      });

      if (response.statusCode !== 200 || !response.data) {
        toast.error("Could not remove cover art", {
          description: response.error?.message || path,
        });
        return;
      }

      setShowCoverArt(false);
      setVersion((previous) => previous + 1);
      onSaved();
      toast.success("Cover art removed", {
        description: "Cover art removed for this track.",
      });
    } catch {
      toast.error("Could not remove cover art", {
        description: "Unable to reach the server right now.",
      });
    } finally {
      setIsRemoving(false);
    }
  };

  const hideCandidate = (key: string): void => {
    setFailed((previous) => new Set(previous).add(key));
  };

  const renderCandidates = (): React.JSX.Element => {
    if (!query) {
      return (
        <PanelMessage value="Save artist and album tags to search for cover art." />
      );
    }

    if (isLoading) {
      return <TableSkeleton rows={2} />;
    }

    if (isError) {
      return (
        <PanelMessage value="Cover art services did not respond. Try again in a moment." />
      );
    }

    if (candidates.length === 0) {
      return (
        <PanelMessage value="No cover art matches the saved artist and album." />
      );
    }

    return (
      <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        {candidates.map((candidate) => {
          const key = candidateKey(candidate);
          const isSelected = key === selectedKey;

          return (
            <li key={key}>
              <button
                type="button"
                aria-pressed={isSelected}
                aria-label={`Use ${SOURCE_LABELS[candidate.source]} cover art: ${candidate.title}`}
                onClick={() => setSelectedKey(key)}
                className={cn(
                  "flex w-full flex-col gap-1.5 rounded-md border p-1.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  isSelected
                    ? "border-primary ring-2 ring-primary/60"
                    : "border-border hover:border-muted-foreground/30",
                )}
              >
                <span className="relative block">
                  <img
                    src={candidate.thumbnail_url}
                    alt=""
                    loading="lazy"
                    onError={() => hideCandidate(key)}
                    className="aspect-square w-full rounded object-cover"
                  />
                  {isSelected && (
                    <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-primary text-primary-foreground">
                      <Check className="h-3 w-3" />
                    </span>
                  )}
                </span>
                <span className="truncate font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                  {SOURCE_LABELS[candidate.source]}
                </span>
                <span className="block truncate text-xs font-medium">
                  {candidate.title}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    );
  };

  return (
    <section className="flex h-full min-h-0 flex-col rounded-md border border-border bg-card">
      <header className="flex items-center justify-between gap-2 border-b border-border px-3 py-2.5">
        <h3 className="font-mono text-xs uppercase tracking-widest text-foreground">
          Cover
        </h3>
        <span className="font-mono text-xs uppercase tracking-widest text-amber-400">
          artwork
        </span>
      </header>
      <div className="flex max-h-72 min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3 lg:max-h-none no-scrollbar">
        <Text
          variant="xs"
          muted
          value="Cover art changes apply immediately and are not part of Save changes."
        />
        <div className="flex items-start gap-3">
          <div className="h-24 w-24 shrink-0 overflow-hidden rounded-md border border-border bg-muted">
            {showCoverArt ? (
              <img
                src={`/api/library/cover-art?path=${encodeURIComponent(path)}&v=${version}`}
                alt="Current cover art"
                className="h-full w-full object-cover"
              />
            ) : (
              <div className="flex h-full w-full flex-col items-center justify-center gap-1 px-2 text-center text-xs text-muted-foreground">
                <ImageOff className="h-4 w-4" />
                No cover art
              </div>
            )}
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-2">
            <Button
              type="button"
              size="sm"
              className="h-7 gap-1.5 text-xs"
              disabled={!selected || isApplying}
              onClick={apply}
            >
              {isApplying ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              Apply cover art
            </Button>
            {showCoverArt && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 gap-1.5 text-xs"
                disabled={isRemoving}
                onClick={remove}
              >
                {isRemoving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                Remove cover art
              </Button>
            )}
          </div>
        </div>
        {renderCandidates()}
      </div>
    </section>
  );
};
