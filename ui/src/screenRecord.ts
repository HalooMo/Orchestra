/** Electron: display frames + microphone only. No system loopback. */

export type CaptureHooks = {
  onFrame: (file: File) => Promise<void>
  onAudio: (file: File) => Promise<void>
}

export type ScreenRecorder = {
  startedAt: Date
  stop: () => Promise<void>
}

const FRAME_MS = 4000
const AUDIO_SLICE_MS = 10_000
const AHASH_SIZE = 8
const AHASH_MAX_DIST = 6

function pickAudioMime(): string {
  const cands = ['audio/webm;codecs=opus', 'audio/webm']
  for (const t of cands) {
    if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported(t)) {
      return t
    }
  }
  return 'audio/webm'
}

function aHash(
  video: HTMLVideoElement,
  canvas: HTMLCanvasElement,
): number[] | null {
  if (video.videoWidth < 2 || video.videoHeight < 2) return null
  canvas.width = AHASH_SIZE
  canvas.height = AHASH_SIZE
  const ctx = canvas.getContext('2d')
  if (!ctx) return null
  ctx.drawImage(video, 0, 0, AHASH_SIZE, AHASH_SIZE)
  const pix = ctx.getImageData(0, 0, AHASH_SIZE, AHASH_SIZE).data
  const lum: number[] = []
  for (let i = 0; i < AHASH_SIZE * AHASH_SIZE; i++) {
    const o = i * 4
    lum.push(0.299 * pix[o] + 0.587 * pix[o + 1] + 0.114 * pix[o + 2])
  }
  const avg = lum.reduce((a, b) => a + b, 0) / lum.length
  return lum.map((v) => (v >= avg ? 1 : 0))
}

function hamming(a: number[], b: number[]): number {
  let d = 0
  const n = Math.min(a.length, b.length)
  for (let i = 0; i < n; i++) {
    if (a[i] !== b[i]) d += 1
  }
  return d
}

function grabJpeg(video: HTMLVideoElement, canvas: HTMLCanvasElement): Promise<Blob | null> {
  if (video.videoWidth < 2 || video.videoHeight < 2) return Promise.resolve(null)
  const w = Math.min(video.videoWidth, 1280)
  const h = Math.round((video.videoHeight * w) / video.videoWidth)
  canvas.width = w
  canvas.height = h
  const ctx = canvas.getContext('2d')
  if (!ctx) return Promise.resolve(null)
  ctx.drawImage(video, 0, 0, w, h)
  return new Promise((resolve) => canvas.toBlob((b) => resolve(b), 'image/jpeg', 0.55))
}

export async function startScreenRecord(hooks: CaptureHooks): Promise<ScreenRecorder> {
  if (!window.orchestra) {
    throw new Error('Screen record works only in Electron.')
  }
  const display = await navigator.mediaDevices.getDisplayMedia({
    video: true,
    audio: false,
  })
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  video.srcObject = display
  await video.play()
  const canvas = document.createElement('canvas')
  const hashCanvas = document.createElement('canvas')
  let frameN = 0
  let lastHash: number[] | null = null
  const pushFrame = async (force: boolean) => {
    const nextHash = aHash(video, hashCanvas)
    if (
      !force &&
      nextHash &&
      lastHash &&
      hamming(nextHash, lastHash) <= AHASH_MAX_DIST
    ) {
      return
    }
    const blob = await grabJpeg(video, canvas)
    if (!blob || !blob.size) return
    if (nextHash) lastHash = nextHash
    frameN += 1
    await hooks.onFrame(new File([blob], `frame-${frameN}.jpg`, { type: 'image/jpeg' }))
  }
  const iv = window.setInterval(() => {
    void pushFrame(false).catch(() => {})
  }, FRAME_MS)
  void pushFrame(true).catch(() => {})

  let mic: MediaStream | null = null
  let audioRec: MediaRecorder | null = null
  let audioN = 0
  try {
    mic = await navigator.mediaDevices.getUserMedia({ audio: true, video: false })
    const mime = pickAudioMime()
    audioRec = new MediaRecorder(mic, { mimeType: mime })
    audioRec.ondataavailable = (e) => {
      if (!e.data || !e.data.size) return
      audioN += 1
      void hooks
        .onAudio(
          new File([e.data], `mic-${audioN}.webm`, {
            type: e.data.type || 'audio/webm',
          }),
        )
        .catch(() => {})
    }
    audioRec.start(AUDIO_SLICE_MS)
  } catch {
    mic = null
    audioRec = null
  }

  return {
    startedAt: new Date(),
    stop: async () => {
      window.clearInterval(iv)
      await pushFrame(true).catch(() => {})
      display.getTracks().forEach((t) => t.stop())
      video.srcObject = null
      if (audioRec && audioRec.state !== 'inactive') {
        await new Promise<void>((resolve) => {
          audioRec!.addEventListener('stop', () => resolve(), { once: true })
          audioRec!.stop()
        })
      }
      mic?.getTracks().forEach((t) => t.stop())
    },
  }
}
