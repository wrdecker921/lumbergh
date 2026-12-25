import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react'
import hljs from 'highlight.js'
import hljsDarkUrl from 'highlight.js/styles/github-dark.css?url'
import hljsLightUrl from 'highlight.js/styles/github.css?url'
import MarkdownPreview from '@uiw/react-markdown-preview'
import mermaid from 'mermaid'
import CsvViewer from './CsvViewer'
import ResizablePanes from './ResizablePanes'
import {
  ChevronDown,
  ChevronRight,
  Folder,
  FileText,
  RefreshCw,
  PanelLeftClose,
  Play,
} from 'lucide-react'
import { getApiBase } from '../config'
import { ancestorDirs, readLastFile, writeLastFile } from '../utils/lastFile'
import { copyText, largeCopyWarning } from '../utils/copyText'
import { SHOWN_CONTROLS } from '../utils/uiTrim'
import { isTouchDevice } from '../utils/touchDevice'
import {
  AUTO_HIGHLIGHT_MAX_CHARS,
  escapeHtml,
  formatSize,
  isLargeFile,
  needsPlainPreview,
} from '../utils/largeFile'
import { useVirtualizer } from '@tanstack/react-virtual'
import { useTheme } from '../hooks/useTheme'
import { useIsDesktop } from '../hooks/useMediaQuery'

// Initialize mermaid
mermaid.initialize({
  startOnLoad: false,
  theme: 'dark',
  securityLevel: 'loose',
})

// Extract text content from React children (can be string, array, or nested)
function getTextContent(children: React.ReactNode): string {
  if (typeof children === 'string') return children
  if (typeof children === 'number') return String(children)
  if (!children) return ''
  if (Array.isArray(children)) {
    return children.map(getTextContent).join('')
  }
  if (React.isValidElement(children)) {
    const props = children.props as { children?: React.ReactNode }
    if (props.children) {
      return getTextContent(props.children)
    }
  }
  return ''
}

// Mermaid diagram component
function MermaidDiagram({ code }: { code: string }) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (ref.current && code) {
      const id = `mermaid-${Math.random().toString(36).substr(2, 9)}`
      mermaid
        .render(id, code)
        .then(({ svg }) => {
          if (ref.current) {
            ref.current.innerHTML = svg
          }
        })
        .catch((err) => {
          if (ref.current) {
            ref.current.innerHTML = `<pre class="text-danger p-4">Mermaid error: ${err.message}</pre>`
          }
        })
    }
  }, [code])

  return <div ref={ref} className="flex justify-center my-4 overflow-auto" />
}

// Custom code component that renders mermaid diagrams
function Code({ children, className }: { children?: React.ReactNode; className?: string }) {
  // Check for mermaid in className (could be "language-mermaid" or contain it)
  const isMermaid = className?.includes('language-mermaid') || className === 'mermaid'

  if (isMermaid) {
    const codeContent = getTextContent(children)
    return <MermaidDiagram code={codeContent} />
  }

  return <code className={className}>{children}</code>
}

// Memoized code block so parent re-renders (e.g. selection state) don't recreate DOM nodes
const HighlightedCode = React.memo(function HighlightedCode({
  content,
  language,
  getHighlightedCode,
}: {
  content: string
  language: string
  getHighlightedCode: (content: string, language: string) => string
}) {
  const html = useMemo(
    () => getHighlightedCode(content, language),
    [content, language, getHighlightedCode]
  )
  return <code className="hljs" dangerouslySetInnerHTML={{ __html: html }} />
})

interface FileEntry {
  path: string
  type: 'file' | 'directory'
  size: number | null
}

interface FileContent {
  content: string
  language: string
  path: string
}

const IMAGE_EXTENSIONS = new Set([
  '.png',
  '.jpg',
  '.jpeg',
  '.gif',
  '.svg',
  '.webp',
  '.ico',
  '.bmp',
  '.avif',
])

function isImagePath(path: string): boolean {
  const ext = path.slice(path.lastIndexOf('.')).toLowerCase()
  return IMAGE_EXTENSIONS.has(ext)
}

// Resolve the backend's extension hint (e.g. 'py', 'feature') to a friendly
// label via highlight.js's alias table; fall back to the raw hint.
function languageLabel(hint: string): string {
  return hljs.getLanguage(hint)?.name ?? hint
}

function isCsvPath(path: string): boolean {
  const ext = path.slice(path.lastIndexOf('.')).toLowerCase()
  return ext === '.csv' || ext === '.tsv'
}

function csvDelimiter(path: string): string {
  return path.toLowerCase().endsWith('.tsv') ? '\t' : ''
}

