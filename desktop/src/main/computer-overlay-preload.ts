import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('cowOverlay', {
  onActivity: (callback: (activity: unknown) => void) => {
    ipcRenderer.on('computer-activity', (_event, activity) => callback(activity))
  },
  stop: () => ipcRenderer.send('computer-overlay-stop'),
  setInteractive: (on: boolean) => ipcRenderer.send('computer-overlay-interactive', !!on),
})
