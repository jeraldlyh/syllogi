import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { RecordingMatch, useRecordingMatches } from "@/hooks/useLibrary";
import { cn, formatClock } from "@/lib/utils";
import { Check, ExternalLink, Link2 } from "lucide-react";
import { useState } from "react";
import { PanelMessage, SourcePanel } from "./source-panel";

const MAX_GENRES = 4;
const DURATION_MATCH_TOLERANCE_SECONDS = 2;

interface IProps {
  initialQuery: string;
  linkedId: string;
  trackDuration: number;
  onApply: (match: RecordingMatch) => void;
}

export const RecordingPanel = ({
  initialQuery,
  linkedId,
  trackDuration,
  onApply,
}: IProps) => {
  const [query, setQuery] = useState(initialQuery);
  const { data, isLoading, isError } = useRecordingMatches(query || null);

  const renderResults = (): React.JSX.Element => {
    if (isLoading) {
      return <PanelMessage value="Searching MusicBrainz..." />;
    }

    if (isError) {
      return (
        <PanelMessage value="MusicBrainz did not respond. Search again in a moment." />
      );
    }

    if (!data || data.length === 0) {
      return (
        <PanelMessage value="No recordings match that search. Try the artist and title on their own." />
      );
    }

    return (
      <div className="overflow-hidden rounded-md border border-border">
        <Table>
          <TableHeader>
            <TableRow className="text-xs text-muted-foreground hover:bg-transparent">
              <TableHead className="w-full">Recording</TableHead>
              <TableHead className="hidden sm:table-cell w-px whitespace-nowrap">
                Year
              </TableHead>
              <TableHead className="w-px whitespace-nowrap text-right">
                Length
              </TableHead>
              <TableHead className="w-px">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.map((match) => {
              const isLinked = Boolean(linkedId) && match.id === linkedId;
              const isDurationMatch =
                Boolean(match.duration) &&
                Boolean(trackDuration) &&
                Math.abs(match.duration - trackDuration) <=
                  DURATION_MATCH_TOLERANCE_SECONDS;
              const genres = match.genres.slice(0, MAX_GENRES).join(", ");
              const firstLineTitle = `${match.title}${
                match.disambiguation ? ` (${match.disambiguation})` : ""
              }${genres ? `\nGenres: ${genres}` : ""}`;

              return (
                <TableRow
                  key={match.id}
                  className={cn(isLinked && "bg-primary/5 hover:bg-primary/10")}
                >
                  <TableCell className="max-w-0 w-full align-middle">
                    <div
                      className="flex min-w-0 items-center gap-1"
                      title={firstLineTitle}
                    >
                      {isLinked && (
                        <>
                          <Link2
                            className="h-3.5 w-3.5 shrink-0 text-primary"
                            aria-hidden="true"
                          />
                          <span className="sr-only">Linked: </span>
                        </>
                      )}
                      <div className="min-w-0 truncate">
                        <Text
                          variant="sm"
                          className="inline truncate font-medium"
                          value={match.title}
                        />
                        {match.disambiguation && (
                          <span className="text-sm text-muted-foreground">
                            &nbsp;({match.disambiguation})
                          </span>
                        )}
                      </div>
                    </div>
                    <Text
                      muted
                      className="truncate"
                      value={[match.artist_name, match.album_name]
                        .filter(Boolean)
                        .join(" - ")}
                    />
                  </TableCell>
                  <TableCell className="hidden sm:table-cell w-px whitespace-nowrap align-middle">
                    <Text
                      muted
                      className="tabular-nums"
                      value={match.year || "—"}
                    />
                  </TableCell>
                  <TableCell className="w-px whitespace-nowrap text-right align-middle">
                    {match.duration > 0 ? (
                      isDurationMatch ? (
                        <span className="inline-flex items-center justify-end gap-1 text-emerald-400">
                          <Check className="h-3 w-3" aria-hidden="true" />
                          <Text
                            className="tabular-nums text-emerald-400"
                            title="Matches the file length"
                            value={formatClock(match.duration)}
                          />
                          <span className="sr-only">
                            , matches the file length
                          </span>
                        </span>
                      ) : (
                        <Text
                          className="tabular-nums"
                          value={formatClock(match.duration)}
                        />
                      )
                    ) : (
                      <Text muted className="tabular-nums" value="—" />
                    )}
                  </TableCell>
                  <TableCell className="w-px whitespace-nowrap align-middle">
                    <div className="flex items-center justify-end gap-1">
                      <Button
                        type="button"
                        size="sm"
                        variant={isLinked ? "secondary" : "default"}
                        className="h-7 text-xs"
                        aria-label={
                          isLinked
                            ? `Reapply recording ${match.title}`
                            : `Use recording ${match.title}`
                        }
                        onClick={() => onApply(match)}
                      >
                        {isLinked ? "Reapply" : "Use"}
                      </Button>
                      <Button
                        asChild
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-foreground"
                      >
                        <a
                          href={match.url}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={`Open ${match.title} on MusicBrainz`}
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    );
  };

  return (
    <SourcePanel
      placeholder="Search MusicBrainz by artist and title"
      initialQuery={initialQuery}
      onSearch={setQuery}
    >
      {renderResults()}
    </SourcePanel>
  );
};
