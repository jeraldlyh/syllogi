import { TableSkeleton } from "@/components/common/table-skeleton";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  createSyncConfigMutation,
  deleteSyncConfigMutation,
  generateSyncMutation,
  SyncConfig,
  updateSyncConfigMutation,
  useSyncConfigs,
} from "@/hooks/useSync";
import { useMusicServerUsers } from "@/hooks/useUsers";
import { useMusicServerUserConfigs } from "@/hooks/useMusicServerUsers";
import { CRON_PRESETS, PROVIDERS } from "@/lib/types";
import { capitaliseFirstLetter, cn } from "@/lib/utils";
import { Info, Loader2, Pencil, Play, Plus, Trash2 } from "lucide-react";
import React, { useState } from "react";
import { toast } from "sonner";
import { useSWRConfig } from "swr";
import useSWRMutation from "swr/mutation";
import { Text } from "../common/text";
import { formatErrorMessage } from "@/lib/errors";

interface FormState {
  provider: (typeof PROVIDERS)[number]["value"];
  playlist_id: string;
  playlist_name: string;
  username: string;
  enable_sync: boolean;
  enable_download: boolean;
  is_public: boolean;
  cron_expression: string;
  cron_mode: "simple" | "custom";
}

interface FormErrors {
  playlist_id?: string;
  playlist_name?: string;
  username?: string;
  cron_expression?: string;
}

const DEFAULT_FORM: FormState = {
  provider: "spotify",
  playlist_id: "",
  playlist_name: "",
  username: "",
  enable_sync: true,
  enable_download: true,
  is_public: false,
  cron_expression: "0 * * * *",
  cron_mode: "simple",
};

