// src/components/Dashboard.jsx
// Plug-and-play: структура данных точно соответствует бэкенду
//
// WS payload (tasks.py ws_payload):
//   { solar: { power, voltage, current, dailyEnergy, pv1:{voltage,current,power}, pv2:{...} },
//     battery: { soc, voltage, current, power, status },
//     grid: { power, voltage, frequency, dailyImport, dailyExport },
//     load: { power, current } }
//
// /realtime/ → плоский InverterData: pv_power, pv1_voltage, pv1_current, pv1_power,
//              pv2_voltage, pv2_current, pv2_power, battery_soc, battery_voltage,
//              battery_current, battery_power, battery_status, grid_power, grid_voltage,
//              grid_frequency, grid_daily_buy, grid_daily_sell, load_power, load_current,
//              daily_production, timestamp
//
// /history/?hours=N → массив тех же плоских полей
// /stats/?days=N   → [{ date, total_production, total_consumption, total_export, total_import }]

import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    AreaChart, Area, BarChart, Bar,
    XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer
} from 'recharts';
import {
    Sun, Battery, Zap, Activity,
    RefreshCw, LogOut, TrendingUp, TrendingDown, Minus,
    ChevronDown, AlertTriangle
} from 'lucide-react';
import { mini, webApp, endSession } from '../services/mini';
import TelegramLink from './TelegramLink';
import api from '../services/api';
import { subscribe } from '../services/telemetry';
import './Dashboard.css';
import Diagnostics from './Diagnostics';

// ─── Helpers ──────────────────────────────────────────────────────────────────

// 12h power chart: one point per minute, window is time-based (not "last N points"),
// so it stays correct whatever the polling interval is.
const HIST_HOURS = 12;


function flatToChartPoint(item) {
    const m = { ...(item.raw_metrics || {}), ...item };

    return {
        ts: new Date(m.timestamp).getTime(),
        time: new Date(m.timestamp).toLocaleTimeString("ru-RU", {
            hour: "2-digit",
            minute: "2-digit",
        }),
        solar: m.pv_total_power ?? 0,
        battery: m.battery_soc ?? 0,
        load: m.load_power ?? 0,
        grid: m.grid_power ?? 0,
    };
}


function normalizeMetrics(input) {
    const m = { ...(input?.raw_metrics || {}), ...input };
    // Offline REST rows include a default battery_soc of 0 even on grid-only
    // inverters. Only the original reading can establish battery presence.
    const reading = input?.raw_metrics ?? input;
    const pvStrings = {};

    for (const [key, value] of Object.entries(m)) {
        const match = key.match(/^(pv\d+)_(voltage|current|power)$/);

        if (!match) continue;

        const [, stringId, metric] = match;
        pvStrings[stringId] ??= {};
        pvStrings[stringId][metric] = value;
    }

    return {
        timestamp: m.timestamp,
        inverterTemp: m.inverter_temp,
        dcTemp: m.dc_temp,
        solar: {
            power: m.pv_total_power ?? 0,
            dailyEnergy: m.daily_production ?? 0,
            strings: pvStrings,
        },
        battery: {
            exists: reading?.battery_soc != null || reading?.battery_voltage != null,
            soc: m.battery_soc ?? 0,
            soh: m.battery_soh,
            temp: m.battery_temp,
            recommended: m.battery_recommended_voltage,
            voltage: m.battery_voltage ?? 0,
            current: m.battery_current ?? 0,
            power: m.battery_power ?? 0,
            status: m.battery_status ?? "idle",
        },
        grid: {
            exists: "grid_power" in m || "grid_voltage" in m,
            power: m.grid_power ?? 0,
            voltage: m.grid_voltage ?? 0,
            frequency: m.grid_frequency ?? 50,
            dailyImport: m.daily_import ?? 0,
            dailyExport: m.daily_export ?? 0,
            totalExport: m.total_export,
            totalProduction: m.total_production,
            state: m.inverter_state,

            phases: [1, 2, 3].map(n => ({
                grid: m[`grid_l${n}_voltage`],
                inverter: m[`inverter_l${n}_voltage`],
                load: m[`load_l${n}_voltage`],
                power: m[`grid_power_l${n}`],
            })),
        },
        load: {
            exists: "load_power" in m,
            power: m.load_power ?? 0,
            current: m.load_current ?? 0,
        },
    };
}

