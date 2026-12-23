import { accessToken, mini, endSession } from './mini';
import axios from 'axios';

const api = axios.create({ baseURL: '/api' });
let pendingRefresh;

export function refreshAccess(rejectedToken) {
    if (mini) {
        endSession();
        return Promise.reject(new Error('Mini App session expired'));
    }
    const current = localStorage.getItem('access_token');
    if (current && current !== rejectedToken) return Promise.resolve(current);
    if (pendingRefresh) return pendingRefresh;
    const refresh = localStorage.getItem('refresh_token');
    const signOut = () => {
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        window.location.replace('/login');
    };
    if (!refresh) {
        signOut();
        return Promise.reject(new Error('Missing refresh token'));
    }
    pendingRefresh = axios.post('/api/token/refresh/', { refresh }, { timeout: 10000 })
        .then(({ data }) => {
            if (localStorage.getItem('refresh_token') !== refresh) {
                throw new Error('Session changed');
            }
            if (!data.access) throw new Error('Missing access token');
            if (data.refresh) localStorage.setItem('refresh_token', data.refresh);
            localStorage.setItem('access_token', data.access);
            return data.access;
        })
        .catch(error => {
            if ([400, 401, 403].includes(error.response?.status)
                && localStorage.getItem('refresh_token') === refresh) signOut();
            throw error;
        })
        .finally(() => { pendingRefresh = null; });
    return pendingRefresh;
}

api.interceptors.request.use(config => {
    const token = accessToken();
    if (token) config.headers.Authorization = `Bearer ${token}`;
    return config;
});

api.interceptors.response.use(response => response, async error => {
    const request = error.config;
    if (error.response?.status !== 401 || !request || request._retry || request.url === '/token/') {
        throw error;
    }
    request._retry = true;
    await refreshAccess(request.headers.Authorization?.slice(7));
    return api(request);
});

export default api;
