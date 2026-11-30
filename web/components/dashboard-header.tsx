import { Text } from "@/components/common/text";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import { LogOut } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";

import { useMe } from "@/hooks/useMe";
import { useSlskdHealth } from "@/hooks/useSlskdHealth";
import { cn } from "@/lib/utils";

export function DashboardHeader() {
  const navigate = useNavigate();
  const { data: currentUser } = useMe();
  const { data: slskdHealth } = useSlskdHealth();
  const [isLoggingOut, setIsLoggingOut] = useState(false);

  const handleLogout = async (): Promise<void> => {
    if (isLoggingOut) return;

    setIsLoggingOut(true);

    const toastId = toast.loading("Logging out...");

    try {
      const response = await api({
        method: "POST",
        service: "auth",
        path: "logout",
      });

      if (response.statusCode === 200 || response.statusCode === 401) {
        toast.success("Logged out", { id: toastId });
        navigate("/login", { replace: true });
        return;
      }

      toast.error("Logout failed", {
        description: response.error?.message || "An unknown error occurred",
        id: toastId,
      });
    } catch {
      toast.error("Logout failed", {
        description: "Unable to reach the server right now.",
        id: toastId,
      });
    } finally {
      setIsLoggingOut(false);
    }
  };

  return (
    <header className="flex gap-4 items-center justify-between">
      <div className="flex items-center gap-3">
        <div className="relative flex h-16 w-16 items-center justify-center rounded-full bg-purple-600/20">
          <img
            src="/icon.png"
            alt="syllogi logo"
            className="h-full w-full p-2.5 object-contain"
          />
        </div>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            syllogi
          </h1>
          {slskdHealth?.configured && (
            <Tooltip>
              <TooltipTrigger asChild>
                <div className="relative w-fit flex mt-1 items-center justify-center p-1">
                  <img
                    src="/slskd.svg"
                    alt="slskd"
                    width={18}
                    height={18}
                    className={cn(
                      "shrink-0 transition-all",
                      !slskdHealth.connected && "opacity-40 grayscale",
                    )}
                  />
                  <span
                    className={cn(
                      "absolute animate-pulse -bottom-0.5 -right-0.5 block h-2 w-2 rounded-full ring-2 ring-background",
                      slskdHealth.connected ? "bg-emerald-500" : "bg-red-500",
                    )}
                  />
                </div>
              </TooltipTrigger>
              <TooltipContent>
                {slskdHealth.connected
                  ? "slskd is connected"
                  : "slskd is not reachable"}
              </TooltipContent>
            </Tooltip>
          )}
        </div>
      </div>
      <div className="flex items-center gap-2 self-start md:self-auto">
        {currentUser?.username && (
          <Text
            variant="sm"
            muted
            className="font-medium border-b border-border"
            value={currentUser.username}
          />
        )}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={handleLogout}
              disabled={isLoggingOut}
              aria-label="Log out"
              className="text-muted-foreground hover:text-foreground hover:bg-destructive"
            >
              <LogOut
                className={cn({
                  "animate-spin": isLoggingOut,
                })}
              />
              <span className="sr-only">Logout</span>
            </Button>
          </TooltipTrigger>
          <TooltipContent>Log out</TooltipContent>
        </Tooltip>
      </div>
    </header>
  );
}
