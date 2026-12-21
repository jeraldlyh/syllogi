import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

interface ITableSkeletonProps {
  rows?: number;
  className?: string;
}

export const TableSkeleton = ({
  rows = 5,
  className,
}: ITableSkeletonProps) => {
  return (
    <div
      role="status"
      aria-label="Loading"
      className="flex flex-col gap-2 py-2"
    >
      {Array.from({ length: rows }, (_, row) => (
        <Skeleton key={row} className={cn("h-12 w-full", className)} />
      ))}
    </div>
  );
};
