import { useEffect, useState } from 'react';
import { AlertTriangle, History } from 'lucide-react';
import api from '../services/api';
import './Diagnostics.css';

const date = new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Asia/Tashkent',
});
const stamp = event => date.format(new Date(event.observed_at));
const faultNames = {
    F07: 'Плавный пуск DC/DC',
    F10: 'Вспомогательное питание',
    F13: 'Смена режима работы',
    F18: 'Перегрузка по току AC',
    F20: 'Перегрузка по току DC',
};

function label(event) {
    const kind = event.severity === 'fault' ? 'Ошибка' : 'Предупреждение';
    if (!event.register) return `${kind} BMS`;
    const name = faultNames[event.code];
    return `${kind} Deye · ${event.code}${name ? ' · ' + name : ''}`;
}

export default function Diagnostics({ id, revision, fresh, supported }) {
    const [journal, setJournal] = useState(null);
    const [error, setError] = useState(false);
    const [retry, setRetry] = useState(0);
    const [busy, setBusy] = useState(false);
    const url = `/inverters/${id}/diagnostics/`;

    useEffect(() => {
        let active = true;
        const load = () => api.get(url).then(({ data }) => {
            if (!active) return;
            setJournal(data);
            setError(false);
        }).catch(() => { if (active) setError(true); });
        load();
        const timer = setInterval(load, 60000);
        return () => { active = false; clearInterval(timer); };
    }, [url, revision, retry]);

    async function more() {
        const cursor = journal.next_before;
        setBusy(true);
        try {
            const { data } = await api.get(url, { params: { before: cursor } });
            setJournal(old => old.next_before !== cursor ? old : {
                ...old, events: [...old.events, ...data.events], next_before: data.next_before,
            });
            setError(false);
        } catch {
            setError(true);
        } finally {
            setBusy(false);
        }
    }

    if (!journal && !error) return null;
    if (!supported && !journal?.events.length && !error) return null;
    return (
        <section className="diagnostics" aria-label="Диагностика оборудования">
            {error && <div className="diag-notice" role="status">
                Не удалось обновить журнал. <button onClick={() => setRetry(v => v + 1)}>Повторить</button>
            </div>}
            <div aria-live="polite">
                {journal?.active.map(event => (
                    <div key={event.id} className={`diag-notice diag-${event.severity}`}>
                        <AlertTriangle size={20} aria-hidden="true" />
                        <div>
                            <strong>{label(event)} · {event.mask} · {event.register && `регистр ${event.register}, `}бит {event.bit}</strong>
                            <div>Обнаружено {stamp(event)} (Ташкент)</div>
                            {(!fresh || error) && <div>Нет свежего подтверждения состояния</div>}
                        </div>
                    </div>
                ))}
            </div>
            {journal && <details>
                <summary><History size={16} /> Журнал диагностики
                    <span>{journal.active.length ? `Открыто · ${journal.active.length}` : 'Нет открытых событий'}</span>
                </summary>
                <div className="diag-history">
                    <small>Время наблюдения · Ташкент</small>
                    {!journal.events.length && <p>Событий пока нет.</p>}
                    {journal.events.map(event => (
                        <div key={event.id} className="diag-row">
                            <time dateTime={event.observed_at}>{stamp(event)}</time>
                            <span>{label(event)} · {event.mask}</span>
                            {event.type === 'diagnostic.recovered'
                                ? <strong className="diag-ok">Восстановлено</strong>
                                : <strong>Обнаружено</strong>}
                        </div>
                    ))}
                    {journal.next_before && <button disabled={busy} onClick={more}>Показать ещё</button>}
                </div>
            </details>}
        </section>
    );
}
