import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Search } from "lucide-react";
import { useState } from "react";

interface IProps {
  placeholder: string;
  initialQuery: string;
  onSearch: (query: string) => void;
  flush?: boolean;
  children: React.ReactNode;
}

export const SourcePanel = ({
  placeholder,
  initialQuery,
  onSearch,
  flush = false,
  children,
}: IProps) => {
  const [term, setTerm] = useState(initialQuery);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <form
        className="flex shrink-0 gap-2 border-b border-border p-3"
        onSubmit={(event) => {
          event.preventDefault();
          onSearch(term.trim());
        }}
      >
        <Input
          value={term}
          onChange={(event) => setTerm(event.target.value)}
          placeholder={placeholder}
          aria-label={placeholder}
          className="h-8 text-sm"
        />
        <Button
          type="submit"
          size="sm"
          variant="secondary"
          className="h-8 gap-1.5"
        >
          <Search className="h-3.5 w-3.5" />
          Search
        </Button>
      </form>
      <div
        className={
          flush
            ? "flex min-h-0 flex-1 flex-col overflow-y-auto no-scrollbar"
            : "min-h-0 flex-1 overflow-y-auto p-3 no-scrollbar"
        }
      >
        {children}
      </div>
    </div>
  );
};

export const PanelMessage = ({ value }: { value: string }) => (
  <Text variant="sm" muted className="px-1 py-6 text-center" value={value} />
);
