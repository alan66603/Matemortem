// Shared app state: the latest /api/status, with subscribers.

export const appState = { status: null, listeners: new Set() };

/** Subscribe to status updates; returns an unsubscribe function. */
export function onStatus(fn) {
  appState.listeners.add(fn);
  return () => appState.listeners.delete(fn);
}

export function publishStatus(status) {
  appState.status = status;
  for (const fn of appState.listeners) fn(status);
}
