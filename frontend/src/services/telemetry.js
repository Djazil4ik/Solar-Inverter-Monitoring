import { accessToken, mini } from './mini';
import { refreshAccess } from './api';

export function subscribe(id, onData, onStatus, onResume) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${protocol}//${window.location.host}/ws/inverter/${id}/`;
    let socket, retry, watchdog, stopped = false, attempts = 0;
    let needsRefresh = false, rejected, interrupted = false;

    function schedule() {
        if (stopped) return;
        interrupted = true;
        onStatus('disconnected');
        clearTimeout(retry);
        retry = setTimeout(connect, Math.min(30000, 1000 * 2 ** attempts++));
    }

    async function connect() {
        if (stopped || socket) return;
        clearTimeout(retry);
        if (needsRefresh) {
            try {
                await refreshAccess(rejected);
                needsRefresh = false;
            } catch {
                if (!mini && localStorage.getItem('refresh_token')) schedule();
                return;
            }
        }
        if (stopped || socket) return;
        const ws = new WebSocket(url);
        socket = ws;
        watchdog = setTimeout(() => ws.close(), 15000);
        ws.onopen = () => {
            clearTimeout(watchdog);
            if (stopped) return;
            rejected = accessToken();
            ws.send(JSON.stringify({ type: 'auth', token: rejected }));
        };
        ws.onmessage = event => {
            if (stopped || socket !== ws) return;
            const { data } = JSON.parse(event.data);
            if (data?.inverter_id !== id) return;
            attempts = 0;
            onStatus('connected');
            if (interrupted) {
                interrupted = false;
                onResume();
            }
            onData(data);
        };
        ws.onclose = ({ code }) => {
            clearTimeout(watchdog);
            socket = null;
            if (stopped) return;
            if (code === 4403) {
                stopped = true;
                onStatus('forbidden');
                return;
            }
            needsRefresh = code === 4401;
            schedule();
        };
    }

    connect();
    window.addEventListener('online', connect);
    return () => {
        stopped = true;
        window.removeEventListener('online', connect);
        clearTimeout(retry);
        clearTimeout(watchdog);
        socket?.close();
    };
}
