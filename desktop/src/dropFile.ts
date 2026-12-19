// Keep file messages separate from the main frame's Tauri IPC.
// WebView2 passes a reference to the original file, regardless of its size.
type DropFrame = Window & {
  chrome: {
    webview: {
      addEventListener(type: 'message', listener: (event: MessageEvent<string>) => void): void
      postMessageWithAdditionalObjects(message: string, files: File[]): void
    }
  }
}

export function droppedPath(file: File): Promise<string> {
  return new Promise((resolve) => {
    const frame = document.createElement('iframe')
    const finish = (path: string) => {
      clearTimeout(timeout)
      frame.remove()
      resolve(path)
    }
    const timeout = setTimeout(() => finish(''), 3000)
    frame.hidden = true
    frame.src = '/drop.html'
    frame.onerror = () => finish('')
    frame.onload = () => {
      try {
        const bridge = (frame.contentWindow as DropFrame).chrome.webview
        bridge.addEventListener('message', (event) => finish(event.data))
        bridge.postMessageWithAdditionalObjects('media-drop', [file])
      } catch {
        finish('')
      }
    }
    document.body.append(frame)
  })
}
