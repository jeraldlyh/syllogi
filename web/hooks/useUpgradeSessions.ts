import { fetcher } from "@/lib/api";
import { getSessionRefreshInterval } from "@/lib/utils";
import { ApiResponse } from "@/lib/types";
import useSWR from "swr";

export interface UpgradeSession {
  id: string;
  path: string;
  artist_name: string;
  track_name: string;
  album_name: string;
  status: "pending" | "downloading" | "completed" | "failed";
  started_at: string;
  finished_at: string | null;
  error_message: string | null;
  restored_playlists: number;
  created_at: string;
  updated_at: string;
}

export const UPGRADE_SESSIONS_KEY = "/library/upgrades";

export const useUpgradeSessions = () => {
  const { data, error, isLoading, mutate } = useSWR<
    ApiResponse<UpgradeSession[]>
  >(UPGRADE_SESSIONS_KEY, fetcher, {
    refreshInterval: (latestData) =>
      getSessionRefreshInterval(latestData, ["pending", "downloading"]),
    revalidateOnFocus: true,
  });

  return {
    data: data?.data,
    isLoading,
    isError: error,
    mutate,
  };
};