export const SyncSettings = () => {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [errors, setErrors] = useState<FormErrors>({});
  const [playlistToSync, setPlaylistToSync] = useState<SyncConfig | null>(null);
  const [playlistToDelete, setPlaylistToDelete] = useState<SyncConfig | null>(
    null,
  );

  const { data: allUsers } = useMusicServerUsers();
  const { data: userConfigs } = useMusicServerUserConfigs();
  const users = allUsers?.filter((user) =>
    userConfigs?.some((config) => config.username === user.name),
  );
  const {
    data: playlists,
    isLoading,
    isError,
    mutate: fetchSyncConfigs,
  } = useSyncConfigs();
  const {
    trigger: createPlaylist,
    data: createPlaylistResponse,
    error: createPlaylistError,
    isMutating: isCreating,
  } = useSWRMutation("/sync", createSyncConfigMutation);
  const {
    trigger: updatePlaylist,
    data: updatePlaylistResponse,
    error: updatePlaylistError,
    isMutating: isUpdating,
  } = useSWRMutation("/sync", updateSyncConfigMutation);
  const {
    trigger: deletePlaylist,
    data: deletePlaylistResponse,
    error: deletePlaylistError,
    isMutating: isDeleting,
  } = useSWRMutation("/sync", deleteSyncConfigMutation);
  const { trigger: generateSync } = useSWRMutation(
    "/sync/generate",
    generateSyncMutation,
  );
  const { mutate: mutateSessionCache } = useSWRConfig();

  const handleAddPlaylist = () => {
    setEditingId(null);
    setForm(DEFAULT_FORM);
    setErrors({});
    setDialogOpen(true);
  };

  const handleEditPlaylist = (playlist: SyncConfig) => {
    const isPreset = CRON_PRESETS.some(
      (p) => p.value === playlist.cron_expression,
    );

    setEditingId(playlist.id);
    setForm({
      ...playlist,
      cron_mode: isPreset ? "simple" : "custom",
    });
    setErrors({});
    setDialogOpen(true);
  };

  const isFormError = (): boolean => {
    const newErrors: FormErrors = {};
    if (!form.playlist_id.trim()) newErrors.playlist_id = "Required";
    if (!form.playlist_name.trim()) newErrors.playlist_name = "Required";
    if (!form.username) newErrors.username = "Required";
    if (!form.cron_expression.trim()) {
      newErrors.cron_expression = "Required";
    }

    const parts = form.cron_expression.trim().split(/\s+/);
    if (parts.length !== 5) {
      newErrors.cron_expression =
        "Must have exactly 5 fields (min hour dom mon dow)";
    }
    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSavePlaylist = async (): Promise<void> => {
    if (!isFormError()) return;

    const { cron_mode, ...formData } = form;

    setDialogOpen(false);

    const toastId = toast.loading(
      editingId ? "Updating playlist…" : "Creating playlist…",
    );

    try {
      if (editingId) {
        await updatePlaylist({ id: editingId, ...formData });
        toast.success("Playlist updated", { id: toastId });
      } else {
        await createPlaylist(formData);
        toast.success("Playlist created", { id: toastId });
      }
      await fetchSyncConfigs();
    } catch (error) {
      toast.error(
        editingId ? "Failed to update playlist" : "Failed to create playlist",
        { id: toastId, description: formatErrorMessage(error) },
      );
    }
  };

  const handleSyncPlaylist = async (playlist: SyncConfig): Promise<void> => {
    setPlaylistToSync(null);
    const toastId = toast.loading("Starting sync...");

    try {
      await generateSync(playlist);
      toast.success("Sync started", {
        id: toastId,
        description: "Running sync for the playlist...",
      });
      await mutateSessionCache("/sync_session");
    } catch (error) {
      toast.error("Failed to start sync", {
        id: toastId,
        description: formatErrorMessage(error),
      });
    }
  };

  const handleDeletePlaylist = async (id: string): Promise<void> => {
    setPlaylistToDelete(null);
    await deletePlaylist(id);
    toast.success("Playlist deleted");
  };

  const renderErrorMessage = (
    message: string | undefined,
  ): React.JSX.Element | undefined => {
    if (!message) return undefined;

    return <Text value={message} className="text-red-400" />;
  };

  const renderPlaylists = (): React.JSX.Element => {
    if (isLoading) {
      return <TableSkeleton />;
    }

    if (!playlists || playlists.length === 0) {
      return (
        <Text
          variant="sm"
          muted
          className="py-6 text-center"
          value="No playlist yet. Add one to get started."
        />
      );
    }

    return (
      <div className="overflow-x-auto rounded-md border border-border max-h-96">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent text-xs text-muted-foreground">
              <TableHead>Source</TableHead>
              <TableHead>Playlist</TableHead>
              <TableHead className="hidden sm:table-cell">User</TableHead>
              <TableHead className="hidden md:table-cell">Schedule</TableHead>
              <TableHead>Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="overflow-y-auto">
            {playlists.map((playlist) => (
              <TableRow key={playlist.id}>
                <TableCell>
                  <Badge
                    variant="outline"
                    className={cn("text-xs font-medium", {
                      "border-green-500/30 text-green-400":
                        playlist.provider === "spotify",
                      "border-red-500/30 text-red-400":
                        playlist.provider === "youtube",
                    })}
                  >
                    {capitaliseFirstLetter(playlist.provider)}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Text value={playlist.playlist_name} />
                  <Text
                    value={playlist.playlist_id}
                    className="hidden lg:block mt-0.5"
                    mono
                    muted
                  />
                </TableCell>
                <TableCell className="hidden sm:table-cell">
                  <Text value={playlist.username} muted />
                </TableCell>
                <TableCell className="hidden sm:table-cell">
                  <Text
                    muted
                    noWrap
                    className={cn({
                      "line-through text-muted-foreground/50":
                        !playlist.enable_sync,
                    })}
                    value={
                      CRON_PRESETS.find(
                        (cron) => cron.value === playlist.cron_expression,
                      )?.label ?? playlist.cron_expression
                    }
                  />
                  <Text
                    disableViewport
                    muted
                    noWrap
                    className="mt-0.5 text-muted-foreground/60"
                    value={
                      playlist.enable_download
                        ? "Downloads on"
                        : "Downloads off"
                    }
                  />
                </TableCell>
                <TableCell>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7 text-muted-foreground hover:text-foreground"
                      onClick={() => setPlaylistToSync(playlist)}
                    >
                      <Play className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7 text-muted-foreground hover:text-foreground"
                      onClick={() => handleEditPlaylist(playlist)}
                    >
                      <Pencil className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7 text-muted-foreground hover:bg-destructive hover:text-destructive-foreground"
                      onClick={() => setPlaylistToDelete(playlist)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    );
  };
  return (
    <>
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="text-base font-medium text-foreground">
            Settings
          </CardTitle>
          <Button size="sm" onClick={handleAddPlaylist}>
            <Plus className="h-4 w-4" />
            Add
          </Button>
        </CardHeader>
        <CardContent>{renderPlaylists()}</CardContent>
      </Card>
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-md bg-card text-card-foreground">
          <DialogHeader>
            <DialogTitle className="text-foreground">
              {editingId ? "Edit Playlist" : "Add Playlist"}
            </DialogTitle>
          </DialogHeader>
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <Label className="text-xs text-muted-foreground">Provider</Label>
              <Select
                value={form.provider}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    provider: value as (typeof PROVIDERS)[number]["value"],
                  }))
                }
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select provider" />
                </SelectTrigger>
                <SelectContent>
                  {PROVIDERS.map((provider) => (
                    <SelectItem key={provider.value} value={provider.value}>
                      {provider.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label
                htmlFor="playlist_id"
                className="flex justify-between items-center"
              >
                <Text
                  muted
                  value={`${capitaliseFirstLetter(form.provider)} Playlist ID`}
                />
                {renderErrorMessage(errors.playlist_id)}
              </Label>
              <Input
                id="playlist_id"
                value={form.playlist_id}
                onChange={(e) =>
                  setForm((prev) => ({
                    ...prev,
                    playlist_id: e.target.value,
                  }))
                }
                placeholder={
                  form.provider === "spotify"
                    ? "e.g. 3cEYpjA9oz9GiPac4AsH4n"
                    : "e.g. PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
                }
                className="font-mono text-sm"
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label
                htmlFor="playlist_name"
                className="flex justify-between items-center"
              >
                <Text muted value="Playlist Name" />
                {renderErrorMessage(errors.playlist_name)}
              </Label>
              <Input
                id="playlist_name"
                value={form.playlist_name}
                onChange={(e) =>
                  setForm((prev) => ({
                    ...prev,
                    playlist_name: e.target.value,
                  }))
                }
                placeholder="e.g. Lo-Fi Beats"
                className="mt-1"
              />
            </div>
            <div className="flex flex-col gap-2">
              <Label
                htmlFor="username"
                className="flex justify-between items-center"
              >
                <Text muted value="Username" />
                {renderErrorMessage(errors.username)}
              </Label>
              <Select
                value={form.username}
                onValueChange={(val) =>
                  setForm((prev) => ({ ...prev, username: val }))
                }
                disabled={!users || users.length === 0}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select user" />
                </SelectTrigger>
                <SelectContent>
                  {users?.map((user) => (
                    <SelectItem key={user.id} value={user.name}>
                      {user.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label className="text-xs text-muted-foreground">
                Visibility
              </Label>
              <Select
                value={form.is_public ? "true" : "false"}
                onValueChange={(value) =>
                  setForm((prev) => ({ ...prev, is_public: value === "true" }))
                }
              >
                <SelectTrigger>
                  <SelectValue placeholder="Select visibility" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="false">Private</SelectItem>
                  <SelectItem value="true">Public</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              <Label className="flex justify-between items-center">
                <Text muted value="Schedule" />
                {renderErrorMessage(errors.cron_expression)}
              </Label>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setForm((prev) => ({
                      ...prev,
                      cron_mode: "simple",
                      cron_expression: CRON_PRESETS[0].value,
                    }))
                  }
                  className={cn(
                    "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                    {
                      "bg-primary text-primary-foreground":
                        form.cron_mode === "simple",
                      "bg-secondary text-secondary-foreground hover:bg-secondary/80":
                        form.cron_mode !== "simple",
                    },
                  )}
                >
                  Simple
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setForm((prev) => ({
                      ...prev,
                      cron_mode: "custom",
                    }))
                  }
                  className={cn(
                    "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                    {
                      "bg-primary text-primary-foreground":
                        form.cron_mode === "custom",
                      "bg-secondary text-secondary-foreground hover:bg-secondary/80":
                        form.cron_mode !== "custom",
                    },
                  )}
                >
                  Custom
                </button>
              </div>
              {form.cron_mode === "simple" ? (
                <Select
                  value={form.cron_expression}
                  onValueChange={(value) =>
                    setForm((prev) => ({ ...prev, cron_expression: value }))
                  }
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Select schedule" />
                  </SelectTrigger>
                  <SelectContent>
                    {CRON_PRESETS.map((preset) => (
                      <SelectItem key={preset.value} value={preset.value}>
                        <span className="font-mono">{preset.label}</span>
                        <span className="ml-2 text-sm font-mono text-muted-foreground">
                          {preset.value}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <div>
                  <Input
                    value={form.cron_expression}
                    onChange={(e) =>
                      setForm((prev) => ({
                        ...prev,
                        cron_expression: e.target.value,
                      }))
                    }
                    placeholder="*/15 * * * *"
                    className="font-mono text-sm"
                  />
                  <Text
                    muted
                    className="mt-1"
                    value="Use standard cron format. For example, '0 * * * *' to sync every hour."
                  />
                </div>
              )}
            </div>
            <div className="flex items-center gap-3">
              <Switch
                id="enable_sync"
                checked={form.enable_sync}
                onCheckedChange={(checked) =>
                  setForm((prev) => ({ ...prev, enable_sync: checked }))
                }
              />
              <Label htmlFor="enable_sync" className="text-sm text-foreground">
                Enable sync
              </Label>
            </div>
            <div className="flex items-center gap-3">
              <Switch
                id="enable_download"
                checked={form.enable_download}
                onCheckedChange={(checked) =>
                  setForm((prev) => ({ ...prev, enable_download: checked }))
                }
              />
              <Label
                htmlFor="enable_download"
                className="text-sm text-foreground"
              >
                Enable download
              </Label>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="text-muted-foreground cursor-help w-4 h-4 hover:bg-inherit hover:text-inherit"
                  >
                    <Info className="h-4 w-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="right" className="max-w-xs">
                  <Text
                    variant="sm"
                    value="When enabled, missing tracks are automatically downloaded via yt-dlp during sync and added to your music server library."
                  />
                </TooltipContent>
              </Tooltip>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={handleSavePlaylist}
              disabled={isCreating || isUpdating}
            >
              {(isCreating || isUpdating) && (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              )}
              {editingId ? "Update" : "Add"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <AlertDialog
        open={!!playlistToSync}
        onOpenChange={(open) => !open && setPlaylistToSync(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Start Playlist Sync</AlertDialogTitle>
            <AlertDialogDescription asChild>
              <div>
                <p>
                  Are you sure you want to start syncing&nbsp;
                  <span className="font-bold">
                    {playlistToSync?.playlist_name}
                  </span>
                  ?
                </p>
                <br />
                <Text
                  variant="sm"
                  value="This will fetch the latest tracks and sync them to your music server."
                />
              </div>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() =>
                playlistToSync && handleSyncPlaylist(playlistToSync)
              }
              disabled={playlistToSync?.enable_sync === false}
            >
              Start Sync
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={!!playlistToDelete}
        onOpenChange={(open) => !open && setPlaylistToDelete(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Playlist</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete this playlist? This action cannot
              be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() =>
                playlistToDelete && handleDeletePlaylist(playlistToDelete.id)
              }
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
};