function FileContentBody({
  selectedFile,
  sessionName,
  showMarkdownPreview,
  showCsvPreview,
  theme,
  contentRef,
  getHighlightedCode,
}: {
  selectedFile: FileContent
  sessionName?: string
  showMarkdownPreview: boolean
  showCsvPreview: boolean
  theme: 'dark' | 'light'
  contentRef: React.RefObject<HTMLPreElement | null>
  getHighlightedCode: (content: string, language: string) => string
}) {
  if (isImagePath(selectedFile.path)) {
    return (
      <div className="flex-1 overflow-auto flex items-center justify-center p-4 bg-[repeating-conic-gradient(#80808018_0%_25%,transparent_0%_50%)] bg-[length:20px_20px]">
        <img
          src={`${getApiBase()}${sessionName ? `/sessions/${sessionName}/files/${selectedFile.path}` : `/files/${selectedFile.path}`}?raw=1`}
          alt={selectedFile.path}
          crossOrigin="anonymous"
          className="max-w-full max-h-full object-contain"
        />
      </div>
    )
  }

  if (needsPlainPreview(selectedFile.content)) {
    return <PlainLargePreview content={selectedFile.content} />
  }

  if (isCsvPath(selectedFile.path) && showCsvPreview) {
    return <CsvViewer content={selectedFile.content} delimiter={csvDelimiter(selectedFile.path)} />
  }

  if (showMarkdownPreview && selectedFile.path.endsWith('.md')) {
    return (
      <div className="flex-1 overflow-auto p-4 md:p-8">
        <div className="max-w-4xl mx-auto">
          <MarkdownPreview
            source={selectedFile.content}
            style={{
              backgroundColor: 'transparent',
              color: theme === 'dark' ? '#e5e7eb' : '#073642',
            }}
            wrapperElement={{
              'data-color-mode': theme,
            }}
            components={{
              code: Code,
            }}
          />
        </div>
      </div>
    )
  }

  return (
    <pre className="flex-1 p-4 overflow-auto text-sm font-mono" ref={contentRef}>
      <HighlightedCode
        content={selectedFile.content}
        language={selectedFile.language}
        getHighlightedCode={getHighlightedCode}
      />
    </pre>
  )
}

const PLAIN_ROW_HEIGHT = 20

/** A large file as plain text, drawing only the rows on screen: highlighting or
 * rendering the whole body is what crashed the tab. Every line is reachable by
 * scrolling, and Copy still takes the whole file. */
