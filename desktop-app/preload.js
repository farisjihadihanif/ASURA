const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('asuraAPI', {
  window: {
    setMode: (expanded) => ipcRenderer.invoke('window:set-mode', expanded),
    closePopup: () => ipcRenderer.invoke('window:close-popup'),
    setAutoCloseLock: (locked) => ipcRenderer.invoke('window:set-auto-close-lock', locked),
    onAutoCollapsed: (callback) => ipcRenderer.on('widget:auto-collapsed', () => callback())
  },
  config: {
    get: () => ipcRenderer.invoke('config:get'),
    set: (patch) => ipcRenderer.invoke('config:set', patch)
  },
  auth: {
    getUser: () => ipcRenderer.invoke('session:get-user'),
    login: (credentials) => ipcRenderer.invoke('auth:login', credentials),
    loginGoogle: () => ipcRenderer.invoke('auth:google-login'),
    getGoogleLoginError: () => ipcRenderer.invoke('auth:google-get-error'),
    onGoogleLoginComplete: (callback) => {
      const listener = (_event, user) => callback(user);
      ipcRenderer.on('auth:google-complete', listener);
      return () => ipcRenderer.removeListener('auth:google-complete', listener);
    },
    onGoogleLoginError: (callback) => {
      const listener = (_event, message) => callback(message);
      ipcRenderer.on('auth:google-error', listener);
      return () => ipcRenderer.removeListener('auth:google-error', listener);
    },
    onGoogleOtpRequired: (callback) => {
      const listener = (_event, challenge) => callback(challenge);
      ipcRenderer.on('auth:google-otp-required', listener);
      return () => ipcRenderer.removeListener('auth:google-otp-required', listener);
    },
    logout: () => ipcRenderer.invoke('auth:logout'),
    requestRegistrationOtp: (payload) => ipcRenderer.invoke('auth:register-otp-request', payload),
    verifyRegistrationOtp: (payload) => ipcRenderer.invoke('auth:register-otp-verify', payload),
    listAccounts: () => ipcRenderer.invoke('auth:list-accounts'),
    addAccount: () => ipcRenderer.invoke('auth:add-account'),
    switchAccount: (userId) => ipcRenderer.invoke('auth:switch-account', userId)
  },
  api: {
    call: (request) => ipcRenderer.invoke('api:call', request)
  },
  email: {
    openCompose: (options) => ipcRenderer.invoke('email:open-compose', options)
  },
  printer: {
    list: () => ipcRenderer.invoke('printer:list'),
    printRequest: (options) => ipcRenderer.invoke('printer:print-request', options),
    printPdf: (options) => ipcRenderer.invoke('printer:print-pdf', options),
    savePdf: (options) => ipcRenderer.invoke('printer:save-pdf', options)
  },
  notifications: {
    show: (title, body) => ipcRenderer.invoke('notifications:show', title, body)
  },
  app: {
    quit: () => ipcRenderer.invoke('app:quit')
  }
});

