import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './ConnectedApp';
import 'leaflet/dist/leaflet.css';
import 'maplibre-gl/dist/maplibre-gl.css';
import './styles.css';
import ThemeSwitcher from './themes/ThemeSwitcher';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ThemeSwitcher />
    <App />
  </React.StrictMode>,
);