function PlainLargePreview({ content }: { content: string }) {
  const lines = useMemo(() => content.split('\n'), [content])
  const scrollRef = useRef<HTMLDivElement>(null)
  // Same as CsvViewer: TanStack Virtual's functions can't be memoized by the compiler.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: lines.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => PLAIN_ROW_HEIGHT,
    overscan: 30,
  })
  return (
    <div className="flex-1 flex flex-col min-h-0" data-testid="plain-large-preview">
      <div className="px-4 py-1.5 text-xs text-warning bg-warning/10 border-b border-border-default">
        Large file ({lines.length.toLocaleString()} lines): highlighting is off.
      </div>
      <div ref={scrollRef} className="flex-1 overflow-auto p-4 text-sm font-mono">
        <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
          {virtualizer.getVirtualItems().map((row) => (
            <div
              key={row.key}
              className="absolute left-0 whitespace-pre"
              style={{
                top: 0,
                height: PLAIN_ROW_HEIGHT,
                lineHeight: `${PLAIN_ROW_HEIGHT}px`,
                transform: `translateY(${row.start}px)`,
              }}
            >
              {lines[row.index] || ' '}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

function FileContentView({
  selectedFile,
  sessionName,
  sidebarCollapsed,
  showMarkdownPreview,
  showCsvPreview,
  theme,
  contentRef,
  getHighlightedCode,
  onSendPathToTerminal,
  onToggleSidebar,
  onTogglePreview,
  onToggleCsvPreview,
  renderBreadcrumb,
}: {
  selectedFile: FileContent
  sessionName?: string
  sidebarCollapsed: boolean
  showMarkdownPreview: boolean
  showCsvPreview: boolean
  theme: 'dark' | 'light'
  contentRef: React.RefObject<HTMLPreElement | null>
  getHighlightedCode: (content: string, language: string) => string
  onSendPathToTerminal: () => void
  onToggleSidebar: () => void
  onTogglePreview: () => void
  onToggleCsvPreview: () => void
  renderBreadcrumb: (path: string) => React.ReactNode
}) {
  const isCsv = isCsvPath(selectedFile.path)
  return (
    <div className="h-full flex flex-col">
      <div className="p-2 bg-bg-surface border-b border-border-default flex items-center justify-between">
        <div className="font-mono text-sm flex items-center gap-2">
          {sidebarCollapsed && (
            <button
              onClick={onToggleSidebar}
              className="text-text-tertiary hover:text-text-secondary px-1"
              title="Show file tree"
            >
              <ChevronRight size={16} />
            </button>
          )}
          {renderBreadcrumb(selectedFile.path)}
        </div>
        <div className="flex items-center gap-2">
          {!isImagePath(selectedFile.path) && <CopyFileButton content={selectedFile.content} />}
          {sessionName && (
            <button
              onClick={onSendPathToTerminal}
              className="text-xs px-2 py-1 bg-control-bg hover:bg-control-bg-hover rounded text-text-secondary"
              title="Send file path to terminal"
            >
              Send Path
            </button>
          )}
          {selectedFile.path.endsWith('.md') && (
            <button
              onClick={onTogglePreview}
              className="text-xs px-2 py-1 bg-action hover:brightness-110 rounded text-white"
              title={showMarkdownPreview ? 'Show code' : 'Preview markdown'}
            >
              {showMarkdownPreview ? 'Code' : 'Preview'}
            </button>
          )}
          {isCsv && (
            <button
              onClick={onToggleCsvPreview}
              className="text-xs px-2 py-1 bg-action hover:brightness-110 rounded text-white"
              title={showCsvPreview ? 'Show raw text' : 'Show as table'}
            >
              {showCsvPreview ? 'Raw' : 'Table'}
            </button>
          )}
          <span className="text-text-muted text-xs">{languageLabel(selectedFile.language)}</span>
        </div>
      </div>
      <FileContentBody
        selectedFile={selectedFile}
        sessionName={sessionName}
        showMarkdownPreview={showMarkdownPreview}
        showCsvPreview={showCsvPreview}
        theme={theme}
        contentRef={contentRef}
        getHighlightedCode={getHighlightedCode}
      />
    </div>
  )
}

/** Opens the session folder -- and the open file, if any -- in the desktop editor
 * on the machine running Lumbergh. Hidden on touch devices (it would open the
 * editor on the desktop, not the phone) and when the server has no editor. */
function OpenInEditorButton({
  sessionName,
  open,
}: {
  sessionName?: string
  /** Whatever the preview is showing (a loaded file or a large-file notice). */
  open: { path: string } | null
}) {
  const filePath = open?.path ?? null
  const [editor, setEditor] = useState<string | null>(null)
  const [state, setState] = useState<'idle' | 'opening' | 'failed'>('idle')
  // The server's reason when it can't open (not installed, no desktop to open on).
  const [reason, setReason] = useState<string | null>(null)
  const show = !!sessionName && SHOWN_CONTROLS.editorButton && !isTouchDevice()

  useEffect(() => {
    if (!show) return
    let cancelled = false
    fetch(`${getApiBase()}/editor`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data?.available) setEditor(String(data.name))
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [show])

  if (!show || !editor || !sessionName) return null
  const label = editor.charAt(0).toUpperCase() + editor.slice(1)
  const onOpen = async () => {
    setState('opening')
    try {
      const res = await fetch(`${getApiBase()}/sessions/${sessionName}/open-in-editor`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(filePath ? { path: filePath } : {}),
      })
      if (res.ok) {
        setState('idle')
        return
      }
      const body = await res.json().catch(() => null)
      setReason(typeof body?.detail === 'string' ? body.detail : null)
      setState('failed')
    } catch {
      setReason(null)
      setState('failed')
    }
    setTimeout(() => setState('idle'), 4000)
  }
  return (
    <button
      onClick={onOpen}
      disabled={state === 'opening'}
      data-testid="open-in-editor"
      className={`text-xs px-2 py-1 rounded ${
        state === 'failed'
          ? 'bg-danger/20 text-danger'
          : 'bg-control-bg hover:bg-control-bg-hover text-text-secondary'
      }`}
      title={
        state === 'failed' && reason
          ? reason
          : filePath
            ? `Open the folder and ${filePath} in ${label}`
            : `Open this folder in ${label}`
      }
    >
      {state === 'failed' ? (reason ?? 'Failed') : label}
    </button>
  )
}

/** Stands in for the preview of a file too big to render unasked: says how big,
 * and offers to render it anyway or to copy it without rendering. */
function LargeFileNotice({
  path,
  size,
  onShow,
  loadContent,
}: {
  path: string
  size: number
  onShow: () => void
  loadContent: () => Promise<string>
}) {
  const [copyState, setCopyState] = useState<'idle' | 'copying' | 'Copied' | 'Copy failed'>('idle')
  const onCopy = async () => {
    setCopyState('copying')
    try {
      setCopyState((await copyText(await loadContent())) ? 'Copied' : 'Copy failed')
    } catch {
      setCopyState('Copy failed')
    }
    setTimeout(() => setCopyState('idle'), 1500)
  }
  return (
    <div
      data-testid="large-file"
      className="h-full flex flex-col items-center justify-center gap-3 p-6 text-center"
    >
      <p className="text-text-secondary text-sm">
        Large file <span className="font-mono">{path.split('/').pop()}</span> ({formatSize(size)})
      </p>
      <p className="text-text-tertiary text-xs max-w-xs">
        Not shown automatically: rendering a file this big can freeze the page.
      </p>
      <div className="flex gap-2">
        <button
          onClick={onShow}
          className="text-xs px-3 py-1 rounded bg-control-bg hover:bg-control-bg-hover text-text-secondary"
        >
          Show anyway
        </button>
        <button
          onClick={onCopy}
          disabled={copyState === 'copying'}
          className="text-xs px-3 py-1 rounded bg-action hover:brightness-110 text-white disabled:opacity-60"
        >
          {copyState === 'idle' ? 'Copy' : copyState === 'copying' ? 'Copying…' : copyState}
        </button>
      </div>
    </div>
  )
}

/** Copies the open file's raw text -- the markdown source, not the rendered
 * preview -- for pasting into a PR or a chat. */
function CopyFileButton({ content }: { content: string }) {
  const [label, setLabel] = useState<'Copy' | 'Copied' | 'Copy failed'>('Copy')
  const onCopy = async () => {
    const warning = largeCopyWarning(content)
    if (warning && !window.confirm(warning)) return
    setLabel((await copyText(content)) ? 'Copied' : 'Copy failed')
    setTimeout(() => setLabel('Copy'), 1500)
  }
  return (
    <button
      onClick={onCopy}
      data-testid="copy-file"
      className={`text-xs px-2 py-1 rounded transition-colors ${
        label === 'Copied'
          ? 'bg-success/20 text-success'
          : label === 'Copy failed'
            ? 'bg-danger/20 text-danger'
            : 'bg-control-bg hover:bg-control-bg-hover text-text-secondary'
      }`}
      title="Copy the file's raw text"
    >
      {label}
    </button>
  )
}

interface Props {
  sessionName?: string
  onFocusTerminal?: () => void
  /** A file to open now, e.g. a path clicked in the terminal; `n` makes each click count.
   * With a line, the code view scrolls to it and marks it.
   * Only for the session it names, and only once: `onOpened` is told when it is done. */
  openRequest?: OpenRequest | null
  onOpened?: () => void
}

export interface OpenRequest {
  session: string
  path: string
  n: number
  line?: number
}

export default function FileBrowser({
  sessionName,
  onFocusTerminal,
  openRequest,
  onOpened,
}: Props) {
  const { theme } = useTheme()
  const isDesktop = useIsDesktop()
  const [files, setFiles] = useState<FileEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selectedFile, setSelectedFile] = useState<FileContent | null>(null)
  const [loadingFile, setLoadingFile] = useState(false)
  // A file too big to fetch and render unasked (see utils/largeFile): its path and size.
  const [largeFile, setLargeFile] = useState<{ path: string; size: number } | null>(null)
  const [expandedDirs, setExpandedDirs] = useState<Set<string>>(new Set())
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [rootDir, setRootDir] = useState('')
  const [showMarkdownPreview, setShowMarkdownPreview] = useState(false)
  const [showCsvPreview, setShowCsvPreview] = useState(false)
  const [hasSelection, setHasSelection] = useState(false)
  const [buttonPos, setButtonPos] = useState({ top: 0, left: 0 })
  const selectedTextRef = useRef('')
  const contentRef = useRef<HTMLPreElement>(null)
  const sendButtonRef = useRef<HTMLButtonElement>(null)
  // Liveness and visibility are deliberately separate. A selection can be live
  // while its button is hidden (scrolled out of the preview's box), and the
  // scroll handler has to keep recomputing in exactly that state so scrolling
  // back brings the button with it -- 'selectionchange' does not fire on
  // scroll, so nothing else would ever restore it.
  const selectionLiveRef = useRef(false)

  // Track text selection in the content area
  const handleSelectionChange = useCallback(() => {
    const selection = window.getSelection()
    if (!selection || selection.rangeCount === 0) {
      selectionLiveRef.current = false
      setHasSelection(false)
      return
    }

    const range = selection.getRangeAt(0)
    const inContainer = contentRef.current?.contains(range.commonAncestorContainer)

    // Read collapsed state and geometry off the Range, not
    // `selection.toString()`. While ResizablePanes' splitter drag is in
    // progress it sets `document.body.style.userSelect = 'none'` on <body>,
    // under which `Selection.toString()` reads back empty even though the
    // Range itself -- and its `getBoundingClientRect()` -- is untouched.
    // Reading the Range directly means a mid-drag recompute (scroll, resize,
    // the ResizeObserver below) still sees and positions the real selection
    // instead of treating it as gone, so nothing extra is needed to recover
    // once the drag ends.
    selectionLiveRef.current = Boolean(inContainer) && !range.collapsed
    if (!selectionLiveRef.current) {
      setHasSelection(false)
      return
    }

    const text = selection.toString()
    if (text) selectedTextRef.current = text

    const rangeRect = range.getBoundingClientRect()
    const preRect = contentRef.current!.getBoundingClientRect()

    // The button is `position: fixed`, so it does not scroll or clip with the
    // preview. Once the selection has scrolled out of the preview's box the
    // button must go away rather than park itself at the clamp boundary --
    // where it would sit on top of the panel's tab bar and eat its clicks.
    if (rangeRect.bottom < preRect.top || rangeRect.top > preRect.bottom) {
      setHasSelection(false)
      return
    }

    // Anchor to the selection itself, not the container: the container can
    // span the full maximized panel while the selected text sits far to
    // its left, which would otherwise strand the button at the pane edge.
    const buttonWidth = sendButtonRef.current?.offsetWidth ?? 30
    const left = Math.min(rangeRect.right + 8, window.innerWidth - buttonWidth - 8)
    setButtonPos({
      top: Math.max(rangeRect.top - 32, preRect.top),
      left,
    })
    setHasSelection(true)
  }, [])

  useEffect(() => {
    // 'scroll' is registered with capture: true because the scrolling element
    // is the inner <pre> (overflow-auto), whose scroll events don't bubble to
    // document. Window 'resize' covers browser-window resizes. Neither one
    // fires when the tree splitter is dragged though -- that only changes an
    // inline width percentage, not the window size -- so a ResizeObserver on
    // the <pre> itself catches that (and any other reflow that changes the
    // preview pane's box) regardless of what caused it, including a touch
    // drag (which fires no compatibility mouse events at all, since
    // ResizablePanes' touch handler calls preventDefault()).
    // The capture-phase listener sees every scroll on the page, including the
    // virtualized conversation feed in the other pane, so it bails before
    // measuring anything unless there is a live selection to reposition.
    const handleScroll = () => {
      if (!selectionLiveRef.current) return
      handleSelectionChange()
    }

    document.addEventListener('selectionchange', handleSelectionChange)
    document.addEventListener('scroll', handleScroll, true)
    window.addEventListener('resize', handleSelectionChange)

    // contentRef.current is only non-null once a file is selected and rendered
    // in its default (non-image/csv/markdown) code view, so this effect must
    // re-run whenever that can change to (re)attach the observer.
    const preEl = contentRef.current
    const resizeObserver = preEl ? new ResizeObserver(handleSelectionChange) : null
    if (preEl && resizeObserver) resizeObserver.observe(preEl)

    return () => {
      document.removeEventListener('selectionchange', handleSelectionChange)
      document.removeEventListener('scroll', handleScroll, true)
      window.removeEventListener('resize', handleSelectionChange)
      resizeObserver?.disconnect()
    }
  }, [handleSelectionChange, selectedFile, showMarkdownPreview, showCsvPreview])

  // Re-initialize mermaid when theme changes
  useEffect(() => {
    mermaid.initialize({
      startOnLoad: false,
      theme: theme === 'dark' ? 'dark' : 'default',
      securityLevel: 'loose',
    })
  }, [theme])

  // Swap highlight.js stylesheet based on theme
  useEffect(() => {
    const id = 'hljs-theme'
    let link = document.getElementById(id) as HTMLLinkElement | null
    if (!link) {
      link = document.createElement('link')
      link.id = id
      link.rel = 'stylesheet'
      document.head.appendChild(link)
    }
    link.href = theme === 'dark' ? hljsDarkUrl : hljsLightUrl
  }, [theme])

  const handleSendPathToTerminal = async () => {
    if (!selectedFile || !sessionName) return
    const fullPath = rootDir ? `${rootDir}/${selectedFile.path}` : selectedFile.path

    try {
      const response = await fetch(`${getApiBase()}/session/${sessionName}/send`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: fullPath, send_enter: false }),
      })
      if (!response.ok) {
        console.error('Failed to send to terminal:', await response.text())
      }
      onFocusTerminal?.()
    } catch (err) {
      console.error('Failed to send to terminal:', err)
    }
  }

  const handleSendToTerminal = async () => {
    const text = selectedTextRef.current
    if (!text || !sessionName) return

    let message = text
    if (selectedFile) {
      const fullPath = rootDir ? `${rootDir}/${selectedFile.path}` : selectedFile.path
      const offset = selectedFile.content.indexOf(text)
      if (offset !== -1) {
        const startLine = selectedFile.content.substring(0, offset).split('\n').length
        const endLine = startLine + text.split('\n').length - 1
        message = `From ${fullPath}:${startLine}-${endLine}:\n${text}`
      } else {
        message = `From ${fullPath}:\n${text}`
      }
    }

    try {
      const response = await fetch(`${getApiBase()}/session/${sessionName}/send`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: message, send_enter: false }),
      })
      if (!response.ok) {
        console.error('Failed to send to terminal:', await response.text())
      }
      onFocusTerminal?.()
    } catch (err) {
      console.error('Failed to send to terminal:', err)
    }
  }

  const fetchFiles = useCallback(
    async (silent = false) => {
      if (!silent) {
        setLoading(true)
        setError(null)
      }
      try {
        // Use session-scoped endpoint if sessionName is provided
        const url = sessionName
          ? `${getApiBase()}/sessions/${sessionName}/files`
          : `${getApiBase()}/files`
        const res = await fetch(url)
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const json = await res.json()
        setFiles(json.files)
        if (json.root) setRootDir(json.root)
      } catch (e) {
        if (!silent) {
          setError(e instanceof Error ? e.message : 'Failed to fetch files')
        }
      } finally {
        if (!silent) {
          setLoading(false)
        }
      }
    },
    [sessionName]
  )

  // Reset state when session changes, then reopen whatever this tab last
  // previewed for the session (see utils/lastFile).
  const pendingRestoreRef = useRef<string | null>(null)
  useEffect(() => {
    setSelectedFile(null)
    const last = readLastFile(sessionName)
    setExpandedDirs(new Set(last ? ancestorDirs(last) : []))
    pendingRestoreRef.current = last
  }, [sessionName])

  useEffect(() => {
    fetchFiles()

    // Auto-refresh every 5 seconds
    const interval = setInterval(() => {
      fetchFiles(true)
    }, 5000)

    return () => clearInterval(interval)
  }, [fetchFiles])

  const fileUrl = (path: string) =>
    sessionName
      ? `${getApiBase()}/sessions/${sessionName}/files/${encodeURIComponent(path)}`
      : `${getApiBase()}/files/${encodeURIComponent(path)}`

  const fetchFileContent = async (path: string, restoring = false, force = false) => {
    const size = files.find((f) => f.path === path)?.size
    if (!force && !isImagePath(path) && isLargeFile(size)) {
      // Too big to fetch and highlight without asking: offer it instead.
      setSelectedFile(null)
      setLargeFile({ path, size: size as number })
      writeLastFile(sessionName, path)
      return
    }
    setLargeFile(null)
    setLoadingFile(true)
    setShowMarkdownPreview(path.endsWith('.md'))
    setShowCsvPreview(isCsvPath(path))
    selectionLiveRef.current = false
    setHasSelection(false)

    // Auto-collapse sidebar on mobile when selecting a file
    const isMobile = window.matchMedia('(max-width: 767px)').matches
    if (isMobile) {
      setSidebarCollapsed(true)
    }

    try {
      // Use session-scoped endpoint if sessionName is provided
      const res = await fetch(fileUrl(path))
      if (!res.ok && restoring) {
        // The remembered file is gone (deleted, renamed, branch switched): forget it
        // quietly instead of greeting the user with an error preview.
        writeLastFile(sessionName, null)
        return
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const json = await res.json()
      setSelectedFile(json)
      writeLastFile(sessionName, path)
    } catch (e) {
      setSelectedFile({
        content: `Error loading file: ${e instanceof Error ? e.message : 'Unknown error'}`,
        language: 'text',
        path,
      })
    } finally {
      setLoadingFile(false)
    }
  }
  const fetchFileContentRef = useRef(fetchFileContent)
  fetchFileContentRef.current = fetchFileContent

  // A path clicked in the terminal: show it as if picked in the tree. One that is gone by now
  // says so in the preview, like any file that fails to load.
  const handled = useRef(0)
  const onOpenedRef = useRef(onOpened)
  onOpenedRef.current = onOpened
  useEffect(() => {
    if (!openRequest || openRequest.n === handled.current) return
    if (openRequest.session !== sessionName) return
    // Wait for the tree, as a restore does: its sizes keep a huge file from loading unasked.
    if (files.length === 0 && loading) return
    handled.current = openRequest.n
    onOpenedRef.current?.()
    pendingRestoreRef.current = null
    setExpandedDirs((old) => new Set([...old, ...ancestorDirs(openRequest.path)]))
    setJump(openRequest.line ? { path: openRequest.path, line: openRequest.line } : null)
    void fetchFileContentRef.current(openRequest.path)
  }, [openRequest, sessionName, files, loading])

  // Once that file is on screen as code: scroll its line to a third of the way down and
  // tint it. Not in a markdown or CSV preview, nor a large file's plain view.
  const [jump, setJump] = useState<{ path: string; line: number } | null>(null)
  useEffect(() => {
    const pre = contentRef.current
    const code = pre?.querySelector('code')
    if (!pre || !code) return
    code.style.backgroundImage = ''
    if (!jump || selectedFile?.path !== jump.path) return
    // Measured on the code itself: its own padding and background sit inside the <pre>.
    const style = getComputedStyle(code)
    const height = parseFloat(style.lineHeight) || 20
    const top = (parseFloat(style.paddingTop) || 0) + (jump.line - 1) * height
    const codeTop =
      code.getBoundingClientRect().top - pre.getBoundingClientRect().top + pre.scrollTop
    pre.scrollTop = Math.max(0, codeTop + top - pre.clientHeight / 3)
    const tint = 'rgba(250, 204, 21, 0.18)'
    code.style.backgroundImage = `linear-gradient(to bottom, transparent ${top}px, ${tint} ${top}px, ${tint} ${top + height}px, transparent ${top + height}px)`
  }, [jump, selectedFile])

  // Runs after the reset effect above (declaration order), once fetchFileContent
  // exists, and only does anything when a restore is pending.
  useEffect(() => {
    const path = pendingRestoreRef.current
    if (!path) return
    // Wait for the tree: its sizes are what keep a huge file from loading unasked.
    if (files.length === 0 && loading) return
    pendingRestoreRef.current = null
    fetchFileContent(path, true)
  })

  const toggleDir = (path: string) => {
    setExpandedDirs((prev) => {
      const next = new Set(prev)
      if (next.has(path)) {
        next.delete(path)
      } else {
        next.add(path)
      }
      return next
    })
  }

  // Build tree structure from flat file list
  const buildTree = (files: FileEntry[]) => {
    const tree: Map<string, FileEntry[]> = new Map()
    tree.set('', []) // root

    for (const file of files) {
      const parts = file.path.split('/')
      const parentPath = parts.slice(0, -1).join('/')

      if (!tree.has(parentPath)) {
        tree.set(parentPath, [])
      }
      tree.get(parentPath)!.push(file)
    }

    return tree
  }

  const renderTree = (tree: Map<string, FileEntry[]>, parentPath: string, depth: number) => {
    const children = tree.get(parentPath) || []

    // Sort: directories first, then files, both alphabetically
    const sorted = [...children].sort((a, b) => {
      if (a.type !== b.type) {
        return a.type === 'directory' ? -1 : 1
      }
      return a.path.localeCompare(b.path)
    })

    return sorted.map((entry) => {
      const name = entry.path.split('/').pop() || entry.path
      const isExpanded = expandedDirs.has(entry.path)

      if (entry.type === 'directory') {
        return (
          <div key={entry.path} data-testid="file-entry">
            <button
              onClick={() => toggleDir(entry.path)}
              className="w-full flex items-center gap-2 px-2 py-1 hover:bg-bg-surface text-left"
              style={{ paddingLeft: `${depth * 16 + 8}px` }}
            >
              {isExpanded ? (
                <ChevronDown size={14} className="text-text-muted" />
              ) : (
                <ChevronRight size={14} className="text-text-muted" />
              )}
              <Folder size={16} className="text-warning" />
              <span className="text-text-secondary truncate">{name}</span>
            </button>
            {isExpanded && renderTree(tree, entry.path, depth + 1)}
          </div>
        )
      }

      return (
        <button
          key={entry.path}
          onClick={() => fetchFileContent(entry.path)}
          data-testid="file-entry"
          className={`w-full flex items-center gap-2 px-2 py-1 hover:bg-bg-surface text-left ${
            selectedFile?.path === entry.path ? 'bg-control-bg' : ''
          }`}
          style={{ paddingLeft: `${depth * 16 + 8}px` }}
        >
          <span className="text-text-muted text-xs opacity-0 w-3.5" />
          <FileText size={16} className="text-text-muted" />
          <span className="text-text-secondary truncate">{name}</span>
          {entry.size !== null && (
            <span className="text-text-muted text-xs ml-auto">{formatSize(entry.size)}</span>
          )}
        </button>
      )
    })
  }

  const formatSize = (bytes: number): string => {
    if (bytes < 1024) return `${bytes}B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}K`
    return `${(bytes / (1024 * 1024)).toFixed(1)}M`
  }

  // Syntax highlight with fallback for unknown languages
  const getHighlightedCode = useCallback((content: string, language: string): string => {
    try {
      if (hljs.getLanguage(language)) {
        return hljs.highlight(content, { language, ignoreIllegals: true }).value
      }
      // Auto-detection is what ran the tab out of memory on a 4.6 MB log.
      if (content.length > AUTO_HIGHLIGHT_MAX_CHARS) return escapeHtml(content)
      return hljs.highlightAuto(content).value
    } catch {
      return escapeHtml(content)
    }
  }, [])

  // Navigate to a directory from breadcrumb
  const navigateToDir = useCallback((dirPath: string) => {
    // Expand all directories up to and including this path
    const parts = dirPath.split('/')
    const newExpanded = new Set<string>()
    let currentPath = ''
    for (const part of parts) {
      currentPath = currentPath ? `${currentPath}/${part}` : part
      newExpanded.add(currentPath)
    }
    setExpandedDirs(newExpanded)
    setSelectedFile(null)
  }, [])

  // Render breadcrumb for current file path
  const renderBreadcrumb = useCallback(
    (path: string) => {
      const parts = path.split('/')
      const segments: { name: string; path: string }[] = []

      let currentPath = ''
      for (let i = 0; i < parts.length; i++) {
        currentPath = currentPath ? `${currentPath}/${parts[i]}` : parts[i]
        segments.push({ name: parts[i], path: currentPath })
      }

      return (
        <div className="flex items-center gap-1 flex-wrap">
          <Folder size={16} className="text-warning" />
          {segments.map((segment, i) => (
            <span key={segment.path} className="flex items-center">
              {i < segments.length - 1 ? (
                <>
                  <button
                    onClick={() => navigateToDir(segment.path)}
                    className="text-action hover:text-action/80 hover:underline"
                  >
                    {segment.name}
                  </button>
                  <ChevronRight size={14} className="text-text-muted mx-1" />
                </>
              ) : (
                <span className="text-text-secondary">{segment.name}</span>
              )}
            </span>
          ))}
        </div>
      )
    },
    [navigateToDir]
  )

  if (loading) {
    return (
      <div className="flex items-center justify-center h-full text-text-muted">
        Loading files...
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center h-full gap-4">
        <span className="text-danger">Error: {error}</span>
        <button
          onClick={() => fetchFiles()}
          className="px-4 py-2 bg-action hover:brightness-110 rounded text-white"
        >
          Retry
        </button>
      </div>
    )
  }

  const tree = buildTree(files)

  const treeSidebar = (
    <div className="border-r border-border-default overflow-auto h-full">
      <div className="p-2 bg-bg-surface border-b border-border-default flex justify-between items-center">
        <span className="text-sm text-text-tertiary">Files</span>
        <div className="flex gap-1">
          <OpenInEditorButton sessionName={sessionName} open={selectedFile ?? largeFile} />
          <button
            onClick={() => fetchFiles()}
            className="text-xs px-2 py-1 bg-control-bg hover:bg-control-bg-hover rounded"
            title="Refresh"
          >
            <RefreshCw size={14} />
          </button>
          <button
            onClick={() => setSidebarCollapsed(true)}
            className="text-xs px-2 py-1 bg-control-bg hover:bg-control-bg-hover rounded"
            title="Collapse sidebar"
          >
            <PanelLeftClose size={14} />
          </button>
        </div>
      </div>
      <div className="py-1">{renderTree(tree, '', 0)}</div>
    </div>
  )

  const contentViewer = (
    <div className="flex-1 overflow-auto relative h-full" data-testid="file-preview">
      {loadingFile ? (
        <div className="flex items-center justify-center h-full text-text-muted">
          Loading file...
        </div>
      ) : largeFile ? (
        <LargeFileNotice
          path={largeFile.path}
          size={largeFile.size}
          onShow={() => fetchFileContent(largeFile.path, false, true)}
          loadContent={async () => {
            const res = await fetch(fileUrl(largeFile.path))
            if (!res.ok) throw new Error(`HTTP ${res.status}`)
            return ((await res.json()) as FileContent).content
          }}
        />
      ) : selectedFile ? (
        <FileContentView
          selectedFile={selectedFile}
          sessionName={sessionName}
          sidebarCollapsed={sidebarCollapsed}
          showMarkdownPreview={showMarkdownPreview}
          showCsvPreview={showCsvPreview}
          theme={theme}
          contentRef={contentRef}
          getHighlightedCode={getHighlightedCode}
          onSendPathToTerminal={handleSendPathToTerminal}
          onToggleSidebar={() => setSidebarCollapsed(false)}
          onTogglePreview={() => setShowMarkdownPreview(!showMarkdownPreview)}
          onToggleCsvPreview={() => setShowCsvPreview(!showCsvPreview)}
          renderBreadcrumb={renderBreadcrumb}
        />
      ) : (
        <div className="h-full flex flex-col">
          {sidebarCollapsed && (
            <div className="p-2 bg-bg-surface border-b border-border-default">
              <button
                onClick={() => setSidebarCollapsed(false)}
                className="text-text-tertiary hover:text-text-secondary px-1"
                title="Show file tree"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          )}
          <div className="flex-1 flex items-center justify-center text-text-muted">
            Select a file to view
          </div>
        </div>
      )}
    </div>
  )

  // A draggable splitter only makes sense where there is width to spare: on a
  // phone the tree keeps its original fixed 256px, with no splitter to
  // fat-finger and nothing for a drag to shrink it below.
  return (
    <div className="h-full">
      {isDesktop ? (
        <ResizablePanes
          collapse={sidebarCollapsed ? 'left' : null}
          storageKey="lumbergh:filesTreeWidth"
          defaultLeftWidth={25}
          minLeftWidth={10}
          maxLeftWidth={50}
          left={treeSidebar}
          right={contentViewer}
        />
      ) : (
        <div className="h-full flex">
          {!sidebarCollapsed && <div className="w-64 flex-shrink-0">{treeSidebar}</div>}
          {contentViewer}
        </div>
      )}
      {sessionName && (
        <button
          ref={sendButtonRef}
          onMouseDown={(e) => {
            e.preventDefault()
            handleSendToTerminal()
          }}
          className="z-50 text-lg bg-action hover:brightness-110 text-white rounded px-1.5 py-0.5 pointer-events-auto"
          style={{
            position: 'fixed',
            top: buttonPos.top,
            left: buttonPos.left,
            visibility: hasSelection ? 'visible' : 'hidden',
          }}
          title="Send selected text to terminal (no Enter)"
        >
          <Play size={18} />
        </button>
      )}
    </div>
  )
}