const fmt = (v, d = 1) => (v == null ? '—' : Number(v).toFixed(d));
const fmtInt = (v) => (v == null ? '—' : Math.round(v));

function battColor(status) {
    if (status === 'charging')    return '#10b981';
    if (status === 'discharging') return '#f59e0b';
    return '#94a3b8';
}

function battIcon(status) {
    if (status === 'charging')    return TrendingUp;
    if (status === 'discharging') return TrendingDown;
    return Minus;
}

function gridColor(power) {
    if (power > 50)  return '#ef4444';  // берём из сети
    if (power < -50) return '#10b981';  // отдаём в сеть
    return '#94a3b8';
}

/** Subscribes to a CSS media query. Used only for Recharts props (axis width, margins). */
function useMediaQuery(query) {
    const [matches, setMatches] = useState(
        () => typeof window !== 'undefined' && window.matchMedia(query).matches
    );
    useEffect(() => {
        const mq = window.matchMedia(query);
        const onChange = (e) => setMatches(e.matches);
        setMatches(mq.matches);
        mq.addEventListener('change', onChange);
        return () => mq.removeEventListener('change', onChange);
    }, [query]);
    return matches;
}

// ─── Sub-components ────────────────────────────────────────────────────────────

const PulsingDot = ({ color }) => (
    <span style={{
        display: 'inline-block', width: 8, height: 8, borderRadius: '50%',
        background: color, boxShadow: `0 0 0 3px ${color}30`,
        animation: 'pulse 2s ease-in-out infinite'
    }} />
);

const StatCard = ({ icon: Icon, label, value, unit, color, sub, accent }) => (
    <div className="stat-card" style={{
        background: '#fff', borderRadius: 16,
        border: '1px solid #f1f5f9',
        borderLeft: `4px solid ${accent || color}`,
        display: 'flex', flexDirection: 'column', gap: 4,
        boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
    }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
            <div style={{
                width: 32, height: 32, borderRadius: 8, flexShrink: 0,
                background: `${color}18`,
                display: 'flex', alignItems: 'center', justifyContent: 'center'
            }}>
                <Icon size={16} color={color} />
            </div>
            <span className="stat-card__label" style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', color: '#94a3b8', textTransform: 'uppercase' }}>
                {label}
            </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'baseline', flexWrap: 'wrap', gap: 4 }}>
            <span className="stat-card__value" style={{ fontWeight: 800, color: '#1e293b', letterSpacing: '-0.02em' }}>{value}</span>
            {unit && <span style={{ fontSize: 12, fontWeight: 600, color: '#94a3b8' }}>{unit}</span>}
        </div>
        {sub && <div className="stat-card__sub" style={{ fontSize: 11, color: '#cbd5e1', marginTop: 2 }}>{sub}</div>}
    </div>
);

const StringCard = ({ title, voltage, current, power, color }) => (
    <div style={{
        background: '#fff', borderRadius: 14, padding: '16px 18px',
        border: '1px solid #f1f5f9', borderTop: `3px solid ${color}`,
        boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
    }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
            <Sun size={14} color={color} />
            <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', color: '#94a3b8', textTransform: 'uppercase' }}>
                {title}
            </span>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, textAlign: 'center' }}>
            {[
                { v: fmt(voltage, 1), u: 'В' },
                { v: fmt(current, 1), u: 'А' },
                { v: fmtInt(power),   u: 'Вт' },
            ].map(({ v, u }, i) => (
                <div key={i}>
                    <div style={{ fontSize: 20, fontWeight: 800, color: '#1e293b', letterSpacing: '-0.02em' }}>{v}</div>
                    <div style={{ fontSize: 11, color: '#94a3b8', fontWeight: 600 }}>{u}</div>
                </div>
            ))}
        </div>
    </div>
);

