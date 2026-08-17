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
    LineChart, Line, AreaChart, Area, BarChart, Bar,
    XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend
} from 'recharts';
import {
    Sun, Battery, Zap, Activity, Wifi, WifiOff,
    RefreshCw, LogOut, TrendingUp, TrendingDown, Minus,
    ChevronDown, AlertTriangle
} from 'lucide-react';
import api from '../services/api';

// ─── WS base URL ──────────────────────────────────────────────────────────────

const getWsBaseUrl = () => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.hostname; // Возьмет текущий IP/домен (не localhost)
    const port = '8001'; // Порт твоего Django/Daphne/Uvicorn
    return `${protocol}//${host}:${port}/ws`;
};

// const WS_BASE_URL = getWsBaseUrl();

const isNgrok = window.location.host.includes('ngrok-free.app');
const WS_BASE_URL = isNgrok
    ? `wss://${window.location.host}/ws`
    : getWsBaseUrl();

// ─── Helpers ──────────────────────────────────────────────────────────────────

/** Конвертирует плоский InverterData (REST) в вложенный формат (WS-совместимый) */
function flatToNested(flat) {
    if (!flat) return null;

    // REST: специфические метрики могут лежать в raw_metrics.
    // WebSocket: flat уже является metrics.
    const m = { ...(flat.raw_metrics || {}), ...flat };

    return {
        timestamp: m.timestamp,
        solar: {
            power: m.pv_total_power ?? 0,
            dailyEnergy: m.daily_production ?? 0,
            pv1: {
                voltage: m.pv1_voltage ?? 0,
                current: m.pv1_current ?? 0,
                power: m.pv1_power ?? 0,
            },
            pv2: {
                voltage: m.pv2_voltage ?? 0,
                current: m.pv2_current ?? 0,
                power: m.pv2_power ?? 0,
            },
        },
        battery: {
            soc: m.battery_soc ?? 0,
            voltage: m.battery_voltage ?? 0,
            current: m.battery_current ?? 0,
            power: m.battery_power ?? 0,
            status: m.battery_status ?? "idle",
        },
        grid: {
            power: m.grid_power ?? 0,
            voltage: m.grid_voltage ?? 0,
            frequency: m.grid_frequency ?? 50,
            dailyImport: m.daily_import ?? m.grid_daily_buy ?? 0,
            dailyExport: m.daily_export ?? m.grid_daily_sell ?? 0,
            status: (m.grid_voltage ?? 0) > 50 ? "connected" : "offline",
        },
        load: {
            power: m.load_power ?? 0,
            current: m.load_current ?? 0,
        },
    };
}

