import { useEffect, useMemo, useState } from "react";
import { Link, useOutletContext, useParams, useSearchParams } from "react-router-dom";
import { Tree, type NodeRendererProps } from "react-arborist";
import { ArrowLeft, CheckCircle2, ChevronRight, FileText, Folder } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import { AgentLayout } from "@/routes/AgentLayout";
import type { AppContext } from "@/routes/AppLayout";

type Agent = {
  id: string;
  name: string;
  active_version_id: string | null;
  created_at: string;
  deleted_at: string | null;
};

type AgentVersion = {
  id: string;
  agent_id: string;
  source_snapshot_id: string | null;
  created_at: string;
  created_by_api_key_id: string | null;
  is_active: boolean;
  source_metadata: Record<string, unknown> | null;
  archive_sha256: string | null;
  size_bytes: number | null;
};

type VersionDetailResponse = {
  agent: Agent;
  version: AgentVersion;
  manifest: Record<string, unknown>;
  source_metadata: Record<string, unknown> | null;
};

type BundleEntry = {
  path: string;
  type: "file" | "directory";
  size_bytes: number | null;
};

type BundleTreeResponse = {
  version_id: string;
  files: BundleEntry[];
};

type BundleFileResponse = {
  path: string;
  content: string;
  encoding: "utf-8";
  size_bytes: number;
};

type FileTreeNode = {
  id: string;
  name: string;
  path: string;
  type: "file" | "directory";
  size_bytes: number | null;
  children?: FileTreeNode[];
};

