const { app, BrowserWindow, desktopCapturer, ipcMain, session } =
  require('electron')
const fs = require('fs')
const path = require('path')

const DEFAULT_SETTINGS = {
  mainUrl: 'http://127.0.0.1:8000',
  mainToken: '',
}

const MAX_DROP_FILES = 20
const MAX_FILE_BYTES = 50 * 1024 * 1024
const SKIP_NAMES = new Set(['.ds_store', 'thumbs.db', 'desktop.ini', '__macosx'])

function isSkippedName(name) {
  const n = String(name || '').trim()
  if (!n || n.startsWith('.')) return true
  return SKIP_NAMES.has(n.toLowerCase())
}

function guessMime(filePath) {
  const ext = path.extname(filePath).toLowerCase()
  const map = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.pdf': 'application/pdf',
    '.txt': 'text/plain',
    '.doc': 'application/msword',
    '.docx':
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx':
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx':
      'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.zip': 'application/zip',
    '.mp3': 'audio/mpeg',
    '.ogg': 'audio/ogg',
    '.wav': 'audio/wav',
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
  }
  return map[ext] || 'application/octet-stream'
}

function walkDropPath(rootPath, acc, errors) {
  if (acc.length >= MAX_DROP_FILES) return
  let st
  try {
    st = fs.statSync(rootPath)
  } catch (err) {
    errors.push(`${rootPath}: ${err.message}`)
    return
  }
  const base = path.basename(rootPath)
  if (isSkippedName(base)) return

  if (st.isFile()) {
    if (st.size > MAX_FILE_BYTES) {
      errors.push(`${base}: too large (${st.size} bytes)`)
      return
    }
    if (st.size === 0) return
    try {
      const data = fs.readFileSync(rootPath)
      acc.push({
        name: base,
        relativePath: base,
        mime: guessMime(rootPath),
        data,
      })
    } catch (err) {
      errors.push(`${rootPath}: ${err.message}`)
    }
    return
  }

  if (!st.isDirectory()) return
  let entries
  try {
    entries = fs.readdirSync(rootPath, { withFileTypes: true })
  } catch (err) {
    errors.push(`${rootPath}: ${err.message}`)
    return
  }
  for (const ent of entries) {
    if (acc.length >= MAX_DROP_FILES) return
    if (isSkippedName(ent.name)) continue
    walkDropPath(path.join(rootPath, ent.name), acc, errors)
  }
}

function collectDropPaths(paths) {
  const list = Array.isArray(paths) ? paths : []
  const acc = []
  const errors = []
  for (const p of list) {
    if (acc.length >= MAX_DROP_FILES) break
    const raw = String(p || '').trim()
    if (!raw) continue
    walkDropPath(raw, acc, errors)
  }
  const truncated = acc.length >= MAX_DROP_FILES && list.length > 0
  return {
    files: acc.slice(0, MAX_DROP_FILES),
    truncated,
    errors,
  }
}

function settingsPath() {
  return path.join(app.getPath('userData'), 'orchestra-ui-settings.json')
}

function readSettings() {
  try {
    const raw = fs.readFileSync(settingsPath(), 'utf8')
    const data = JSON.parse(raw)
    return {
      mainUrl: String(data.mainUrl || DEFAULT_SETTINGS.mainUrl).replace(/\/$/, ''),
      mainToken: String(data.mainToken || ''),
    }
  } catch {
    return { ...DEFAULT_SETTINGS }
  }
}

function writeSettings(next) {
  const payload = {
    mainUrl: String(next.mainUrl || DEFAULT_SETTINGS.mainUrl).replace(/\/$/, ''),
    mainToken: String(next.mainToken || ''),
  }
  fs.mkdirSync(path.dirname(settingsPath()), { recursive: true })
  fs.writeFileSync(settingsPath(), JSON.stringify(payload, null, 2), 'utf8')
  return payload
}

function createWindow() {
  const win = new BrowserWindow({
    width: 980,
    height: 720,
    minWidth: 640,
    minHeight: 480,
    backgroundColor: '#f6f7f9',
    title: 'Orchestra Agent',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })

  const devUrl = process.env.VITE_DEV_SERVER_URL || 'http://127.0.0.1:5173'
  win.loadURL(devUrl)
}

app.whenReady().then(() => {
  ipcMain.handle('settings:get', () => readSettings())
  ipcMain.handle('settings:set', (_event, patch) => {
    const current = readSettings()
    return writeSettings({ ...current, ...(patch || {}) })
  })
  ipcMain.handle('drop:collectPaths', (_event, paths) => collectDropPaths(paths))

  const ses = session.defaultSession
  ses.setPermissionCheckHandler((_wc, permission) => {
    return (
      permission === 'media' ||
      permission === 'display-capture' ||
      permission === 'audioCapture' ||
      permission === 'videoCapture'
    )
  })
  ses.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(
      permission === 'media' ||
        permission === 'display-capture' ||
        permission === 'audioCapture' ||
        permission === 'videoCapture',
    )
  })
  if (typeof ses.setDisplayMediaRequestHandler === 'function') {
    ses.setDisplayMediaRequestHandler((_request, callback) => {
      desktopCapturer
        .getSources({ types: ['screen'] })
        .then((sources) => {
          const video = sources[0]
          if (!video) {
            callback({})
            return
          }
          callback({ video })
        })
        .catch(() => callback({}))
    })
  }

  createWindow()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
