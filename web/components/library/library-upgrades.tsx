import { Text } from "@/components/common/text";
import { TrackFormatBadge } from "@/components/common/track-format-badge";
import { TableSkeleton } from "@/components/common/table-skeleton";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { LibraryFormat } from "@/hooks/useLibrary";
import { UpgradeSession, useUpgradeSessions } from "@/hooks/useUpgradeSessions";
import { cn, formatDate, formatDateTime, formatTime } from "@/lib/utils";
import {
  ArrowRight,
  ArrowUpCircle,
  CircleCheck,
  CircleX,
  Clock,
  Loader2,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";

const getSourceFormat = (
  path: string,
): { format: LibraryFormat | null; label: string } => {
  const extension = path.match(/\.([^./]+)$/)?.[1]?.toLowerCase() ?? "";
  const format =
    extension === "mp3" || extension === "opus" || extension === "flac"
      ? extension
      : null;

  return { format, label: extension.toUpperCase() || "?" };
};

const getTargetBadgeClass = (
  status: UpgradeSession["status"],
): string | undefined => {
  if (status === "pending" || status === "downloading") {
    return "opacity-50 border-dashed";
  }

  if (status === "failed") {
    return "opacity-40 line-through";
  }

  return undefined;
};

const getUpgradeOutcome = (
  upgrade: UpgradeSession,
): {
  icon: LucideIcon;
  iconClass: string;
  label: string;
  detail: string | null;
  spin?: boolean;
} => {
  if (upgrade.status === "pending") {
    return {
      icon: Clock,
      iconClass: "text-muted-foreground",
      label: "Queued",
      detail: null,
    };
  }

  if (upgrade.status === "downloading") {
    return {
      icon: Loader2,
      iconClass: "text-amber-400",
      label: "Finding a FLAC",
      detail: null,
      spin: true,
    };
  }

  if (upgrade.status === "failed") {
    return {
      icon: CircleX,
      iconClass: "text-red-400",
      label: "Not upgraded",
      detail: upgrade.error_message,
    };
  }

  const restored = upgrade.restored_playlists;
  const restoredLabel =
    restored > 0
      ? `Restored in ${restored} ${restored === 1 ? "playlist" : "playlists"}`
      : null;

  if (upgrade.error_message) {
    return {
      icon: TriangleAlert,
      iconClass: "text-amber-400",
      label: "Upgraded",
      detail: restoredLabel
        ? `${restoredLabel}. ${upgrade.error_message}`
        : upgrade.error_message,
    };
  }

  return {
    icon: CircleCheck,
    iconClass: "text-emerald-400",
    label: "Upgraded",
    detail: restoredLabel,
  };
};

export const LibraryUpgrades = () => {
  const { data, isError, isLoading } = useUpgradeSessions();

  const renderContent = (): React.JSX.Element => {
    if (isLoading) {
      return <TableSkeleton />;
    }

    if (isError) {
      return (
        <div className="flex items-center justify-center py-6">
          <Text
            className="text-muted-foreground italic text-red-400"
            value="Failed to load upgrade activity"
          />
        </div>
      );
    }

    if (!data || data.length === 0) {
      return (
        <div className="flex flex-col items-center justify-center gap-2 py-8">
          <ArrowUpCircle className="size-8 text-muted-foreground/40" />
          <Text variant="sm" muted className="italic" value="No upgrades yet" />
        </div>
      );
    }

    const sortedUpgrades = [...data]
      .sort(
        (a, b) =>
          new Date(b.started_at).getTime() - new Date(a.started_at).getTime(),
      )
      .slice(0, 10);

    return (
      <div className="overflow-x-auto overflow-y-auto rounded-md border border-border max-h-72">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent text-xs text-muted-foreground">
              <TableHead className="hidden md:table-cell w-px whitespace-nowrap">
                Time
              </TableHead>
              <TableHead className="w-full">Track</TableHead>
              <TableHead className="hidden md:table-cell w-px whitespace-nowrap">
                Upgrade
              </TableHead>
              <TableHead className="w-px">Outcome</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sortedUpgrades.map((upgrade) => {
              const source = getSourceFormat(upgrade.path);
              const outcome = getUpgradeOutcome(upgrade);
              const OutcomeIcon = outcome.icon;
              const finishedAt = upgrade.finished_at;
              const timeTitle = finishedAt
                ? `Started ${formatDateTime(upgrade.started_at)}, finished ${formatDateTime(finishedAt)}`
                : `Started ${formatDateTime(upgrade.started_at)}`;

              return (
                <TableRow key={upgrade.id}>
                  <TableCell className="hidden md:table-cell w-px whitespace-nowrap align-top">
                    <Text
                      muted
                      title={timeTitle}
                      className="tabular-nums"
                      value={formatDate(finishedAt ?? upgrade.started_at)}
                    />
                    <Text
                      muted
                      className="tabular-nums"
                      value={formatTime(finishedAt ?? upgrade.started_at)}
                    />
                  </TableCell>
                  <TableCell className="max-w-0 w-full align-top">
                    <Text
                      variant="sm"
                      title={upgrade.path}
                      className="truncate font-medium"
                      value={upgrade.track_name}
                    />
                    <Text
                      muted
                      className="truncate"
                      value={upgrade.artist_name}
                    />
                  </TableCell>
                  <TableCell className="hidden md:table-cell w-px whitespace-nowrap align-top">
                    <div className="flex items-center gap-1.5">
                      {source.format ? (
                        <TrackFormatBadge format={source.format} />
                      ) : (
                        <Badge
                          variant="outline"
                          className="font-mono uppercase tracking-wider border-muted/30 bg-muted/10 text-muted-foreground"
                        >
                          {source.label}
                        </Badge>
                      )}
                      <ArrowRight
                        aria-hidden
                        className="h-3 w-3 text-muted-foreground"
                      />
                      <span className="sr-only">to</span>
                      <TrackFormatBadge
                        format="flac"
                        className={getTargetBadgeClass(upgrade.status)}
                      />
                    </div>
                  </TableCell>
                  <TableCell className="min-w-[12rem] max-w-[18rem] align-top">
                    <div className="flex items-center gap-1.5">
                      <OutcomeIcon
                        aria-hidden
                        className={cn(
                          "h-3.5 w-3.5 shrink-0",
                          outcome.iconClass,
                          outcome.spin && "motion-safe:animate-spin",
                        )}
                      />
                      <Text value={outcome.label} />
                    </div>
                    {outcome.detail && (
                      <Text
                        muted
                        title={outcome.detail}
                        className="line-clamp-2 pl-5 mt-0.5"
                        value={outcome.detail}
                      />
                    )}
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
    <Card>
      <CardHeader className="flex flex-row items-center justify-between pb-3">
        <CardTitle className="text-base font-medium text-foreground">
          Recent Upgrades
        </CardTitle>
      </CardHeader>
      <CardContent>{renderContent()}</CardContent>
    </Card>
  );
};
