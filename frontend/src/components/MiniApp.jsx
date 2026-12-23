import { useEffect, useState } from 'react';
import axios from 'axios';
import { webApp, beginSession, endSession } from '../services/mini';
import Dashboard from './Dashboard';

export default function MiniApp() {
    const [state, setState] = useState('loading');
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        const controller = new AbortController();
        const expire = () => setState('expired');
        window.addEventListener('mini-expired', expire);
        document.documentElement.classList.add('mini');
        webApp?.ready();
        webApp?.expand();
        if (webApp?.isVersionAtLeast('6.1')) {
            webApp.setHeaderColor('#ffffff');
            webApp.setBackgroundColor('#f8fafc');
        }
        if (webApp?.isVersionAtLeast('7.7')) webApp.disableVerticalSwipes();
        const initData = webApp?.initData;
        if (initData) {
            axios.post('/api/telegram/auth/', { initData }, { signal: controller.signal, timeout: 12000 })
                .then(({ data }) => {
                    if (controller.signal.aborted) return;
                    if (!data.access) throw new Error();
                    beginSession(data.access);
                    setState('ready');
                })
                .catch(error => {
                    if (controller.signal.aborted) return;
                    const status = error.response?.status;
                    setState(status === 403 ? 'unlinked' : status === 401 ? 'expired' : 'error');
                });
        } else {
            window.dispatchEvent(new Event('mini-expired'));
        }
        return () => {
            controller.abort();
            window.removeEventListener('mini-expired', expire);
            document.documentElement.classList.remove('mini');
        };
    }, [attempt]);

    useEffect(() => {
        if (state !== 'ready') return;
        const timer = setTimeout(endSession, 3600_000);
        return () => clearTimeout(timer);
    }, [state]);

    if (state === 'ready') return <Dashboard />;
    const messages = {
        loading: 'Проверяем привязку Telegram…',
        unlinked: 'Войдите на сайт в браузере и выберите «Telegram → Подключить Telegram». Затем откройте дашборд из бота.',
        expired: 'Сессия недействительна. Закройте приложение и откройте его заново из меню бота.',
        error: 'Не удалось подключиться к серверу.',
    };
    return <main className="mini-gate" role="status">
        <h1>☀️ Solar Monitor</h1>
        <p>{messages[state]}</p>
        {state === 'error' && <button onClick={() => { setState('loading'); setAttempt(n => n + 1); }}>Повторить</button>}
        {state !== 'loading' && <button onClick={() => webApp?.close()}>Закрыть</button>}
    </main>;
}
