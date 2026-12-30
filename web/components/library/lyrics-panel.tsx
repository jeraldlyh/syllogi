import { useLyricsCandidates } from "@/hooks/useLibrary";
import { useState } from "react";
import { LyricsReader } from "./lyrics-reader";
import { PanelMessage, SourcePanel } from "./source-panel";

interface IProps {
  initialQuery: string;
  trackDuration: number;
  onApply: (lyrics: string) => void;
}

export const LyricsPanel = ({
  initialQuery,
  trackDuration,
  onApply,
}: IProps) => {
  const [query, setQuery] = useState(initialQuery);
  const { data, isLoading, isError } = useLyricsCandidates(query || null);
  const hasResults = !isLoading && !isError && Boolean(data?.length);

  const renderResults = (): React.JSX.Element => {
    if (isLoading) {
      return <PanelMessage value="Searching LRCLIB..." />;
    }

    if (isError) {
      return (
        <PanelMessage value="LRCLIB did not respond. Search again in a moment." />
      );
    }

    if (!data || data.length === 0) {
      return (
        <PanelMessage value="No lyrics match that search. LRCLIB matches best on the exact title." />
      );
    }

    const candidateKey = data.map((candidate) => candidate.id).join(",");

    return (
      <LyricsReader
        key={candidateKey}
        candidates={data}
        trackDuration={trackDuration}
        onApply={onApply}
      />
    );
  };

  return (
    <SourcePanel
      placeholder="Search LRCLIB by artist and title"
      initialQuery={initialQuery}
      onSearch={setQuery}
      flush={hasResults}
    >
      {renderResults()}
    </SourcePanel>
  );
};
