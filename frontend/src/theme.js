/**
 * Dark / Light theme.
 *
 * Three requirements drove this shape:
 *
 *   - Instant. Switching sets an attribute on <html> and nothing
 *     else, so there is no re-render and no refetch. The chart picks
 *     the change up because it reads its colours from CSS custom
 *     properties at draw time.
 *
 *   - Persistent. The choice is written to localStorage and re-applied
 *     before first paint by the inline script in index.html, so a
 *     reload does not flash the wrong theme first.
 *
 *   - No flash on a cold load. That is why index.html carries a copy
 *     of the read-and-apply logic: waiting for React to mount would
 *     paint one theme and then replace it, which is visible and
 *     looks broken.
 *
 * config.THEME on the Python side is a brand PALETTE, not a light or
 * dark choice, and is unrelated. This is the display mode only.
 */

const STORAGE_KEY = 'algo-cortex-theme';
const ATTRIBUTE = 'data-theme';

export const THEMES = ['dark', 'light'];

const listeners = new Set();

/** What the browser would prefer, used only when nothing is stored. */
function systemPreference() {
  if (typeof window === 'undefined' || !window.matchMedia) return 'dark';

  try {
    return window.matchMedia('(prefers-color-scheme: light)').matches
      ? 'light'
      : 'dark';
  } catch {
    return 'dark';
  }
}

export function storedTheme() {
  if (typeof window === 'undefined') return 'dark';

  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);

    if (THEMES.includes(saved)) return saved;

  } catch {
    // Private browsing or a blocked storage partition. The theme
    // still works for this session; it just will not be remembered.
  }

  return systemPreference();
}

/**
 * Write the theme onto the document.
 *
 * Kept as a string operation with no React involvement so it can be
 * called from the inline bootstrap before the bundle has loaded.
 */
export function applyTheme(theme, persist = true) {
  const value = THEMES.includes(theme) ? theme : 'dark';

  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute(ATTRIBUTE, value);

    // Keeps browser chrome (scrollbars, form controls) in step, which
    // matters because an unstyled scrollbar on a dark page is a
    // bright bar down the side.
    document.documentElement.style.colorScheme = value;
  }

  if (persist && typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // Not being able to remember the choice is not worth failing
      // the switch over.
    }
  }

  return value;
}

export function currentTheme() {
  if (typeof document === 'undefined') return 'dark';

  return document.documentElement.getAttribute(ATTRIBUTE) || 'dark';
}

export function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';

  applyTheme(next);

  // Tell anything holding a cached palette that the values moved.
  listeners.forEach((fn) => {
    try {
      fn(next);
    } catch {
      // A misbehaving subscriber must not stop the theme changing.
    }
  });

  return next;
}

/**
 * Subscribe to theme changes.
 *
 * Returns an unsubscribe function, because a listener left behind
 * after a component unmounts would keep firing and redrawing a chart
 * that is no longer on screen.
 */
export function onThemeChange(fn) {
  listeners.add(fn);

  return () => listeners.delete(fn);
}