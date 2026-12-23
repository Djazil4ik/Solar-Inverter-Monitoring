// src/App.jsx (или main.jsx)
import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import Login from './components/Login';
import DeyeSolarMonitor from './components/Dashboard';
import ProtectedRoute from './components/ProtectedRoute';

import MiniApp from './components/MiniApp';
import { mini } from './services/mini';

function App() {
  if (mini) return <BrowserRouter><MiniApp /></BrowserRouter>;
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route
          path="/dashboard"
          element={
            <ProtectedRoute>
              <DeyeSolarMonitor />
            </ProtectedRoute>
          }
        />
        <Route path="/" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;