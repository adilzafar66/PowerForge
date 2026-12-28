"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  Minus,
  PanelLeft,
  PanelRight,
  Plus,
  RotateCcw,
} from "lucide-react";

import { AppShell } from "@/components/app-shell";
import {
  ExtractionEvidencePanel,
  useViewerEvidence,
  type UpdateEvidenceRoute,
} from "@/components/extraction-evidence-panel";
import {
  docButtonClass,
  Overline,
  ProgressBar,
  StatusChip,
} from "@/components/documents-ui";
import { AsyncState } from "@/components/ui/async-state";
import { apiErrorOf } from "@/lib/api";
import {
  canMutate as canMutateDocuments,
  documentTypeLabel,
  getDocument,
  getPageArtifactUrl,
  listClassificationPages,
  listPages,
  retryProcessing,
  type DocumentPage,
  type PageArtifactType,
  type ProcessingSummary,
  type RevisionDocument,
} from "@/lib/documents";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StartExtractionDialog, type ExtractionLaunch } from "@/components/start-extraction-dialog";
import { pageRanges } from "@/lib/extraction-operations";
import { documentEvidenceImage } from "@/lib/unified-extraction";
import { evidenceArtifactUrl, extractionEligibility, getPinnedRunPageImage, type Region } from "@/lib/extraction";
import {
  getProject,
  getRevision,
  listRevisions,
  type Project,
  type Revision,
} from "@/lib/projects";
import { isRunning, jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import {
  documentViewerHref,
  revisionHref,
} from "@/lib/workspace-navigation";

const ZOOM_MIN = 0.3;
const ZOOM_MAX = 2.8;
const ZOOM_STEP = 0.15;
const FIT_MIN = 0.34;
const FIT_MAX = 1.8;
const DEFAULT_PAGE = { width: 850, height: 1100 };

type Zoom = number | "page" | "width";

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

/** Layout height of the shell top bar; unlike the scroll offset it does not change while scrolling. */
function useShellHeaderHeight() {
  const [height, setHeight] = useState(66);
  useEffect(() => {
    const main = document.getElementById("main-content");
    if (!main) return;
    const measure = () => setHeight(main.offsetTop);
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  return height;
}

export function DocumentViewerPage({
  initialProject,
  initialRevision,
  initialRevisions,
  documentId,
}: {
  initialProject: Project;
  initialRevision: Revision;
  initialRevisions: Revision[];
  documentId: string;
}) {
  const p = initialProject.id;
  const r = initialRevision.id;
  const pq = useQuery({
    queryKey: keys.project(p),
    queryFn: () => getProject(p),
    initialData: initialProject,
  });
  const rq = useQuery({
    queryKey: keys.revision(p, r),
    queryFn: () => getRevision(p, r),
    initialData: initialRevision,
  });
  const rs = useQuery({
    queryKey: keys.revisions(p),
    queryFn: () => listRevisions(p),
    initialData: initialRevisions,
  });
  const docQuery = useQuery({
    queryKey: [...keys.document(p, r, documentId), "record"],
    queryFn: () => getDocument(p, r, documentId),
    refetchInterval: (query) =>
      jobInterval(
        isRunning(query.state.data?.processing?.status) ||
          isRunning(query.state.data?.classification.attempt?.status),
        query.state.fetchFailureCount,
      ),
  });
  const project = pq.data;
  const revision = rq.data;
  const row = docQuery.data ?? null;
  const filename = row?.document.original_filename;
  const shellDocument = useMemo(
    () => (filename ? { id: documentId, name: filename } : undefined),
    [documentId, filename],
  );
  const headerHeight = useShellHeaderHeight();
  const documentsHref = revisionHref(p, r, r, "", "documents");
  const missing =
    !row && apiErrorOf(docQuery.error).status === 404 && !!docQuery.error;

  return (
    <AppShell
      project={project}
      revision={revision}
      revisions={rs.data}
      document={shellDocument}
    >
      <div
        className="flex min-h-[560px] w-full min-w-0 flex-col text-ink"
        style={{ height: `calc(100dvh - ${headerHeight}px)` }}
      >
        {row ? (
          <Suspense fallback={null}>
            <DocumentViewer
              key={`${p}:${revision.id}:${row.id}`}
              projectId={p}
              revision={revision}
              row={row}
              canMutate={!!project && canMutateDocuments({ project, revision })}
            />
          </Suspense>
        ) : missing ? (
          <ViewerNotice
            title="Document not found"
            className="m-auto"
            action={
              <Link href={documentsHref} className={docButtonClass()}>
                Back to documents
              </Link>
            }
          >
            This document is not part of revision {revision.identifier}.
          </ViewerNotice>
        ) : (
          <div className="px-[29px] py-6">
            <AsyncState
              pending={docQuery.isPending}
              error={docQuery.error}
              retry={docQuery.refetch}
            />
          </div>
        )}
      </div>
    </AppShell>
  );
}

function processingLabel(processing: ProcessingSummary | null): string {
  switch (processing?.status) {
    case "COMPLETED":
      return "Processed";
    case "RUNNING":
      return "Processing";
    case "PENDING":
      return "Waiting to process";
    case "FAILED":
      return "Processing failed";
    default:
      return "Not processed";
  }
}

function artifact(page: DocumentPage | null, type: PageArtifactType) {
  return page?.artifacts.find((item) => item.artifact_type === type) ?? null;
}

/** Page size in CSS pixels at 100%. The analysis image supplies the aspect ratio when present. */
function pageSize(page: DocumentPage | null) {
  if (!page) return DEFAULT_PAGE;
  const unit = page.source_unit === "POINTS" ? 4 / 3 : 1;
  let width = Number(page.source_width) * unit;
  let height = Number(page.source_height) * unit;
  if (!(width > 0 && height > 0)) return DEFAULT_PAGE;
  if (page.rotation_degrees % 180 !== 0) [width, height] = [height, width];
  const image = artifact(page, "ANALYSIS_IMAGE");
  if (image?.width_px && image.height_px) {
    height = (width * image.height_px) / image.width_px;
  }
  return { width, height };
}

export function DocumentViewer({
  projectId,
  revision,
  row,
  canMutate = revision.status !== "SUPERSEDED",
}: {
  projectId: string;
  revision: Revision;
  row: RevisionDocument;
  canMutate?: boolean;
}) {
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const revisionId = revision.id;
  const docKey = keys.document(projectId, revisionId, row.id);
  const requestedPage = Math.max(
    1,
    Number.parseInt(params.get("page") ?? "1", 10) || 1,
  );
  const scope = { projectId, revisionId, documentId: row.id };
  const browser = useViewerEvidence(scope, params, row.status === "INCLUDED");
  const [launch, setLaunch] = useState<ExtractionLaunch | null>(null);
  const selectedSource = browser.sources.data?.items.find((item) => item.page_number === requestedPage);
  const pageBindingId = selectedSource?.page_id;
  const selectedFragment = browser.binding?.page_number === requestedPage ? browser.pinned : null;
  const pinnedPage = useQuery({
    queryKey: [...browser.key, "pinned-image", browser.runId, pageBindingId],
    queryFn: ({ signal }) => getPinnedRunPageImage(scope, browser.runId!, pageBindingId!, signal),
    enabled: !!pageBindingId && !!browser.runId && !selectedFragment && row.status === "INCLUDED",
    staleTime: 0, gcTime: 0, refetchOnWindowFocus: false,
  });
  const boundImage = pinnedPage.data?.page_image.id === selectedSource?.page_image_id ? pinnedPage.data : null;
  const historical = !!browser.explicitRun && browser.explicitRun !== browser.latest;
  const unifiedPage = !!browser.documentResults.data?.selected_pages.includes(requestedPage);
  const unifiedImage = browser.unified && browser.runId && unifiedPage
    ? documentEvidenceImage(scope, browser.runId, requestedPage) : null;
  const pinnedRequired = browser.unified ? unifiedPage || historical || browser.documentResults.isPending
    : !!browser.runId && (!!selectedSource || historical || !!browser.candidateId);
  const pinned = selectedFragment ?? boundImage;
  const pinnedUrl = evidenceArtifactUrl(pinned?.page_image.url ?? null);
  const [loadedPinnedUrl, setLoadedPinnedUrl] = useState<string | null>(null);
  const pinnedRegions = useMemo(() => {
    if (selectedFragment?.localization === "VISUAL_REPORTED") return [evidenceRegionStyle(selectedFragment.region)].filter(Boolean);
    return [];
  }, [selectedFragment]);

  const processing = row.processing;
  const complete = processing?.status === "COMPLETED";

  const pagesQuery = useQuery({
    queryKey: [...docKey, "pages"],
    queryFn: () => listPages(projectId, revisionId, row.id),
    enabled: complete,
    retry: (count, error) => apiErrorOf(error).status !== 409 && count < 2,
  });
  const pages = complete ? (pagesQuery.data ?? null) : null;
  const page =
    pages?.find((item) => item.page_number === requestedPage) ??
    (pages && requestedPage > pages.length ? pages[pages.length - 1] : null) ??
    pages?.[0] ??
    null;
  const pageIndex = page && pages ? pages.indexOf(page) : -1;
  const pageCount = pages?.length ?? processing?.pages_total ?? null;

  const mixed =
    row.document_type === "MIXED_DOCUMENT" ||
    row.classification.suggestion?.predicted_type === "MIXED_DOCUMENT";
  const pageTypes = useQuery({
    queryKey: [...docKey, "classification-pages"],
    queryFn: () => listClassificationPages(projectId, revisionId, row.id),
    enabled: mixed && complete,
  });
  const pageType = page
    ? pageTypes.data?.find((item) => item.page_number === page.page_number)
        ?.predicted_type
    : undefined;

  const [thumbsOpen, setThumbsOpen] = useState(true);
  const [panelOpen, setPanelOpen] = useState(true);
  const [panelWidth, setPanelWidth] = useState(367);
  const [pageDraft, setPageDraft] = useState<string | null>(null);
  const [jumpError, setJumpError] = useState(false);
  const resize = useRef<{ x: number; width: number } | null>(null);
  const changeWidth = (width: number) => setPanelWidth(clamp(width, 300, 580));

  const [zoom, setZoom] = useState<Zoom>("page");
  const [canvas, setCanvas] = useState({ width: 0, height: 0 });
  const scrollRef = useRef<HTMLDivElement>(null);
  const baseSize = pageSize(page);
  const size = pinnedUrl && pinned && pinned.page_image_width > 0 && pinned.page_image_height > 0
    ? { width: baseSize.width, height: baseSize.width * pinned.page_image_height / pinned.page_image_width }
    : baseSize;
  const hasPageImage = !!(page || pinnedRequired);
  const fitPage = clamp(
    Math.min((canvas.width - 64) / size.width, (canvas.height - 56) / size.height),
    FIT_MIN,
    FIT_MAX,
  );
  const fitWidth = clamp((canvas.width - 70) / size.width, FIT_MIN, FIT_MAX);
  const scale = zoom === "page" ? fitPage : zoom === "width" ? fitWidth : zoom;

  const updateEvidenceRoute: UpdateEvidenceRoute = (patch, method = "push") => {
    const query = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(patch)) {
      if (value == null || (key === "page" && value === 1) || (key === "mode" && value === "document")) {
        query.delete(key);
      } else {
        query.set(key, String(value));
      }
    }
    const base = documentViewerHref(projectId, revisionId, row.id);
    // Viewer query parameters drive client-side browsing only. Retain the mounted
    // canvas and independent sidebar scroll when updating the browser history.
    const href = query.size ? `${base}?${query}` : base;
    if (method === "replace") window.history.replaceState(null, "", href);
    else window.history.pushState(null, "", href);
  };
  function go(next: { page: number }) {
    setPageDraft(null);
    setJumpError(false);
    updateEvidenceRoute({
      page: next.page,
      ...(browser.unified && { evidencePage: null, fragment: null }),
      ...(!browser.opened && params.get("pageScope") === "current" ? { groupCursor: null, memberCursor: null } : {}),
    }, "replace");
  }
  function jump() {
    if (pageDraft === null) return;
    const value = Number(pageDraft);
    if (!Number.isInteger(value) || value < 1 || value > (pageCount ?? 0)) {
      setJumpError(true);
      return;
    }
    go({ page: value });
  }
  function step(delta: number) {
    if (!pages || pageIndex < 0) return;
    const next = pages[pageIndex + delta];
    if (next) go({ page: next.page_number });
  }
  function zoomBy(direction: 1 | -1) {
    setZoom(
      clamp(
        Math.round((scale + direction * ZOOM_STEP) * 100) / 100,
        ZOOM_MIN,
        ZOOM_MAX,
      ),
    );
  }

  const keyHandler = useRef<(event: KeyboardEvent) => void>(() => {});
  keyHandler.current = (event) => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey)
      return;
    const target = event.target as HTMLElement | null;
    if (
      target?.closest?.(
        "input, textarea, select, [contenteditable='true'], [role='menu'], [role='listbox'], [role='dialog']",
      )
    )
      return;
    if (!hasPageImage) return;
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      zoomBy(1);
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      zoomBy(-1);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      step(1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      step(-1);
    }
  };
  useEffect(() => {
    const listener = (event: KeyboardEvent) => keyHandler.current(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setCanvas({ width, height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [hasPageImage]);

  const pageId = page?.id;
  useEffect(() => {
    scrollRef.current?.scrollTo?.({ top: 0, left: 0 });
  }, [pageId, requestedPage]);
  const activeRegion = useRef<HTMLDivElement>(null);
  const [locateRequest, setLocateRequest] = useState(0);
  useEffect(() => {
    if (!selectedFragment || !pinnedUrl || loadedPinnedUrl !== pinnedUrl) return;
    const region = activeRegion.current;
    const viewport = scrollRef.current;
    if (!region || !viewport) return;
    const box = region.getBoundingClientRect();
    const visible = viewport.getBoundingClientRect();
    const dx = box.left < visible.left || box.right > visible.right ? box.left - visible.left - 16 : 0;
    const dy = box.top < visible.top || box.bottom > visible.bottom ? box.top - visible.top - 16 : 0;
    if (dx || dy) viewport.scrollBy?.({ left: dx, top: dy });
  }, [selectedFragment, pinnedUrl, loadedPinnedUrl, locateRequest]);

  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(
    null,
  );
  const [panning, setPanning] = useState(false);
  function startPan(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    const element = event.currentTarget;
    drag.current = {
      x: event.clientX,
      y: event.clientY,
      left: element.scrollLeft,
      top: element.scrollTop,
    };
    element.setPointerCapture?.(event.pointerId);
    setPanning(true);
  }
  function movePan(event: ReactPointerEvent<HTMLDivElement>) {
    const start = drag.current;
    if (!start) return;
    event.currentTarget.scrollLeft = start.left - (event.clientX - start.x);
    event.currentTarget.scrollTop = start.top - (event.clientY - start.y);
  }
  function endPan() {
    drag.current = null;
    setPanning(false);
  }

  const [retryingProcessing, setRetryingProcessing] = useState(false);
  const [processingError, setProcessingError] = useState<string | null>(null);
  async function retry() {
    setRetryingProcessing(true);
    setProcessingError(null);
    try {
      await retryProcessing(projectId, revisionId, row.id);
      await queryClient.invalidateQueries({ queryKey: docKey });
    } catch (error) {
      setProcessingError(apiErrorOf(error).detail);
    } finally {
      setRetryingProcessing(false);
    }
  }

  const file = row.document;
  const title = row.document_number
    ? `${row.document_number} — ${file.original_filename}`
    : file.original_filename;
  const subtitle = [
    pageCount != null
      ? `${pageCount} ${pageCount === 1 ? "page" : "pages"}`
      : null,
    file.file_extension.replace(/^\./, "").toUpperCase(),
    processingLabel(processing),
  ]
    .filter(Boolean)
    .join(" · ");
  function extractionLabelForPage(number: number) {
    if (!browser.unified) return pageExtractionLabel(browser.sources.data?.items.find(
      (item) => item.page_number === number)?.extraction_state, !!browser.runId);
    const data = browser.documentResults.data;
    if (!data) return "Loading source status";
    if (data.plan?.manifest.units.some((unit) => unit.pages.includes(number))) return "Attribute source";
    return data.selected_pages.includes(number) ? "Recognition source" : "Outside recognition scope";
  }
  const pageState = extractionLabelForPage(requestedPage);
  const pageLabel = page && pageType ? `Page ${page.page_number} · ${documentTypeLabel(pageType)} · ${pageState}`
    : page ? `Page ${page.page_number} · ${pageState}` : null;

  return (
    <>
      <header className="shrink-0 border-b border-border bg-panel px-[29px] py-[19px] max-[1250px]:px-5 max-[1250px]:py-4 max-[800px]:p-[13px]">
        <div className="flex items-center justify-between gap-4 max-[1250px]:flex-col max-[1250px]:items-start max-[1250px]:gap-3">
          <div className="min-w-0">
            <h1 className="m-0 mb-[5px] text-[24px] leading-[1.2] font-bold tracking-[-0.65px] break-words max-[800px]:text-workspace-editor">
              {title}
            </h1>
            <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-workspace-caption leading-[1.4] text-muted">
              {subtitle}
              {row.status === "REMOVED" ? (
                <StatusChip tone="gray">Removed from revision</StatusChip>
              ) : null}
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-[9px] max-[1050px]:gap-1">
            <SegmentedControl label="Viewer sidebar" value={browser.history ? "history" : "equipment"}
              tabs={{ tabPrefix: "viewer-tab-", panelPrefix: "viewer-" }}
              options={[{ value: "equipment", label: "Equipment" }, { value: "history", label: "Run Logs" }]}
              onChange={(value) => {
                setPanelOpen(true);
                updateEvidenceRoute({ evidenceTab: value === "history" ? "history" : null });
              }} />
            <button
              type="button"
              disabled={!canMutate || row.status !== "INCLUDED" || !complete || !!browser.statuses.error ||
                extractionEligibility(browser.status) !== null}
              onClick={() => setLaunch({ documentIds: [row.id] })}
              className={cn(
                docButtonClass(),
                "max-[1050px]:px-[9px] max-[800px]:h-8",
              )}
            >
              Run extraction
            </button>
          </div>
        </div>
      </header>

      <div
        role="toolbar"
        aria-label="Page tools"
        className="flex h-[var(--pf-viewer-toolbar)] shrink-0 items-center justify-between gap-3 overflow-x-auto border-b border-border bg-panel px-5 max-[800px]:px-3"
      >
        <div className="flex items-center gap-1.5">
          <ToolButton
            label="Page thumbnails"
            pressed={thumbsOpen}
            onClick={() => setThumbsOpen((open) => !open)}
            className="max-[800px]:hidden"
          >
            <PanelLeft />
          </ToolButton>
          <span className="mx-1 h-[23px] w-px bg-border max-[800px]:hidden" />
          <ToolButton
            label="Previous page"
            disabled={pageIndex <= 0}
            onClick={() => step(-1)}
          >
            <ChevronLeft />
          </ToolButton>
          <form className="flex items-center gap-1 text-workspace-caption tabular-nums"
            onSubmit={(event) => { event.preventDefault(); jump(); }}>
            <input aria-label="Page number" aria-invalid={jumpError} value={pageDraft ?? page?.page_number ?? requestedPage}
              disabled={!pageCount} inputMode="numeric" className="h-7 w-9 rounded border border-border bg-panel text-center"
              onChange={(event) => { setPageDraft(event.target.value); setJumpError(false); }}
              onBlur={jump} />
            <span>/ {pageCount ?? "–"}</span>
            {jumpError && <span role="alert" className="text-danger">Enter 1–{pageCount}</span>}
          </form>
          <ToolButton
            label="Next page"
            disabled={!pages || pageIndex < 0 || pageIndex >= pages.length - 1}
            onClick={() => step(1)}
          >
            <ChevronRight />
          </ToolButton>
        </div>
        <div className="flex items-center gap-1.5">
          <ToolButton
            label="Zoom out"
            disabled={!page || scale <= ZOOM_MIN}
            onClick={() => zoomBy(-1)}
          >
            <Minus />
          </ToolButton>
          <span
            aria-label="Zoom level"
            className="min-w-[47px] text-center text-workspace-caption tabular-nums"
          >
            {page ? `${Math.round(scale * 100)}%` : "–"}
          </span>
          <ToolButton
            label="Zoom in"
            disabled={!page || scale >= ZOOM_MAX}
            onClick={() => zoomBy(1)}
          >
            <Plus />
          </ToolButton>
          <span className="mx-1 h-[23px] w-px bg-border max-[800px]:hidden" />
          <button
            type="button"
            aria-pressed={zoom === "page"}
            disabled={!page}
            onClick={() => setZoom("page")}
            className={cn(docButtonClass(), "max-[800px]:hidden")}
          >
            Fit page
          </button>
          <button
            type="button"
            aria-pressed={zoom === "width"}
            disabled={!page}
            onClick={() => setZoom("width")}
            className={cn(docButtonClass(), "max-[800px]:hidden")}
          >
            Fit width
          </button>
        </div>
        <div className="flex items-center gap-1.5">
          {pageLabel ? (
            <span title={pageLabel} className="inline-flex items-center gap-1.5 text-workspace-caption whitespace-nowrap max-[1050px]:hidden">
              <PageStatusDot state={pageState} />{pageState}
              <span className="sr-only">{pageLabel}</span>
            </span>
          ) : null}
          <ToolButton
            label="Toggle viewer sidebar"
            pressed={panelOpen}
            onClick={() => setPanelOpen((open) => !open)}
          >
            <PanelRight />
          </ToolButton>
        </div>
      </div>

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {pages && pages.length > 0 ? (
          <nav
            aria-label="Pages"
            className={cn(
              "w-[var(--pf-viewer-thumbs)] shrink-0 overflow-auto border-r border-border bg-panel px-[15px] pt-[17px] pb-5 max-[1250px]:w-[var(--pf-viewer-thumbs-compact)] max-[1250px]:px-[9px] max-[1250px]:py-[13px] max-[800px]:hidden",
              !thumbsOpen && "hidden",
            )}
          >
            <Overline as="h2" className="mb-3.5">
              Pages
            </Overline>
            <ol className="m-0 list-none p-0">
              {pages.map((item) => (
                <li key={item.id}>
                  <Thumbnail
                    projectId={projectId}
                    revisionId={revisionId}
                    documentId={row.id}
                    page={item}
                    active={item.id === page?.id}
                    extractionState={extractionLabelForPage(item.page_number)}
                    typeLabel={
                      pageTypes.data?.find(
                        (prediction) =>
                          prediction.page_number === item.page_number,
                      )?.predicted_type
                    }
                    onSelect={() => go({ page: item.page_number })}
                  />
                </li>
              ))}
            </ol>
          </nav>
        ) : null}

        <div className="relative flex min-w-0 flex-1 flex-col bg-[var(--pf-viewer-canvas)]">
          {hasPageImage ? (
            <>
              <div
                ref={scrollRef}
                data-testid="viewer-canvas"
                onPointerDown={startPan}
                onPointerMove={movePan}
                onPointerUp={endPan}
                onPointerCancel={endPan}
                className={cn(
                  "relative min-h-0 flex-1 cursor-grab overflow-auto",
                  panning && "cursor-grabbing select-none",
                )}
              >
                <div
                  className="relative mx-auto mt-7 mb-[70px] transition-[width,height] duration-100 motion-reduce:transition-none"
                  style={{
                    width: Math.round(size.width * scale),
                    height: Math.round(size.height * scale),
                  }}
                >
                  {unifiedImage ? (
                    <PinnedPageImage key={unifiedImage} url={unifiedImage} pageNumber={requestedPage}
                      regions={[]} onLoad={() => {}} onFailure={() => {}} refresh={() => void browser.documentResults.refetch()}
                      regionRef={activeRegion} />
                  ) : pinnedUrl && pinned ? (
                    <PinnedPageImage
                      key={pinned.page_image.id}
                      url={pinnedUrl}
                      pageNumber={requestedPage}
                      regions={pinnedRegions}
                      onLoad={() => setLoadedPinnedUrl(pinnedUrl)}
                      onFailure={() => setLoadedPinnedUrl(null)}
                      refresh={selectedFragment ? browser.refresh : () => void pinnedPage.refetch()}
                      regionRef={activeRegion}
                    />
                  ) : pinnedRequired ? (
                    <div className="flex size-full flex-col items-center justify-center gap-2 bg-panel p-4 text-center text-workspace-caption text-muted">
                      {browser.loading || pinnedPage.isFetching ? <p role="status">Loading pinned source page…</p> : (
                        <>
                          <p role="status">{!selectedSource && historical && browser.sources.isSuccess
                            ? "This page was not selected for the historical run." : "The pinned source page is unavailable."}</p>
                          {selectedSource && <button type="button" className={docButtonClass("tiny")}
                            onClick={selectedFragment ? browser.refresh : () => void pinnedPage.refetch()}>Retry source image</button>}
                        </>
                      )}
                    </div>
                  ) : page ? (
                    <PageImage
                      key={page.id}
                      projectId={projectId}
                      revisionId={revisionId}
                      documentId={row.id}
                      page={page}
                    />
                  ) : null}
                </div>
              </div>
              <p className="pointer-events-none absolute bottom-[15px] left-[18px] m-0 rounded-[var(--pf-radius-control)] border border-border bg-white/95 px-3 py-2 text-workspace-caption text-muted max-[800px]:hidden">
                Drag to pan · Scroll to navigate
              </p>
            </>
          ) : (
            <div className="flex min-h-0 flex-1 overflow-auto p-6">
              <CanvasState
                row={row}
                complete={complete}
                pagesQuery={pagesQuery}
                retrying={retryingProcessing}
                error={processingError}
                onRetry={() => void retry()}
              />
            </div>
          )}
        </div>

        <aside aria-label="Extraction sidebar"
          style={{ width: `min(${panelWidth}px, var(--viewer-sidebar-limit, 46vw))` }}
          className={cn("relative flex shrink-0 flex-col border-l border-border bg-panel max-[800px]:absolute max-[800px]:inset-y-0 max-[800px]:right-0 max-[800px]:z-[3] max-[800px]:[--viewer-sidebar-limit:calc(100%-25px)]",
            !panelOpen && "hidden")}>
          <div role="separator" aria-label="Resize evidence sidebar" aria-orientation="vertical"
            aria-valuemin={300} aria-valuemax={580} aria-valuenow={panelWidth} tabIndex={0}
            className="absolute -left-1 inset-y-0 z-[4] w-2 cursor-ew-resize touch-none focus-visible:bg-accent/40 max-[800px]:hidden"
            onPointerDown={(event) => {
              resize.current = { x: event.clientX, width: panelWidth };
              event.currentTarget.setPointerCapture(event.pointerId);
            }}
            onPointerMove={(event) => { if (resize.current) changeWidth(resize.current.width + resize.current.x - event.clientX); }}
            onLostPointerCapture={() => { resize.current = null; }}
            onKeyDown={(event) => {
              const next = event.key === "ArrowLeft" ? panelWidth + 20 : event.key === "ArrowRight" ? panelWidth - 20
                : event.key === "Home" ? 300 : event.key === "End" ? 580 : null;
              if (next !== null) { event.preventDefault(); changeWidth(next); }
            }} />
          {row.status === "REMOVED" ? (
            <p className="p-4 text-workspace-caption text-muted">This document has been removed from the revision. Extraction evidence is unavailable.</p>
          ) : (
            <ExtractionEvidencePanel scope={scope} params={params} browser={browser} update={updateEvidenceRoute}
              page={requestedPage} highlighted={!!(pinnedRegions.length && pinnedUrl && loadedPinnedUrl === pinnedUrl)}
              onLocate={() => setLocateRequest((request) => request + 1)}
              canMutate={canMutate && browser.status?.ineligible_reason !== "READ_ONLY"}
              onReextract={(run, forceOcrPages) => setLaunch({
                documentIds: [row.id], mode: "reextract", initialPages: pageRanges(run.selected_pages),
                sourceVersion: run.processing_run_id, forceOcrPages,
              })} />
          )}
        </aside>
      </div>
      {launch && <StartExtractionDialog scope={scope} launch={launch} onClose={() => setLaunch(null)}
        onStarted={() => {
          setLaunch(null);
          setPanelOpen(true);
          updateEvidenceRoute({ evidenceTab: "history" });
          void queryClient.invalidateQueries({ queryKey: keys.extraction(projectId, revisionId) });
        }} />}
    </>
  );
}

function ToolButton({
  label,
  pressed,
  disabled,
  onClick,
  className,
  children,
}: {
  label: string;
  pressed?: boolean;
  disabled?: boolean;
  onClick: () => void;
  className?: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "inline-flex size-[33px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] border-0 bg-transparent text-muted transition-colors hover:bg-selection hover:text-accent focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-[rgba(36,85,122,0.24)] disabled:pointer-events-none disabled:opacity-40 [&>svg]:size-[17px]",
        pressed && "bg-selection text-accent",
        className,
      )}
    >
      {children}
    </button>
  );
}

/** Signed artifact URL that is requested again once when the image fails, since the URL may have expired. */
function useArtifactUrl(
  projectId: string,
  revisionId: string,
  documentId: string,
  page: DocumentPage,
  type: PageArtifactType,
  enabled: boolean,
) {
  const query = useQuery({
    queryKey: [...keys.document(projectId, revisionId, documentId), "artifact", page.id, type],
    queryFn: () =>
      getPageArtifactUrl(projectId, revisionId, documentId, page.id, type),
    enabled,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const [failures, setFailures] = useState(0);
  function onError() {
    setFailures((count) => count + 1);
    if (failures === 0) void query.refetch();
  }
  function retry() {
    setFailures(0);
    void query.refetch();
  }
  return {
    url: query.data?.url ?? null,
    attempt: failures,
    pending: enabled && query.isPending,
    error: query.error ?? (failures > 1 ? new Error("expired") : null),
    onError,
    retry,
  };
}

function PageImage({
  projectId,
  revisionId,
  documentId,
  page,
}: {
  projectId: string;
  revisionId: string;
  documentId: string;
  page: DocumentPage;
}) {
  const available = artifact(page, "ANALYSIS_IMAGE") !== null;
  const image = useArtifactUrl(
    projectId,
    revisionId,
    documentId,
    page,
    "ANALYSIS_IMAGE",
    available,
  );
  return (
    <div className="absolute inset-0 overflow-hidden bg-white shadow-[var(--pf-shadow-viewer-page)]">
      {image.url && !image.error ? (
        // Signed artifact URLs are short-lived and must not be optimized or cached.
        // eslint-disable-next-line @next/next/no-img-element
        <img
          key={image.attempt}
          src={image.url}
          alt={`Page ${page.page_number}`}
          draggable={false}
          onError={image.onError}
          className="pointer-events-none block size-full select-none"
        />
      ) : (
        <div className="flex size-full flex-col items-center justify-center gap-3 p-6 text-center text-workspace-caption text-muted">
          {!available ? (
            <p className="m-0">No page image was produced for this page.</p>
          ) : image.error ? (
            <>
              <p role="alert" className="m-0">
                The page image could not be loaded.
              </p>
              <button
                type="button"
                className={docButtonClass("tiny")}
                onClick={image.retry}
              >
                <RotateCcw aria-hidden />
                Try again
              </button>
            </>
          ) : (
            <p role="status" className="m-0">
              Loading page {page.page_number}…
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function pageExtractionLabel(state: string | undefined, hasRun: boolean) {
  switch (state) {
    case "EXTRACTED": return "Extracted";
    case "NO_EQUIPMENT": return "No equipment";
    case "FAILED": return "Failed";
    case "CANCELLED": return "Cancelled";
    case "NOT_COMPLETED": return "Not completed";
    default: return hasRun ? "Not selected" : "Not extracted";
  }
}

function PageStatusDot({ state }: { state: string }) {
  return <span aria-hidden className={cn("inline-block size-1.5 shrink-0 rounded-full bg-border",
    (state === "Extracted" || state === "No equipment") && "bg-positive",
    state === "Failed" && "bg-danger", state === "Not completed" && "bg-warning")} />;
}

function Thumbnail({
  projectId,
  revisionId,
  documentId,
  page,
  active,
  extractionState,
  typeLabel,
  onSelect,
}: {
  projectId: string;
  revisionId: string;
  documentId: string;
  page: DocumentPage;
  active: boolean;
  extractionState?: string;
  typeLabel?: RevisionDocument["document_type"];
  onSelect: () => void;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const [visible, setVisible] = useState(
    () => typeof IntersectionObserver === "undefined",
  );
  useEffect(() => {
    const element = ref.current;
    if (visible || !element) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [visible]);
  const available = artifact(page, "THUMBNAIL") !== null;
  const thumb = useArtifactUrl(
    projectId,
    revisionId,
    documentId,
    page,
    "THUMBNAIL",
    visible && available,
  );
  const caption = typeLabel
    ? `${page.page_number} · ${documentTypeLabel(typeLabel)}`
    : String(page.page_number);
  return (
    <button
      ref={ref}
      type="button"
      aria-label={`Page ${page.page_number}`}
      aria-current={active ? "page" : undefined}
      onClick={onSelect}
      className={cn(
        "mb-2.5 flex w-full cursor-pointer flex-col items-center gap-[7px] rounded-[var(--pf-radius-control)] border border-transparent bg-transparent p-[7px] hover:bg-soft focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-[rgba(36,85,122,0.24)]",
        active &&
          "border-[var(--pf-viewer-thumb-active)] bg-selection hover:bg-selection",
      )}
    >
      <span className="flex h-[122px] w-[88px] items-center justify-center overflow-hidden border border-[#dce3e9] bg-white shadow-[0_1px_3px_rgba(24,38,56,0.09)] max-[1250px]:h-[100px] max-[1250px]:w-[72px]">
        {thumb.url && !thumb.error ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={thumb.attempt}
            src={thumb.url}
            alt=""
            draggable={false}
            onError={thumb.onError}
            className="size-full object-contain"
          />
        ) : (
          <FileText aria-hidden className="size-5 text-[#a3b1bd]" />
        )}
      </span>
      <span className="max-w-full whitespace-normal text-center text-workspace-overline font-semibold text-muted [overflow-wrap:anywhere]">
        {caption}
      </span>
      {extractionState && <span className="flex max-w-full items-start justify-center gap-1 text-center text-workspace-caption font-semibold text-muted">
        <span className="mt-[0.15em] shrink-0"><PageStatusDot state={extractionState} /></span>
        <span className="min-w-0 whitespace-normal [overflow-wrap:anywhere]">{extractionState}</span>
      </span>}
    </button>
  );
}

function CanvasState({
  row,
  complete,
  pagesQuery,
  retrying,
  error,
  onRetry,
}: {
  row: RevisionDocument;
  complete: boolean;
  pagesQuery: { isPending: boolean; error: unknown; data?: DocumentPage[]; refetch: () => unknown };
  retrying: boolean;
  error: string | null;
  onRetry: () => void;
}) {
  const processing = row.processing;
  const retryAction = (
    <button
      type="button"
      disabled={retrying}
      onClick={onRetry}
      className={docButtonClass("primary")}
    >
      <RotateCcw aria-hidden />
      {retrying ? "Retrying…" : "Retry processing"}
    </button>
  );
  if (complete) {
    const pagesError = pagesQuery.error;
    if (pagesError) {
      const notReady = apiErrorOf(pagesError).status === 409;
      return (
        <ViewerNotice
          title={notReady ? "Pages are not ready yet" : "Pages could not be loaded"}
          action={
            <button
              type="button"
              className={docButtonClass()}
              onClick={() => void pagesQuery.refetch()}
            >
              <RotateCcw aria-hidden />
              Try again
            </button>
          }
        >
          {apiErrorOf(pagesError).detail}
        </ViewerNotice>
      );
    }
    if (pagesQuery.isPending) {
      return (
        <ViewerNotice title="Loading pages…" role="status">
          Page images load from the processed document.
        </ViewerNotice>
      );
    }
    return (
      <ViewerNotice title="No pages">
        Processing finished without producing any pages.
      </ViewerNotice>
    );
  }
  if (processing?.status === "RUNNING") {
    const total = processing.pages_total;
    return (
      <ViewerNotice title="Pages are still processing" role="status">
        {total
          ? `${processing.pages_processed} of ${total} pages processed. The viewer updates when processing finishes.`
          : "The viewer updates when processing finishes."}
        {total ? (
          <ProgressBar
            value={(processing.pages_processed / total) * 100}
            label="Processing progress"
            className="mx-auto mt-3"
          />
        ) : null}
      </ViewerNotice>
    );
  }
  if (processing?.status === "PENDING") {
    return (
      <ViewerNotice title="Waiting to start processing" role="status">
        Pages appear here once processing finishes.
      </ViewerNotice>
    );
  }
  if (processing?.status === "FAILED") {
    return (
      <ViewerNotice title="Processing failed" action={retryAction}>
        {processing.error_message ?? "The document could not be processed."}
        {error ? (
          <span role="alert" className="mt-2 block text-danger">
            {error}
          </span>
        ) : null}
      </ViewerNotice>
    );
  }
  return (
    <ViewerNotice title="Not processed">
      Page images are created when the document is processed.
    </ViewerNotice>
  );
}

function ViewerNotice({
  title,
  children,
  action,
  role,
  className,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
  role?: "status";
  className?: string;
}) {
  return (
    <div
      role={role}
      className={cn(
        "m-auto w-full max-w-[420px] rounded-[var(--pf-radius-lg)] border border-border bg-panel px-6 py-7 text-center",
        className,
      )}
    >
      <span className="mx-auto mb-3.5 flex size-11 items-center justify-center rounded-[11px] border border-[var(--pf-documents-file-border)] bg-[var(--pf-documents-file-surface)] text-accent">
        <FileText aria-hidden className="size-5" />
      </span>
      <h2 className="m-0 text-workspace-section font-semibold">{title}</h2>
      <div className="m-0 mt-1.5 text-workspace-caption leading-[1.55] text-muted">
        {children}
      </div>
      {action ? <div className="mt-4 flex justify-center">{action}</div> : null}
    </div>
  );
}

function evidenceRegionStyle(region: Region) {
  const x = Number(region.x);
  const y = Number(region.y);
  const width = Number(region.width);
  const height = Number(region.height);
  if (![x, y, width, height].every(Number.isFinite) || x < 0 || y < 0 ||
      width <= 0 || height <= 0 || x + width > 1.000001 || y + height > 1.000001) return null;
  return {
    left: `${x * 100}%`,
    top: `${y * 100}%`,
    width: `${width * 100}%`,
    height: `${height * 100}%`,
  };
}

function PinnedPageImage({
  url, pageNumber, regions, onLoad, onFailure, refresh, regionRef,
}: {
  url: string;
  pageNumber: number;
  regions: ReturnType<typeof evidenceRegionStyle>[];
  onLoad: () => void;
  onFailure: () => void;
  refresh: () => void;
  regionRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [attempt, setAttempt] = useState(0);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const [retried, setRetried] = useState(false);
  function retry() {
    setFailedUrl(null);
    setAttempt((value) => value + 1);
    refresh();
  }
  return (
    <div className="absolute inset-0 overflow-hidden bg-white shadow-[var(--pf-shadow-viewer-page)]">
      {failedUrl === url ? (
        <div className="flex size-full flex-col items-center justify-center gap-2 p-4 text-center text-workspace-caption text-muted">
          <p role="alert" className="m-0">The pinned source page could not be loaded.</p>
          <button type="button" className={docButtonClass("tiny")} onClick={retry}>Retry source image</button>
        </div>
      ) : (
        <>
          {/* Signed historical images use the same upright canvas as Document mode. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            key={attempt}
            src={url}
            alt={`Pinned source page ${pageNumber}`}
            draggable={false}
            onLoad={() => { setLoadedUrl(url); onLoad(); }}
            onError={() => {
              setLoadedUrl(null);
              onFailure();
              if (!retried) {
                setRetried(true);
                retry();
              } else {
                setFailedUrl(url);
              }
            }}
            className="pointer-events-none block size-full select-none"
          />
          {loadedUrl === url && regions.map((region, index) => region && (
            <div key={index} ref={index === 0 ? regionRef : undefined}
              aria-label="Approximate visual region"
              role="img"
              className="pointer-events-none absolute rounded-[2px] border-2 border-dashed border-sky-700 bg-sky-300/20"
              style={region}
            />
          ))}
        </>
      )}
    </div>
  );
}
