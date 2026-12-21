import { TableSkeleton } from "@/components/common/table-skeleton";
import { Text } from "@/components/common/text";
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
import {
  UpgradeSession,
  useUpgradeSessions,
} from "@/hooks/useUpgradeSessions";
import { cn, formatDateTime } from "@/lib/utils";
import { ArrowUpCircle } from "lucide-react";

const UpgradeStatusBadge = ({
  status,
}: {
  status: UpgradeSession["status"];
}) => {
  const labels: Record<UpgradeSession["status"], string> = {
    pending: "Pending",
    downloading: "Downloading",
    completed: "Completed",
    failed: "Failed",
  };

  return (
    <Badge
      variant="outline"
      className={cn({
        "border-emerald-500/30 bg-emerald-500/10 text-emerald-400":
          status === "completed",
        "border-amber-500/30 bg-amber-500/10 text-amber-400 animate-pulse":
          status === "downloading",
        "border-red-500/30 bg-red-500/10 text-red-400": status === "failed",
        "border-muted/30 bg-muted/10 text-muted-foreground":
          status === "pending",
      })}
    >
      {labels[status]}
    </Badge>
  );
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
          <Text
            variant="sm"
            muted
            className="italic"
            value="No upgrades yet"
          />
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
              <TableHead className="w-full">Track</TableHead>
              <TableHead className="whitespace-nowrap">Artist</TableHead>
              <TableHead className="w-px whitespace-nowrap">Status</TableHead>
              <TableHead className="hidden sm:table-cell w-px whitespace-nowrap">
                Started
              </TableHead>
              <TableHead className="hidden sm:table-cell w-px whitespace-nowrap">
                Finished
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sortedUpgrades.map((upgrade) => (
              <TableRow key={upgrade.id}>
                <TableCell className="max-w-0 w-full">
                  <Text
                    variant="sm"
                    className="truncate font-medium"
                    value={upgrade.track_name}
                  />
                  <Text
                    disableViewport
                    mono
                    muted
                    className="truncate"
                    value={upgrade.path}
                  />
                  {upgrade.status === "completed" &&
                    upgrade.restored_playlists > 0 && (
                      <Text
                        disableViewport
                        variant="sm"
                        muted
                        className="truncate"
                        value={`Restored to ${upgrade.restored_playlists} ${upgrade.restored_playlists === 1 ? "playlist" : "playlists"}`}
                      />
                    )}
                  {upgrade.status === "completed" && upgrade.error_message && (
                    <p
                      className="mt-1 text-xs text-amber-400/80 line-clamp-2"
                      title={upgrade.error_message}
                    >
                      {upgrade.error_message}
                    </p>
                  )}
                  {upgrade.status === "failed" && upgrade.error_message && (
                    <p
                      className="mt-1 text-xs text-red-400/80 line-clamp-2"
                      title={upgrade.error_message}
                    >
                      {upgrade.error_message}
                    </p>
                  )}
                </TableCell>
                <TableCell className="max-w-[10rem]">
                  <Text
                    className="text-muted-foreground truncate"
                    value={upgrade.artist_name}
                  />
                </TableCell>
                <TableCell className="w-px whitespace-nowrap">
                  <UpgradeStatusBadge status={upgrade.status} />
                </TableCell>
                <TableCell className="hidden sm:table-cell w-px whitespace-nowrap">
                  <Text muted value={formatDateTime(upgrade.started_at)} />
                </TableCell>
                <TableCell className="hidden sm:table-cell w-px whitespace-nowrap">
                  <Text muted value={formatDateTime(upgrade.finished_at)} />
                </TableCell>
              </TableRow>
            ))}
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
