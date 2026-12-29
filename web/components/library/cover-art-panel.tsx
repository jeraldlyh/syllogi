import {
  CoverArtCandidate,
  CoverArtQuery,
  useCoverArtCandidates,
} from "@/hooks/useLibrary";
import { api } from "@/lib/api";
import { useState } from "react";
import { toast } from "sonner";
import { candidateKey, CoverArtCompare } from "./cover-art-compare";

interface IProps {
  path: string;
  hasCoverArt: boolean;
  version: number;
  query: CoverArtQuery | null;
  onApplied: () => void;
  onRemoved: () => void;
}

export const CoverArtPanel = ({
  path,
  hasCoverArt,
  version,
  query,
  onApplied,
  onRemoved,
}: IProps) => {
  const [failed, setFailed] = useState<Set<string>>(() => new Set());
  const [isApplying, setIsApplying] = useState(false);
  const [isRemoving, setIsRemoving] = useState(false);
  const { data, isLoading, isError } = useCoverArtCandidates(query);

  const candidates = (data ?? []).filter(
    (candidate) => !failed.has(candidateKey(candidate)),
  );

  const apply = async (candidate: CoverArtCandidate): Promise<void> => {
    setIsApplying(true);

    try {
      const response = await api<{ path: string; has_cover_art: boolean }>({
        method: "PUT",
        service: "library",
        path: "cover-art",
        body: { path, url: candidate.url },
      });

      if (response.statusCode !== 200 || !response.data) {
        toast.error("Could not apply cover art", {
          description: response.error?.message || path,
        });
        return;
      }

      onApplied();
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

      onRemoved();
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

  const hideCandidate = (candidate: CoverArtCandidate): void => {
    setFailed((previous) => new Set(previous).add(candidateKey(candidate)));
  };

  return (
    <CoverArtCompare
      currentUrl={
        hasCoverArt
          ? `/api/library/cover-art?path=${encodeURIComponent(path)}&v=${version}`
          : null
      }
      candidates={candidates}
      hasQuery={query !== null}
      isLoading={isLoading}
      isError={Boolean(isError)}
      hasResults={Boolean(data?.length)}
      isApplying={isApplying}
      isRemoving={isRemoving}
      onApply={apply}
      onRemove={remove}
      onHideCandidate={hideCandidate}
    />
  );
};
