export const webApp = window.Telegram?.WebApp;
export const mini = Boolean(webApp?.initData || /(?:^#|&)tgWebApp(?:Data|Version)=/.test(location.hash));

// Never reuse the browser account or persist a launch credential in WebView storage.
let access;
export function accessToken() {
    return mini ? access : localStorage.getItem('access_token');
}

export function beginSession(token) {
    access = token;
}

export function endSession() {
    access = undefined;
    window.dispatchEvent(new Event('mini-expired'));
}
