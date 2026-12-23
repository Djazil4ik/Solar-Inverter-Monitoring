import { useRef, useState } from 'react';
import api from '../services/api';
import './TelegramLink.css';

export default function TelegramLink() {
    const dialog = useRef(null);
    const [accounts, setAccounts] = useState([]);
    const [url, setUrl] = useState('');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');

    async function request(action) {
        setBusy(true);
        setError('');
        setUrl('');
        try {
            if (action === 'link') {
                const { data } = await api.post('/telegram/');
                setUrl(data.url);
            } else {
                if (typeof action === 'number') await api.delete(`/telegram/${action}/`);
                const { data } = await api.get('/telegram/');
                setAccounts(data);
            }
        } catch (err) {
            setError(err.response?.status === 503 ? 'Бот временно недоступен.' : 'Не удалось выполнить запрос. Попробуйте снова.');
        } finally {
            setBusy(false);
        }
    }

    return <>
        <button className="tg-toggle" disabled={busy} onClick={() => {
            setAccounts([]);
            dialog.current.showModal();
            request('list');
        }}>Telegram</button>
        <dialog className="tg-dialog" ref={dialog} aria-label="Подключение Telegram" onClose={() => setUrl('')}>
            <button className="tg-close" aria-label="Закрыть" onClick={() => dialog.current.close()}>×</button>
            <h2>Telegram</h2>
            <p>Подключённые аккаунты видят список ваших инверторов.</p>
            {accounts.map(account => <div className="tg-row" key={account.id}>
                <span>ID {account.telegram_id}</span>
                <button disabled={busy} onClick={() => {
                    if (window.confirm('Отключить этот Telegram от мониторинга?')) request(account.id);
                }}>Отключить</button>
            </div>)}
            {error && <p role="alert">{error}</p>}
            {busy && <p role="status">Загрузка…</p>}
            {url && <>
                <p>Ссылка действует 5 минут. Не пересылайте её. В Telegram нажмите «Запустить», затем обновите список здесь.</p>
                <a href={url} target="_blank" rel="noreferrer">Открыть Telegram ↗</a>
            </>}
            <div className="tg-row">
                <button disabled={busy} onClick={() => request('link')}>{url ? 'Новая ссылка' : 'Подключить Telegram'}</button>
                <button disabled={busy} onClick={() => request('list')}>Обновить</button>
            </div>
        </dialog>
    </>;
}