function flatToChartPoint(item) {
    const m = { ...(item.raw_metrics || {}), ...item };

    return {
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
        solar: {
            power: m.pv_total_power ?? 0,
            dailyEnergy: m.daily_production ?? 0,
            strings: pvStrings,
        },
        battery: {
            exists: "battery_soc" in m || "battery_voltage" in m,
            soc: m.battery_soc ?? 0,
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

            phases: [
                {
                    name: "L1",
                    voltage: m.grid_l1_voltage,
                    power: m.grid_power_l1,
                },
                {
                    name: "L2",
                    voltage: m.grid_l2_voltage,
                    power: m.grid_power_l2,
                },
                {
                    name: "L3",
                    voltage: m.grid_l3_voltage,
                    power: m.grid_power_l3,
                },
            ].filter(phase => phase.voltage != null || phase.power != null),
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

// ─── Sub-components ────────────────────────────────────────────────────────────

const PulsingDot = ({ color }) => (
    <span style={{
        display: 'inline-block', width: 8, height: 8, borderRadius: '50%',
        background: color, boxShadow: `0 0 0 3px ${color}30`,
        animation: 'pulse 2s ease-in-out infinite'
    }} />
);

const StatCard = ({ icon: Icon, label, value, unit, color, sub, accent }) => (
    <div style={{
        background: '#fff', borderRadius: 16, padding: '20px 22px',
        border: '1px solid #f1f5f9',
        borderLeft: `4px solid ${accent || color}`,
        display: 'flex', flexDirection: 'column', gap: 4,
        boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
    }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
            <div style={{
                width: 32, height: 32, borderRadius: 8,
                background: `${color}18`,
                display: 'flex', alignItems: 'center', justifyContent: 'center'
            }}>
                <Icon size={16} color={color} />
            </div>
            <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', color: '#94a3b8', textTransform: 'uppercase' }}>
                {label}
            </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 4 }}>
            <span style={{ fontSize: 28, fontWeight: 800, color: '#1e293b', letterSpacing: '-0.02em' }}>{value}</span>
            {unit && <span style={{ fontSize: 12, fontWeight: 600, color: '#94a3b8' }}>{unit}</span>}
        </div>
        {sub && <div style={{ fontSize: 11, color: '#cbd5e1', marginTop: 2 }}>{sub}</div>}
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

const BatteryGauge = ({ soc, status, voltage, current, power }) => {
    const color = battColor(status);
    const BattIcon = battIcon(status);
    return (
        <div style={{
            background: '#fff', borderRadius: 16, padding: '20px 22px',
            border: '1px solid #f1f5f9',
            boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
        }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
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
        </div>
    );
};

const GridCard = ({ power, voltage, frequency, dailyImport, dailyExport, status }) => {
    const color = gridColor(power);
    const isExporting = power < -50;
    const isImporting = power > 50;
    return (
        <div style={{
            background: '#fff', borderRadius: 16, padding: '20px 22px',
            border: '1px solid #f1f5f9',
            boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
        }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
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
                    <div style={{ fontSize: 16, fontWeight: 700, color: '#10b981' }}>{fmt(dailyExport, 1)}</div>
                    <div style={{ fontSize: 11, color: '#94a3b8' }}>Продано кВт⋅ч</div>
                </div>
            </div>
        </div>
    );
};

const PhaseCard = ({ name, voltage, power }) => (
    <div style={{
        background: "#fff",
        borderRadius: 14,
        padding: "16px 18px",
        border: "1px solid #f1f5f9",
    }}>
        <div style={{
            fontSize: 12,
            fontWeight: 700,
            color: "#64748b",
            marginBottom: 12,
        }}>
            Фаза {name}
        </div>

        <div style={{ display: "flex", gap: 24 }}>
            <div>
                <div style={{ fontSize: 20, fontWeight: 800 }}>
                    {voltage == null ? "—" : voltage.toFixed(1)}
                </div>
                <div style={{ fontSize: 11, color: "#94a3b8" }}>Вольт</div>
            </div>

            <div>
                <div style={{ fontSize: 20, fontWeight: 800 }}>
                    {power == null ? "—" : Math.round(power)}
                </div>
                <div style={{ fontSize: 11, color: "#94a3b8" }}>Вт</div>
            </div>
        </div>
    </div>
);

const CustomTooltip = ({ active, payload, label }) => {
    if (!active || !payload?.length) return null;
    return (
        <div style={{
            background: '#fff', border: '1px solid #f1f5f9', borderRadius: 10,
            padding: '10px 14px', fontSize: 12, boxShadow: '0 4px 16px rgba(0,0,0,0.08)'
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
    const wsRef = useRef(null);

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
        fetchAll(selected.id);
        connectWS(selected.id);
        return () => wsRef.current?.close();
    }, [selected]);

    const fetchAll = async (id) => {
        try {
            const [rtRes, histRes, statsRes] = await Promise.all([
                api.get(`/inverters/${id}/realtime/`),
                api.get(`/inverters/${id}/history/?hours=12`),
                api.get(`/inverters/${id}/stats/?days=7`),
            ]);

            // /realtime/ → плоский, конвертируем в вложенный
            setRt(flatToNested(rtRes.data));

            // /history/ → массив плоских, конвертируем для графика
            setHistData(histRes.data.map(flatToChartPoint));

            // /stats/ → EnergyStats как есть
            setStatsData(statsRes.data.reverse()); // хронологически

            setRt(normalizeMetrics(rtRes.data));
        } catch (e) {
            console.error('fetchAll error:', e);
        }
    };


    const connectWS = useCallback((id) => {
        
        if (wsRef.current) wsRef.current.close();
        const ws = new WebSocket(`${WS_BASE_URL}/inverter/${id}/`);
        wsRef.current = ws;

        ws.onopen  = () => setWsStatus('connected');
        ws.onerror = () => setWsStatus('error');
        ws.onclose = () => setWsStatus('disconnected');

        ws.onmessage = (event) => {
            try {
                const raw = JSON.parse(event.data);

                // Сначала извлекаем метрики.
                const metrics =
                    raw.data?.metrics ??
                    raw.metrics ??
                    raw.data ??
                    raw;

                // Затем добавляем timestamp верхнего уровня WS-сообщения.
                const data = normalizeMetrics({
                    ...metrics,
                    timestamp: raw.data?.timestamp ?? metrics.timestamp,
                });

                if (!data) return;

                setRt(data);
                setLastUpdate(new Date(data.timestamp || Date.now()));

                setHistData(prev => {
                    const point = {
                        time: new Date(data.timestamp || Date.now()).toLocaleTimeString(
                            "ru-RU",
                            { hour: "2-digit", minute: "2-digit" }
                        ),
                        solar: data.solar.power ?? 0,
                        battery: data.battery.soc ?? 0,
                        load: data.load.power ?? 0,
                        grid: data.grid.power ?? 0,
                    };

                    return [...prev, point].slice(-144);
                });
            } catch (error) {
                console.error("WS parse error:", error);
            }
        };
    }, []);

    const handleLogout = () => {
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        navigate('/login');
    };

    // ── Loading ──────────────────────────────────────────────────────────────
    if (loading) return (
        <div style={{ display: 'flex', height: '100vh', alignItems: 'center', justifyContent: 'center', background: '#f8fafc' }}>
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16 }}>
                <RefreshCw size={40} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />
                <span style={{ color: '#94a3b8', fontSize: 14 }}>Загрузка...</span>
            </div>
        </div>
    );

    if (!rt) return (
        <div style={{ display: 'flex', height: '100vh', alignItems: 'center', justifyContent: 'center', background: '#f8fafc', flexDirection: 'column', gap: 12 }}>
            <AlertTriangle size={36} color="#f59e0b" />
            <span style={{ color: '#64748b', fontSize: 15 }}>Ожидание данных от инвертора...</span>
            <span style={{ color: '#94a3b8', fontSize: 12 }}>Убедитесь, что Celery запущен и инвертор активен</span>
        </div>
    );

    const { solar, battery, grid, load } = rt;

    return (
        <div style={{ minHeight: '100vh', background: '#f8fafc', fontFamily: "'Inter', system-ui, sans-serif" }}>
            <style>{`
                @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:0.4} }
                @keyframes spin  { from{transform:rotate(0deg)} to{transform:rotate(360deg)} }
                * { box-sizing: border-box; margin: 0; padding: 0; }
            `}</style>

            {/* ── Header ── */}
            <header style={{
                background: '#fff', borderBottom: '1px solid #f1f5f9',
                padding: '16px 32px', display: 'flex', alignItems: 'center',
                justifyContent: 'space-between', flexWrap: 'wrap', gap: 12,
                position: 'sticky', top: 0, zIndex: 10
            }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
                    <div style={{ width: 36, height: 36, borderRadius: 10, background: 'linear-gradient(135deg, #f59e0b, #f97316)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <Sun size={18} color="#fff" />
                    </div>
                    <div>
                        <h1 style={{ fontSize: 18, fontWeight: 800, color: '#1e293b', letterSpacing: '-0.02em' }}>
                            {selected?.name || 'Solar Monitor'}
                        </h1>
                        <p style={{ fontSize: 11, color: '#94a3b8', letterSpacing: '0.02em' }}>
                            S/N: {selected?.serial_number}
                            {lastUpdate && ` · Обновлено ${lastUpdate.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`}
                        </p>
                    </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                    {/* Inverter select */}
                    {inverters.length > 1 && (
                        <div style={{ position: 'relative' }}>
                            <select
                                value={selected?.id || ''}
                                onChange={e => setSelected(inverters.find(i => i.id === +e.target.value))}
                                style={{
                                    appearance: 'none', background: '#f8fafc', border: '1px solid #e2e8f0',
                                    borderRadius: 8, padding: '8px 32px 8px 12px', fontSize: 13,
                                    fontWeight: 600, color: '#374151', cursor: 'pointer', outline: 'none'
                                }}
                            >
                                {inverters.map(inv => <option key={inv.id} value={inv.id}>{inv.name}</option>)}
                            </select>
                            <ChevronDown size={14} color="#94a3b8" style={{ position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)', pointerEvents: 'none' }} />
                        </div>
                    )}

                    {/* WS status */}
                    <div style={{
                        display: 'flex', alignItems: 'center', gap: 8, padding: '8px 14px',
                        borderRadius: 99, fontSize: 11, fontWeight: 700, letterSpacing: '0.05em',
                        background: wsStatus === 'connected' ? '#ecfdf5' : '#fef2f2',
                        color:      wsStatus === 'connected' ? '#059669'  : '#dc2626',
                    }}>
                        <PulsingDot color={wsStatus === 'connected' ? '#10b981' : '#ef4444'} />
                        {wsStatus === 'connected' ? 'LIVE' : 'OFFLINE'}
                    </div>

                    {/* Logout */}
                    <button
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
                        Выйти
                    </button>
                </div>
            </header>

            {/* ── Content ── */}
            <main style={{ maxWidth: 1280, margin: '0 auto', padding: '28px 32px', display: 'flex', flexDirection: 'column', gap: 24 }}>

                {/* Row 1: PV Strings */}
                <div style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
                    gap: 16,
                }}>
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
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 16 }}>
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
                        value={fmt(grid.dailyExport, 1)}
                        unit="кВт·ч"
                        color="#10b981"
                        sub={`Частота: ${fmt(grid.frequency, 2)} Гц`}
                    />
                </div>

                {/* Row 3: Battery + Grid */}
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16 }}>
                    {battery.exists && (
                        <BatteryGauge
                            soc={battery.soc}
                            status={battery.status}
                            voltage={battery.voltage}
                            current={battery.current}
                            power={battery.power}
                        />
                    )}

                    {grid.exists && (
                        <GridCard
                            power={grid.power}
                            voltage={grid.voltage}
                            frequency={grid.frequency}
                            dailyImport={grid.dailyImport}
                            dailyExport={grid.dailyExport}
                        />
                    )}

                    {grid.phases?.length > 0 && (
                        <div style={{
                            display: "grid",
                            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                            gap: 16,
                        }}>
                            {grid.phases.map(phase => (
                                <PhaseCard key={phase.name} {...phase} />
                            ))}
                        </div>
                    )}
                </div>

                {/* Row 4: Power chart (12h) */}
                <div style={{
                    background: '#fff', borderRadius: 16, padding: '24px 24px 16px',
                    border: '1px solid #f1f5f9', boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
                }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
                        <h2 style={{ fontSize: 15, fontWeight: 700, color: '#1e293b' }}>График мощности (12 часов)</h2>
                        <div style={{ display: 'flex', gap: 16, fontSize: 12 }}>
                            {[
                                { color: '#f59e0b', label: 'Солнце' },
                                { color: '#6366f1', label: 'Нагрузка' },
                                { color: '#ef4444', label: 'Сеть' },
                            ].map(({ color, label }) => (
                                <div key={label} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                                    <div style={{ width: 10, height: 10, borderRadius: 2, background: color }} />
                                    <span style={{ color: '#64748b', fontWeight: 500 }}>{label}</span>
                                </div>
                            ))}
                        </div>
                    </div>
                    <div style={{ height: 280 }}>
                        {histData.length > 0 ? (
                            <ResponsiveContainer width="100%" height="100%">
                                <AreaChart data={histData} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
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
                                    <XAxis dataKey="time" tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                                    <YAxis tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} unit=" Вт" />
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
                    <div style={{
                        background: '#fff', borderRadius: 16, padding: '24px 24px 16px',
                        border: '1px solid #f1f5f9', boxShadow: '0 1px 4px rgba(0,0,0,0.04)'
                    }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
                            <h2 style={{ fontSize: 15, fontWeight: 700, color: '#1e293b' }}>Энергия за 7 дней</h2>
                            <div style={{ display: 'flex', gap: 16, fontSize: 12 }}>
                                {[
                                    { color: '#f59e0b', label: 'Выработка' },
                                    { color: '#6366f1', label: 'Потребление' },
                                    { color: '#10b981', label: 'Экспорт' },
                                    { color: '#ef4444', label: 'Импорт' },
                                ].map(({ color, label }) => (
                                    <div key={label} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                                        <div style={{ width: 10, height: 10, borderRadius: 2, background: color }} />
                                        <span style={{ color: '#64748b', fontWeight: 500 }}>{label}</span>
                                    </div>
                                ))}
                            </div>
                        </div>
                        <div style={{ height: 220 }}>
                            <ResponsiveContainer width="100%" height="100%">
                                <BarChart
                                    data={statsData.map(s => ({
                                        date:    new Date(s.date).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }),
                                        prod:    +(s.total_production   ?? 0).toFixed(1),
                                        cons:    +(s.total_consumption  ?? 0).toFixed(1),
                                        exp:     +(s.total_export       ?? 0).toFixed(1),
                                        imp:     +(s.total_import       ?? 0).toFixed(1),
                                    }))}
                                    margin={{ top: 4, right: 8, bottom: 0, left: -16 }}
                                    barGap={2}
                                >
                                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f1f5f9" />
                                    <XAxis dataKey="date" tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} />
                                    <YAxis tick={{ fontSize: 11, fill: '#94a3b8' }} axisLine={false} tickLine={false} unit=" кВт" />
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