import axios from 'axios';

const api = axios.create({
    baseURL: '/api', // Базовый URL для всех запросов
});

// Добавляем Access токен к каждому запросу
api.interceptors.request.use((config) => {
    const token = localStorage.getItem('access_token');
    if (token) {
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
}, (error) => Promise.reject(error));

// Обработка протухшего токена
api.interceptors.response.use(
    (response) => response,
    async (error) => {
        const originalRequest = error.config;

        // Если получили 401 и это не повторная попытка
        if (error.response?.status === 401 && !originalRequest._retry) {
            originalRequest._retry = true;
            const refreshToken = localStorage.getItem('refresh_token');

            if (refreshToken) {
                try {
                    // Пробуем обновить токен
                    const res = await axios.post('/api/token/refresh/', {
                        refresh: refreshToken
                    });
                    
                    const newAccess = res.data.access;
                    localStorage.setItem('access_token', newAccess);
                    
                    // Повторяем изначальный запрос
                    originalRequest.headers.Authorization = `Bearer ${newAccess}`;
                    return api(originalRequest);
                } catch (refreshError) {
                    // Если рефреш тоже сдох — выкидываем на логин
                    localStorage.removeItem('access_token');
                    localStorage.removeItem('refresh_token');
                    window.location.href = '/login';
                }
            }
        }
        return Promise.reject(error);
    }
);

export default api;