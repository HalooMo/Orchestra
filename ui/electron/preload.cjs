const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('orchestra', {
  getSettings: () => ipcRenderer.invoke('settings:get'),
  setSettings: (patch) => ipcRenderer.invoke('settings:set', patch),
  collectDropPaths: (paths) => ipcRenderer.invoke('drop:collectPaths', paths),
})
