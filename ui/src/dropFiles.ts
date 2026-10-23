/** Collect files from a drag-drop event (files + flattened folders). */

export const MAX_DROP_FILES = 20

const SKIP_NAMES = new Set([
  '.ds_store',
  'thumbs.db',
  'desktop.ini',
  '__macosx',
])

export type DroppedFilePayload = {
  name: string
  relativePath: string
  data: ArrayBuffer
}

function isSkippedName(name: string): boolean {
  const n = (name || '').trim()
  if (!n || n.startsWith('.')) return true
  if (SKIP_NAMES.has(n.toLowerCase())) return true
  return false
}

type FileSystemEntryLike = {
  isFile: boolean
  isDirectory: boolean
  name: string
  fullPath?: string
  file: (ok: (f: File) => void, err?: (e: Error) => void) => void
  createReader: () => {
    readEntries: (
      ok: (entries: FileSystemEntryLike[]) => void,
      err?: (e: Error) => void,
    ) => void
  }
}

async function readAllEntries(
  reader: ReturnType<FileSystemEntryLike['createReader']>,
): Promise<FileSystemEntryLike[]> {
  const out: FileSystemEntryLike[] = []
  for (;;) {
    const batch = await new Promise<FileSystemEntryLike[]>((resolve, reject) => {
      reader.readEntries(resolve, reject)
    })
    if (!batch.length) break
    out.push(...batch)
  }
  return out
}

async function walkEntry(
  entry: FileSystemEntryLike,
  acc: File[],
  prefix: string,
): Promise<void> {
  if (acc.length >= MAX_DROP_FILES) return
  if (isSkippedName(entry.name)) return

  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) => {
      entry.file(resolve, reject)
    })
    if (isSkippedName(file.name)) return
    // Preserve folder context in a synthetic path name when possible.
    const rel = prefix ? `${prefix}/${file.name}` : file.name
    const named =
      rel !== file.name
        ? new File([file], rel.replace(/\//g, '__'), { type: file.type })
        : file
    acc.push(named)
    return
  }

  if (entry.isDirectory) {
    const reader = entry.createReader()
    const kids = await readAllEntries(reader)
    const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name
    for (const kid of kids) {
      if (acc.length >= MAX_DROP_FILES) break
      await walkEntry(kid, acc, nextPrefix)
    }
  }
}

/** Browser / Electron renderer: use webkitGetAsEntry when available. */
export async function collectFilesFromDataTransfer(
  dt: DataTransfer | null,
): Promise<File[]> {
  if (!dt) return []
  const items = dt.items
  const acc: File[] = []

  if (items && items.length > 0) {
    const entries: FileSystemEntryLike[] = []
    for (let i = 0; i < items.length; i++) {
      const item = items[i]
      if (item.kind !== 'file') continue
      const raw = (
        item as DataTransferItem & {
          webkitGetAsEntry?: () => FileSystemEntry | null
        }
      ).webkitGetAsEntry?.()
      if (raw && (raw.isFile || raw.isDirectory)) {
        entries.push(raw as unknown as FileSystemEntryLike)
      }
    }
    if (entries.length > 0) {
      for (const entry of entries) {
        if (acc.length >= MAX_DROP_FILES) break
        await walkEntry(entry, acc, '')
      }
      return acc.slice(0, MAX_DROP_FILES)
    }
  }

  // Fallback: flat FileList (no folder expand).
  const list = dt.files
  if (!list?.length) return []
  for (const f of Array.from(list)) {
    if (acc.length >= MAX_DROP_FILES) break
    if (isSkippedName(f.name)) continue
    acc.push(f)
  }
  return acc
}

/** Electron: absolute OS paths → File objects via main-process IPC. */
export async function collectFilesFromOsPaths(
  paths: string[],
): Promise<{ files: File[]; truncated: boolean; errors: string[] }> {
  const bridge = window.orchestra
  if (!bridge?.collectDropPaths || !paths.length) {
    return { files: [], truncated: false, errors: [] }
  }
  const result = await bridge.collectDropPaths(paths)
  const files: File[] = []
  for (const item of result.files || []) {
    const buf = item.data
    let copy: ArrayBuffer | null = null
    if (buf instanceof ArrayBuffer) {
      copy = buf.slice(0)
    } else if (buf && typeof (buf as Uint8Array).byteLength === 'number') {
      const u8 = buf as Uint8Array
      copy = u8.buffer.slice(
        u8.byteOffset,
        u8.byteOffset + u8.byteLength,
      ) as ArrayBuffer
    }
    if (!copy) continue
    files.push(
      new File([copy], item.name, {
        type: item.mime || 'application/octet-stream',
      }),
    )
  }
  return {
    files,
    truncated: Boolean(result.truncated),
    errors: result.errors || [],
  }
}

export function extractOsPathsFromDataTransfer(dt: DataTransfer | null): string[] {
  if (!dt?.files?.length) return []
  const paths: string[] = []
  for (const f of Array.from(dt.files)) {
    const p = (f as File & { path?: string }).path
    if (typeof p === 'string' && p.trim()) paths.push(p.trim())
  }
  return paths
}