const BatteryGauge = ({ soc, status, voltage, current, power, soh, temp, recommended }) => {
    const readings = [
        ['Состояние АКБ (SOH)', soh, '%', 0],
        ['Температура АКБ', temp, '°C', 1],
        ['Напряжение заряда по BMS', recommended, 'В', 1],
    ].filter(([, value]) => Number.isFinite(value));
    const color = battColor(status);
    const BattIcon = battIcon(status);
    return (
        <div style={{
            background: '#fff', borderRadius: 16, padding: '20px 22px',
            border: '1px solid #f1f5f9',
            boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
        }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 14 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <div style={{ width: 32, height: 32, borderRadius: 8, background: `${color}18`, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <Battery size={16} color={color} />
                    </div>
                    <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', color: '#94a3b8', textTransform: 'uppercase' }}>Батарея</span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 10px', borderRadius: 20, background: `${color}18` }}>
                    <BattIcon size={12} color={color} />
                    <span style={{ fontSize: 11, fontWeight: 700, color, textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                        {status === 'charging' ? 'Заряд' : status === 'discharging' ? 'Разряд' : 'Простой'}
                    </span>
                </div>
            </div>
            {/* SOC bar */}
            <div style={{ marginBottom: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                    <span style={{ fontSize: 11, color: '#94a3b8' }}>Заряд</span>
                    <span style={{ fontSize: 24, fontWeight: 800, color: '#1e293b', letterSpacing: '-0.02em' }}>{fmtInt(soc)}<span style={{ fontSize: 13, fontWeight: 600, color: '#94a3b8' }}>%</span></span>
                </div>
                <div style={{ height: 8, background: '#f1f5f9', borderRadius: 99, overflow: 'hidden' }}>
                    <div style={{
                        height: '100%', width: `${Math.min(soc, 100)}%`,
                        background: color, borderRadius: 99,
                        transition: 'width 0.8s ease'
                    }} />
                </div>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, borderTop: '1px solid #f1f5f9', paddingTop: 12 }}>
                {[
                    { v: fmt(voltage, 2), u: 'В' },
                    { v: fmt(current, 2), u: 'А' },
                    { v: fmtInt(power),   u: 'Вт' },
                ].map(({ v, u }, i) => (
                    <div key={i} style={{ textAlign: 'center' }}>
                        <div style={{ fontSize: 16, fontWeight: 700, color: '#1e293b' }}>{v}</div>
                        <div style={{ fontSize: 11, color: '#94a3b8' }}>{u}</div>
                    </div>
                ))}
            </div>
            {readings.length > 0 && (
                <dl className="battery-readings">
                    {readings.map(([label, value, unit, digits]) => (
                        <div key={label}><dt>{label}</dt><dd>{fmt(value, digits)} {unit}</dd></div>
                    ))}
                </dl>
            )}
        </div>
    );
};

const deyeStates = ['Ожидание', 'Самотестирование', 'Подключён к сети', 'Предупреждение', 'Ошибка'];

const GridCard = ({ power, voltage, dailyImport, dailyExport, totalExport, totalProduction, state, live }) => {
    const color = gridColor(power);
    const isExporting = power < -50;
    const isImporting = power > 50;
    return (
        <div style={{
            background: '#fff', borderRadius: 16, padding: '20px 22px',
            border: '1px solid #f1f5f9',
            boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
        }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 14 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <div style={{ width: 32, height: 32, borderRadius: 8, background: `${color}18`, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <Zap size={16} color={color} />
                    </div>
                    <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', color: '#94a3b8', textTransform: 'uppercase' }}>Сеть</span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, padding: '4px 10px', borderRadius: 20, background: `${color}18` }}>
                    {isImporting ? <TrendingDown size={12} color={color} /> : isExporting ? <TrendingUp size={12} color={color} /> : <Minus size={12} color={color} />}
                    <span style={{ fontSize: 11, fontWeight: 700, color, textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                        {isImporting ? 'Потребление' : isExporting ? 'Экспорт' : 'Баланс'}
                    </span>
                </div>
            </div>
            {state != null && (
                <div style={{ fontSize: 13, color: '#475569', marginBottom: 8 }}>
                    {live ? (deyeStates[state] ?? `Код состояния: ${state}`) : 'Нет свежих данных о сети'}
                </div>
            )}
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 4, marginBottom: 14 }}>
                <span style={{ fontSize: 28, fontWeight: 800, color, letterSpacing: '-0.02em' }}>{fmtInt(Math.abs(power))}</span>
                <span style={{ fontSize: 12, fontWeight: 600, color: '#94a3b8' }}>Вт</span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, borderTop: '1px solid #f1f5f9', paddingTop: 12 }}>
                <div style={{ textAlign: 'center' }}>
                    <div style={{ fontSize: 16, fontWeight: 700, color: '#1e293b' }}>{fmt(voltage, 1)}</div>
                    <div style={{ fontSize: 11, color: '#94a3b8' }}>В</div>
                </div>
                <div style={{ textAlign: 'center' }}>
                    <div style={{ fontSize: 16, fontWeight: 700, color: '#ef4444' }}>{fmt(dailyImport, 1)}</div>
                    <div style={{ fontSize: 11, color: '#94a3b8' }}>Куплено кВт⋅ч</div>
                </div>
                <div style={{ textAlign: 'center' }}>
                    <div style={{ fontSize: 16, fontWeight: 700, color: '#10b981' }}>{fmt(dailyExport, totalExport != null ? 2 : 1)}</div>
                    <div style={{ fontSize: 11, color: '#94a3b8' }}>Продано кВт⋅ч</div>
                </div>
            </div>
            {(totalProduction != null || totalExport != null) && (
                <div style={{ borderTop: '1px solid #f1f5f9', paddingTop: 12, marginTop: 12,
                    display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: 8,
                    fontSize: 13, color: '#475569' }}>
                    {totalProduction != null && <span>Выработано всего <b>{fmt(totalProduction)} кВт·ч</b></span>}
                    {totalExport != null && <span>Продано всего <b>{fmt(totalExport)} кВт·ч</b></span>}
                </div>
            )}
        </div>
    );
};

const EquipmentDetails = ({ data }) => {
    const temperatures = [
        ['Инвертор', data.inverterTemp], ['DC', data.dcTemp],
    ].filter(([, value]) => Number.isFinite(value));
    const phases = data.grid.phases;
    const rows = [
        ['Сеть, В', 'grid', 1], ['Инвертор, В', 'inverter', 1],
        ['Нагрузка, В', 'load', 1], ['Мощность сети, Вт', 'power', 0],
    ].filter(([, key]) => phases.some(phase => Number.isFinite(phase[key])));
    if (!temperatures.length && !rows.length) return null;

    const values = (
        <span className="equipment-temperatures">
            {temperatures.map(([label, value]) => (
                <span key={label}>{label} <b>{fmt(value)} °C</b></span>
            ))}
        </span>
    );
    if (!rows.length) return <div className="equipment-details equipment-single">{values}</div>;

    return (
        <details className="equipment-details">
            <summary>
                <span>Показания по фазам</span>
                {values}
            </summary>
            <table aria-label="Показания по фазам">
                    <thead><tr><th scope="col">Параметр</th>
                        {phases.map((_, i) => <th scope="col" key={i}>L{i + 1}</th>)}
                    </tr></thead>
                    <tbody>{rows.map(([label, key, digits]) => (
                        <tr key={key}>
                            <th scope="row">{label}</th>
                            {phases.map((phase, i) => <td key={i}>{fmt(phase[key], digits)}</td>)}
                        </tr>
                    ))}</tbody>
            </table>
        </details>
    );
};

const CustomTooltip = ({ active, payload, label }) => {
    if (!active || !payload?.length) return null;
    return (
        <div style={{
            background: '#fff', border: '1px solid #f1f5f9', borderRadius: 10,
            padding: '10px 14px', fontSize: 12, boxShadow: '0 4px 16px rgba(0,0,0,0.08)',
            maxWidth: 'min(260px, 80vw)', overflowWrap: 'anywhere'
        }}>
            <div style={{ fontWeight: 700, color: '#64748b', marginBottom: 6 }}>{label}</div>
            {payload.map((p, i) => (
                <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 2 }}>
                    <div style={{ width: 8, height: 8, borderRadius: 2, background: p.color }} />
                    <span style={{ color: '#64748b' }}>{p.name}:</span>
                    <span style={{ fontWeight: 700, color: '#1e293b' }}>{Math.round(p.value)}</span>
                </div>
            ))}
        </div>
    );
};

// ─── Main Dashboard ────────────────────────────────────────────────────────────

const Dashboard = () => {
    const navigate = useNavigate();
    const [inverters, setInverters]           = useState([]);
    const [selected, setSelected]             = useState(null);
    const [rt, setRt]                         = useState(null);       // вложенный (WS-формат)
    const [histData, setHistData]             = useState([]);         // для графика
    const [statsData, setStatsData]           = useState([]);         // EnergyStats
    const [wsStatus, setWsStatus]             = useState('disconnected');
    const [loading, setLoading]               = useState(true);
    const [lastUpdate, setLastUpdate]         = useState(null);


    const [pending, setPending] = useState(true);
    const [revision, setRevision] = useState(null);
    const [hasDiagnostics, setHasDiagnostics] = useState(false);
    const [fresh, setFresh] = useState(false);
    const latestTime = useRef(0);
    const expiry = useRef(null);
    const live = fresh && wsStatus === 'connected';
    const streamLost = ['error', 'disconnected'].includes(wsStatus);

    const acceptReading = useCallback((sample, online, ttl) => {
        const ts = Date.parse(sample.timestamp);
        if (!Number.isFinite(ts) || ts <= latestTime.current) return;
        latestTime.current = ts;
        setPending(false);
        const metrics = sample.raw_metrics ?? sample;
        setHasDiagnostics('battery_fault_flags' in metrics || 'battery_alarm_flags' in metrics
            || Object.keys(metrics).some(key => /^deye_flags_10[1-6]$/.test(key)));
        setRt(normalizeMetrics(sample));
        setLastUpdate(new Date(ts));
        clearTimeout(expiry.current);
        const remaining = Math.min(ttl * 1000, ts + ttl * 1000 - Date.now());
        setFresh(online && remaining > 0);
        if (online && remaining > 0) {
            expiry.current = setTimeout(() => setFresh(false), remaining);
        }
    }, []);

    // Chart props that CSS can't control (Recharts takes numbers, not stylesheets)
    const isNarrow    = useMediaQuery('(max-width: 640px)');
    const axisTick    = { fontSize: isNarrow ? 10 : 11, fill: '#94a3b8' };
    const yAxisWidth  = isNarrow ? 44 : 60; // 60 is the Recharts default
    const chartMargin = isNarrow
        ? { top: 4, right: 4, bottom: 0, left: 0 }
        : { top: 4, right: 8, bottom: 0, left: -16 };
    const xTickGap    = isNarrow ? 28 : 5;  // 5 is the Recharts default

    // ── Fetch inverters ──────────────────────────────────────────────────────
    useEffect(() => {
        api.get('/inverters/')
            .then(r => {
                setInverters(r.data);
                if (r.data.length > 0) setSelected(r.data[0]);
            })
            .catch(console.error)
            .finally(() => setLoading(false));
    }, []);

    // ── On inverter change: fetch REST + connect WS ──────────────────────────
    useEffect(() => {
        if (!selected) return;
        const id = selected.id;
        let active = true;
        latestTime.current = 0;
        setPending(true);
        setFresh(false);
        setWsStatus('connecting');
        setLastUpdate(null);
        setRt(null);
        setRevision(null);
        setHasDiagnostics(false);
        setHistData([]);
        setStatsData([]);

        const addMinutes = rows => setHistData(prev => {
            const points = new Map(prev.map(point => [point.ts, point]));
            for (const row of rows) {
                const point = flatToChartPoint(row);
                points.set(point.ts, point);
            }
            const cutoff = Date.now() - HIST_HOURS * 3600 * 1000;
            return [...points.values()].filter(point => point.ts >= cutoff)
                .sort((a, b) => a.ts - b.ts);
        });

        api.get(`/inverters/${id}/realtime/`).then(({ data }) => {
            if (active) acceptReading(data, data.online, data.ttl);
        }).catch(console.error).finally(() => { if (active) setPending(false); });
        const syncHistory = () => {
            api.get(`/inverters/${id}/history/?hours=${HIST_HOURS}`).then(({ data }) => {
                if (active) addMinutes(data);
            }).catch(console.error);
            api.get(`/inverters/${id}/stats/?days=7`).then(({ data }) => {
                if (active) setStatsData(data.reverse());
            }).catch(console.error);
        };
        syncHistory();
        const unsubscribe = subscribe(id, data => {
            if (data.diagnostic_revision != null) setRevision(data.diagnostic_revision);
            if (data.minute) addMinutes([data.minute]);
            else if (data.metrics) {
                acceptReading({ ...data.metrics, timestamp: data.timestamp }, true, data.ttl);
            }
        }, setWsStatus, syncHistory);
        return () => {
            active = false;
            clearTimeout(expiry.current);
            unsubscribe();
        };
    }, [selected, acceptReading]);

    const handleLogout = () => {
        if (mini) {
            endSession();
            webApp.close();
            return;
        }
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        navigate('/login');
    };

    // ── Loading ──────────────────────────────────────────────────────────────
    if (loading || (selected && pending)) return (
        <div className="dash-state" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#f8fafc' }}>
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16 }}>
                <RefreshCw size={40} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />
                <span style={{ color: '#94a3b8', fontSize: 14 }}>Загрузка...</span>
            </div>
        </div>
    );

    const diagnostics = selected && (
        <Diagnostics key={selected.id} id={selected.id} revision={revision}
            fresh={fresh && hasDiagnostics} supported={hasDiagnostics} />
    );

    if (!rt) return (
        <div className="dash-state" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#f8fafc', flexDirection: 'column', gap: 12 }}>
            {inverters.length > 1 && (
                <select value={selected?.id} onChange={e => setSelected(inverters.find(i => i.id === +e.target.value))}>
                    {inverters.map(inv => <option key={inv.id} value={inv.id}>{inv.name}</option>)}
                </select>
            )}
            {diagnostics}
            <AlertTriangle size={36} color="#f59e0b" />
            <span style={{ color: '#64748b', fontSize: 15 }}>{selected ? 'OFFLINE · Нет показаний' : 'Нет доступных инверторов'}</span>
            <span style={{ color: '#94a3b8', fontSize: 12 }}>Проверьте, активен ли инвертор и запущен ли сервис опроса</span>
        </div>
    );

    const { solar, battery, grid, load } = rt;

    return (
        <div className="dash">
            <style>{`
                @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.4} }
                @keyframes spin  { from{transform:rotate(0deg)} to{transform:rotate(360deg)} }
                * { box-sizing: border-box; margin: 0; padding: 0; }
            `}</style>

            {/* ── Header ── */}
            <header className="dash-header">
                <div className="dash-brand">
                    <div className="dash-brand__icon" style={{ width: 36, height: 36, borderRadius: 10, background: 'linear-gradient(135deg, #f59e0b, #f97316)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <Sun size={18} color="#fff" />
                    </div>
                    <div className="dash-brand__text">
                        <h1 className="dash-title">
                            {selected?.name || 'Solar Monitor'}
                        </h1>
                        <p className="dash-subtitle">
                            S/N: {selected?.serial_number}
                            {lastUpdate && ` · Обновлено ${lastUpdate.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`}
                        </p>
                    </div>
                </div>

                <div className="dash-actions">
                    {/* Inverter select */}
                    {inverters.length > 1 && (
                        <div className="dash-select-wrap">
                            <select
                                className="dash-select"
                                value={selected?.id || ''}
                                onChange={e => setSelected(inverters.find(i => i.id === +e.target.value))}
                                style={{
                                    appearance: 'none', background: '#f8fafc', border: '1px solid #e2e8f0',
                                    borderRadius: 8, padding: '8px 32px 8px 12px',
                                    fontWeight: 600, color: '#374151', cursor: 'pointer', outline: 'none'
                                }}
                            >
                                {inverters.map(inv => <option key={inv.id} value={inv.id}>{inv.name}</option>)}
                            </select>
                            <ChevronDown size={14} color="#94a3b8" style={{ position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)', pointerEvents: 'none' }} />
                        </div>
                    )}

                    {/* WS status */}
                    <div className="dash-status" style={{
                        display: 'flex', alignItems: 'center', gap: 8, padding: '8px 14px',
                        borderRadius: 99, fontSize: 11, fontWeight: 700, letterSpacing: '0.05em',
                        background: live ? '#ecfdf5' : '#fef2f2',
                        color:      live ? '#059669'  : '#dc2626',
                    }}>
                        <PulsingDot color={live ? '#10b981' : '#ef4444'} />
                        {live ? 'LIVE' : wsStatus === 'forbidden' ? 'НЕТ ДОСТУПА' : streamLost ? 'НЕТ СВЯЗИ' : fresh ? 'СИНХРОНИЗАЦИЯ' : 'OFFLINE'}
                    </div>

                    {!mini && <TelegramLink />}
                    {/* Logout */}
                    <button
                        className="dash-logout"
                        onClick={handleLogout}
                        style={{
                            display: 'flex', alignItems: 'center', gap: 6, padding: '8px 14px',
                            background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 8,
                            fontSize: 13, fontWeight: 600, color: '#64748b', cursor: 'pointer',
                            transition: 'all 0.15s'
                        }}
                        onMouseEnter={e => { e.currentTarget.style.background = '#fef2f2'; e.currentTarget.style.color = '#dc2626'; e.currentTarget.style.borderColor = '#fecaca'; }}
                        onMouseLeave={e => { e.currentTarget.style.background = '#f8fafc'; e.currentTarget.style.color = '#64748b'; e.currentTarget.style.borderColor = '#e2e8f0'; }}
                    >
                        <LogOut size={14} />
                        {mini ? 'Закрыть' : 'Выйти'}
                    </button>
                </div>
            </header>

            {/* ── Content ── */}
            <main className="dash-main">
                {diagnostics}

                {/* Row 1: PV Strings */}
                <div className="dash-grid dash-grid--strings">
                    {Object.entries(solar.strings).map(([id, values], index) => (
                        <StringCard
                            key={id}
                            title={`Стринг ${id.replace("pv", "")} (${id.toUpperCase()})`}
                            voltage={values.voltage}
                            current={values.current}
                            power={values.power}
                            color={["#f59e0b", "#f97316", "#eab308", "#fb7185"][index % 4]}
                        />
                    ))}
                </div>

                {/* Row 2: Main stat cards */}
                <div className="dash-grid dash-grid--stats">
                    <StatCard
                        icon={Sun}
                        label="Солнце сейчас"
                        value={fmtInt(solar.power)}
                        unit="Вт"
                        color="#f59e0b"
                        sub={`Выработано сегодня: ${fmt(solar.dailyEnergy, 1)} кВт·ч`}
                    />
                    <StatCard
                        icon={Activity}
                        label="Нагрузка"
                        value={fmtInt(load.power)}
                        unit="Вт"
                        color="#6366f1"
                        sub={`Ток: ${fmt(load.current, 1)} А`}
                    />
                    <StatCard
                        icon={TrendingDown}
                        label="Куплено из сети"
                        value={fmt(grid.dailyImport, 1)}
                        unit="кВт·ч"
                        color="#ef4444"
                        sub={`Сетевое напряжение: ${fmt(grid.voltage, 1)} В`}
                    />
                    <StatCard
                        icon={TrendingUp}
                        label="Продано в сеть"
                        value={fmt(grid.dailyExport, grid.totalExport != null ? 2 : 1)}
                        unit="кВт·ч"
                        color="#10b981"
                        sub={`Частота: ${fmt(grid.frequency, 2)} Гц`}
                    />
                </div>

                {/* Row 3: Battery + Grid */}
                <div className="dash-grid dash-grid--panels">
                    {battery.exists && (
                        <BatteryGauge {...battery} />
                    )}

                    {grid.exists && (
                        <GridCard
                            power={grid.power}
                            voltage={grid.voltage}
                            totalProduction={grid.totalProduction}
                            totalExport={grid.totalExport}
                            state={grid.state}
                            live={live}
                            dailyImport={grid.dailyImport}
                            dailyExport={grid.dailyExport}
                        />
                    )}

                </div>

                <EquipmentDetails data={rt} />

                {/* Row 4: Power chart (12h) */}
                <div className="dash-chart-card">
                    <div className="dash-chart-head">
                        <h2 className="dash-chart-title">График мощности (12 часов)</h2>
                        <div className="dash-legend">
                            {[
                                { color: '#f59e0b', label: 'Солнце' },
                                { color: '#6366f1', label: 'Нагрузка' },
                                { color: '#ef4444', label: 'Сеть' },
                            ].map(({ color, label }) => (
                                <div key={label} className="dash-legend__item">
                                    <div className="dash-legend__swatch" style={{ background: color }} />
                                    <span style={{ color: '#64748b', fontWeight: 500 }}>{label}</span>
                                </div>
                            ))}
                        </div>
                    </div>
                    <div className="dash-chart-body dash-chart-body--power">
                        {histData.length > 0 ? (
                            <ResponsiveContainer width="100%" height="100%">
                                <AreaChart data={histData} margin={chartMargin}>
                                    <defs>
                                        {[
                                            { id: 'solar', color: '#f59e0b' },
                                            { id: 'load',  color: '#6366f1' },
                                            { id: 'grid',  color: '#ef4444' },
                                        ].map(({ id, color }) => (
                                            <linearGradient key={id} id={`grad-${id}`} x1="0" y1="0" x2="0" y2="1">
                                                <stop offset="5%"  stopColor={color} stopOpacity={0.15} />
                                                <stop offset="95%" stopColor={color} stopOpacity={0.01} />
                                            </linearGradient>
                                        ))}
                                    </defs>
                                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f1f5f9" />
                                    <XAxis dataKey="time" tick={axisTick} axisLine={false} tickLine={false} minTickGap={xTickGap} />
                                    <YAxis tick={axisTick} axisLine={false} tickLine={false} unit=" Вт" width={yAxisWidth} />
                                    <Tooltip content={<CustomTooltip />} />
                                    <Area type="monotone" dataKey="solar" stroke="#f59e0b" strokeWidth={2} fill="url(#grad-solar)" name="Солнце" dot={false} />
                                    <Area type="monotone" dataKey="load"  stroke="#6366f1" strokeWidth={2} fill="url(#grad-load)"  name="Нагрузка" dot={false} />
                                    <Area type="monotone" dataKey="grid"  stroke="#ef4444" strokeWidth={2} fill="url(#grad-grid)"  name="Сеть" dot={false} />
                                </AreaChart>
                            </ResponsiveContainer>
                        ) : (
                            <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#94a3b8', gap: 8 }}>
                                <RefreshCw size={16} style={{ animation: 'spin 1s linear infinite' }} />
                                <span style={{ fontSize: 13 }}>Загрузка истории...</span>
                            </div>
                        )}
                    </div>
                </div>

                {/* Row 5: 7-day energy stats */}
                {statsData.length > 0 && (
                    <div className="dash-chart-card">
                        <div className="dash-chart-head">
                            <h2 className="dash-chart-title">Энергия за 7 дней</h2>
                            <div className="dash-legend">
                                {[
                                    { color: '#f59e0b', label: 'Выработка' },
                                    { color: '#6366f1', label: 'Потребление' },
                                    { color: '#10b981', label: 'Экспорт' },
                                    { color: '#ef4444', label: 'Импорт' },
                                ].map(({ color, label }) => (
                                    <div key={label} className="dash-legend__item">
                                        <div className="dash-legend__swatch" style={{ background: color }} />
                                        <span style={{ color: '#64748b', fontWeight: 500 }}>{label}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                        <div className="dash-chart-body dash-chart-body--bars">
                            <ResponsiveContainer width="100%" height="100%">
                                <BarChart
                                    data={statsData.map(s => ({
                                        date:    new Date(s.date).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }),
                                        prod:    +(s.total_production   ?? 0).toFixed(1),
                                        cons:    +(s.total_consumption  ?? 0).toFixed(1),
                                        exp:     +(s.total_export       ?? 0).toFixed(1),
                                        imp:     +(s.total_import       ?? 0).toFixed(1),
                                    }))}
                                    margin={chartMargin}
                                    barGap={2}
                                >
                                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f1f5f9" />
                                    <XAxis dataKey="date" tick={axisTick} axisLine={false} tickLine={false} minTickGap={xTickGap} />
                                    <YAxis tick={axisTick} axisLine={false} tickLine={false} unit=" кВт" width={yAxisWidth} />
                                    <Tooltip content={<CustomTooltip />} />
                                    <Bar dataKey="prod" name="Выработка"   fill="#f59e0b" radius={[4,4,0,0]} maxBarSize={28} />
                                    <Bar dataKey="cons" name="Потребление" fill="#6366f1" radius={[4,4,0,0]} maxBarSize={28} />
                                    <Bar dataKey="exp"  name="Экспорт"     fill="#10b981" radius={[4,4,0,0]} maxBarSize={28} />
                                    <Bar dataKey="imp"  name="Импорт"      fill="#ef4444" radius={[4,4,0,0]} maxBarSize={28} />
                                </BarChart>
                            </ResponsiveContainer>
                        </div>
                    </div>
                )}

            </main>
        </div>
    );
};

export default Dashboard;