export default function AgentVersionDetail() {
  const ctx = useOutletContext<AppContext>();
  const { agentId, versionId } = useParams<{ agentId: string; versionId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedPath = searchParams.get("path") ?? "";
  const [detail, setDetail] = useState<VersionDetailResponse | null>(null);
  const [tree, setTree] = useState<BundleTreeResponse | null>(null);
  const [file, setFile] = useState<BundleFileResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);

  useEffect(() => {
    if (!agentId || !versionId) return;
    let cancelled = false;
    setDetail(null);
    setTree(null);
    setFile(null);
    setError(null);
    setFileError(null);
    Promise.all([
      apiFetch<VersionDetailResponse>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/versions/${versionId}`
      ),
      apiFetch<BundleTreeResponse>(
        `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/versions/${versionId}/bundle`
      ),
    ])
      .then(([detailResp, treeResp]) => {
        if (cancelled) return;
        setDetail(detailResp);
        setTree(treeResp);
        const files = treeResp.files.filter((entry) => entry.type === "file");
        const defaultPath = files.find((entry) => entry.path === "dari.yml")?.path ?? files[0]?.path;
        if (!selectedPath && defaultPath) {
          setSearchParams({ path: defaultPath }, { replace: true });
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, agentId, versionId]);

  useEffect(() => {
    if (!agentId || !versionId || !selectedPath) return;
    let cancelled = false;
    setFile(null);
    setFileError(null);
    apiFetch<BundleFileResponse>(
      `/v1/organizations/${ctx.currentOrg.id}/agents/${agentId}/versions/${versionId}/bundle/file?path=${encodeURIComponent(selectedPath)}`
    )
      .then((resp) => {
        if (!cancelled) setFile(resp);
      })
      .catch((e) => {
        if (!cancelled) setFileError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [ctx.currentOrg.id, agentId, versionId, selectedPath]);

  const fileEntries = useMemo(
    () => tree?.files.filter((entry) => entry.type === "file") ?? [],
    [tree]
  );
  const treeData = useMemo(() => buildFileTree(tree?.files ?? []), [tree]);

  return (
    <AgentLayout activeTab="versions" agent={detail?.agent ?? null}>
      <Link
        to={`/agents/${agentId}/versions`}
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-4 w-4" />
        Versions
      </Link>

      {error && (
        <div className="mb-6 border border-destructive/50 bg-destructive/10 p-3 text-sm">
          {error}
        </div>
      )}

      {detail === null && !error ? (
        <div className="text-sm text-muted-foreground">loading…</div>
      ) : detail ? (
        <div className="space-y-5">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-lg text-foreground">{detail.version.id}</h2>
              {detail.version.is_active && (
                <span className="inline-flex items-center gap-1 border border-brand/40 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-brand">
                  <CheckCircle2 className="h-3 w-3" /> Active
                </span>
              )}
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <span>{formatDateTime(detail.version.created_at)}</span>
              {detail.version.source_snapshot_id && <span>snapshot {detail.version.source_snapshot_id}</span>}
              {detail.version.archive_sha256 && <span>sha {detail.version.archive_sha256.slice(0, 12)}</span>}
              {detail.version.size_bytes !== null && <span>{formatBytes(detail.version.size_bytes)}</span>}
            </div>
          </div>

          <div className="grid min-h-[520px] grid-cols-1 border border-border bg-card md:grid-cols-[320px_1fr]">
            <div className="border-b border-border md:border-b-0 md:border-r">
              <div className="border-b border-border px-3 py-2 text-xs uppercase tracking-widest text-muted-foreground">
                Source bundle
              </div>
              {tree === null ? (
                <div className="p-3 text-sm text-muted-foreground">loading files…</div>
              ) : fileEntries.length === 0 ? (
                <div className="p-3 text-sm text-muted-foreground">No files.</div>
              ) : (
                <div className="py-1">
                  <Tree<FileTreeNode>
                    data={treeData}
                    width="100%"
                    height={620}
                    rowHeight={28}
                    indent={16}
                    openByDefault={false}
                  >
                    {(props) => (
                      <FileTreeRow
                        {...props}
                        selectedPath={selectedPath}
                        onSelectFile={(path) => setSearchParams({ path })}
                      />
                    )}
                  </Tree>
                </div>
              )}
            </div>

            <div className="min-w-0">
              <div className="flex items-center justify-between gap-3 border-b border-border px-3 py-2">
                <code className="min-w-0 truncate font-mono text-xs text-foreground">
                  {selectedPath || "Select a file"}
                </code>
                {file && <span className="shrink-0 text-xs text-muted-foreground">{formatBytes(file.size_bytes)}</span>}
              </div>
              {fileError ? (
                <div className="m-3 border border-destructive/50 bg-destructive/10 p-3 text-sm">
                  {fileError}
                </div>
              ) : selectedPath && file === null ? (
                <div className="p-3 text-sm text-muted-foreground">loading file…</div>
              ) : file ? (
                <pre className="max-h-[620px] overflow-auto whitespace-pre-wrap break-words p-4 font-mono text-xs text-foreground">
                  {file.content}
                </pre>
              ) : (
                <div className="p-3 text-sm text-muted-foreground">Select a file.</div>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </AgentLayout>
  );
}

function FileTreeRow({
  node,
  style,
  selectedPath,
  onSelectFile,
}: NodeRendererProps<FileTreeNode> & {
  selectedPath: string;
  onSelectFile: (path: string) => void;
}) {
  const isDirectory = node.data.type === "directory";
  const selected = node.data.type === "file" && node.data.path === selectedPath;

  function handleClick() {
    if (isDirectory) {
      node.toggle();
      return;
    }
    onSelectFile(node.data.path);
  }

  return (
    <div style={style} className="px-1">
      <button
        type="button"
        onClick={handleClick}
        className={cn(
          "flex h-7 w-full min-w-0 items-center gap-1.5 px-2 text-left text-xs hover:bg-muted/40",
          selected && "bg-muted text-foreground",
          !selected && "text-muted-foreground"
        )}
      >
        {isDirectory ? (
          <ChevronRight
            className={cn(
              "h-3.5 w-3.5 shrink-0 transition-transform",
              node.isOpen && "rotate-90"
            )}
          />
        ) : (
          <span className="h-3.5 w-3.5 shrink-0" />
        )}
        {isDirectory ? (
          <Folder className="h-3.5 w-3.5 shrink-0" />
        ) : (
          <FileText className="h-3.5 w-3.5 shrink-0" />
        )}
        <span className="min-w-0 truncate font-mono">{node.data.name}</span>
      </button>
    </div>
  );
}

function buildFileTree(entries: BundleEntry[]): FileTreeNode[] {
  const roots = new Map<string, FileTreeNode>();

  function ensureDirectory(parts: string[]): FileTreeNode {
    let map = roots;
    let current: FileTreeNode | null = null;
    let currentPath = "";
    for (const part of parts) {
      currentPath = currentPath ? `${currentPath}/${part}` : part;
      let node = map.get(part);
      if (!node) {
        node = {
          id: currentPath,
          name: part,
          path: currentPath,
          type: "directory",
          size_bytes: null,
          children: [],
        };
        map.set(part, node);
      }
      current = node;
      node.children ??= [];
      map = mapFromChildren(node.children);
    }
    if (current === null) {
      throw new Error("Cannot create root directory node.");
    }
    return current;
  }

  for (const entry of entries) {
    const parts = entry.path.split("/").filter(Boolean);
    if (parts.length === 0) continue;
    if (entry.type === "directory") {
      ensureDirectory(parts);
      continue;
    }
    const fileName = parts[parts.length - 1];
    const parentParts = parts.slice(0, -1);
    const siblings = parentParts.length === 0 ? roots : mapFromChildren(ensureDirectory(parentParts).children ?? []);
    siblings.set(fileName, {
      id: entry.path,
      name: fileName,
      path: entry.path,
      type: "file",
      size_bytes: entry.size_bytes,
    });
  }

  return sortTree(Array.from(roots.values()));
}

function mapFromChildren(children: FileTreeNode[]): Map<string, FileTreeNode> {
  const map = new Map<string, FileTreeNode>();
  for (const child of children) {
    map.set(child.name, child);
  }
  return {
    get: map.get.bind(map),
    set(name: string, node: FileTreeNode) {
      const existingIndex = children.findIndex((child) => child.name === name);
      if (existingIndex === -1) {
        children.push(node);
      } else {
        children[existingIndex] = node;
      }
      map.set(name, node);
      return this;
    },
  } as Map<string, FileTreeNode>;
}

function sortTree(nodes: FileTreeNode[]): FileTreeNode[] {
  return nodes
    .map((node) => ({
      ...node,
      children: node.children ? sortTree(node.children) : undefined,
    }))
    .sort((a, b) => {
      if (a.type !== b.type) return a.type === "directory" ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}
