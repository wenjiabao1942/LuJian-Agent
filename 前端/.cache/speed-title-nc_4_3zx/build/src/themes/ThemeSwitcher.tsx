import { useLayoutEffect, useState } from 'react';
import './common.css';
import './retro.css';
import './night.css';
import './city.css';
import './switcher.css';

const themes = [
  { id: 'retro', label: '01 复古霓虹', color: '#110921' },
  { id: 'night', label: '02 黑色科技', color: '#08090b' },
  { id: 'city', label: '03 手绘城市', color: '#f6f1e6' },
] as const;
type Theme = (typeof themes)[number];
const storageKey = 'lujian.theme';

function initialTheme(): Theme {
  try {
    const saved = window.localStorage.getItem(storageKey);
    return themes.find(theme => theme.id === saved) ?? themes[0];
  } catch {
    return themes[0];
  }
}

export default function ThemeSwitcher() {
  const [active, setActive] = useState(initialTheme);

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = active.id;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', active.color);
  }, [active]);

  function selectTheme(theme: Theme) {
    setActive(theme);
    try {
      window.localStorage.setItem(storageKey, theme.id);
    } catch {
      // 浏览器禁用存储时，仍可在本页切换主题。
    }
  }

  return (
    <nav className="theme-switcher" aria-label="界面主题">
      {themes.map(theme => (
        <button
          key={theme.id}
          type="button"
          data-choice={theme.id}
          aria-pressed={active.id === theme.id}
          onClick={() => selectTheme(theme)}
        >
          {theme.label}
        </button>
      ))}
    </nav>
  );
}
