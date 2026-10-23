export type OrchestraSettings = {
  mainUrl: string
  mainToken: string
}

export type DropCollectedFile = {
  name: string
  relativePath: string
  mime: string
  data: Uint8Array | ArrayBuffer
}

export type DropCollectResult = {
  files: DropCollectedFile[]
  truncated: boolean
  errors: string[]
}

export type OrchestraBridge = {
  getSettings: () => Promise<OrchestraSettings>
  setSettings: (patch: Partial<OrchestraSettings>) => Promise<OrchestraSettings>
  /** Electron main: flatten dropped OS paths (files + folders). */
  collectDropPaths?: (paths: string[]) => Promise<DropCollectResult>
}

declare global {
  interface Window {
    orchestra?: OrchestraBridge
  }
}

export {}
