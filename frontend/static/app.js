function toggleTheme() {
  const dark = document.documentElement.classList.toggle('dark');
  localStorage.setItem('theme', dark ? 'dark' : 'light');
}

// ---------- languages ----------
// Text is written in Hebrew; window.I18N (set by the page) maps it to the current language.
// t('בעוד {n} ימים', { n: 3 }) fills {placeholders}.
function t(text, vars) {
  let out = (window.I18N && window.I18N[text]) || text;
  if (vars) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
  return out;
}
const LANG = window.LANG || 'he';
const LOCALE = window.LOCALE || 'he-IL';
const SEM_LETTERS = { he: { 'א': 'א', 'ב': 'ב', 'ג': 'ג' }, en: { 'א': 'A', 'ב': 'B', 'ג': ' Summer' } };
// '2027ב' is how a semester is stored; show it as 2027B in English
function semLabel(s) {
  if (!s || !/^\d{4}[אבג]$/.test(s)) return s || '';
  return s.slice(0, 4) + SEM_LETTERS[LANG][s.slice(-1)];
}

async function api(path, { method = 'GET', body, form } = {}) {
  const opts = { method, headers: { 'X-Requested-With': 'studypath' } };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
  const res = await fetch(path, opts);
  if (res.status === 401) { location.href = '/login'; throw new Error('unauthorized'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = describeValidation(msg, body);
    throw new Error(msg || t('משהו השתבש, נסו שוב'));
  }
  return data;
}

const FIELD_HE = { number: 'מספר קורס', name: 'שם הקורס', credits: 'נקודות זכות', grade: 'ציון', semester: 'סמסטר',
  status: 'מצב', result: 'תוצאה', level: 'רמה', title: 'כותרת', start: 'תאריך', course_number: 'מספר קורס' };

// Turn a server validation error into "row 3 (Operating systems): grade — invalid value" instead of a generic message.
function describeValidation(errors, body) {
  const e = errors[0] || {}, loc = (e.loc || []).filter(x => x !== 'body');
  const field = t(FIELD_HE[loc[loc.length - 1]] || 'שדה');
  const rowIdx = loc[0] === 'rows' && typeof loc[1] === 'number' ? loc[1] : null;
  if (rowIdx === null) return t('{field}: הערך לא תקין', { field });
  const row = body && body.rows && body.rows[rowIdx];
  return t('שורה {n}{name}: {field} — הערך לא תקין', { n: rowIdx + 1, name: row && row.name ? ` (${row.name})` : '', field });
}

function toast(message, type = 'ok') {
  const wrap = document.getElementById('toasts');
  const el = document.createElement('div');
  el.className = 'fade-up flex items-center gap-2 px-4 py-3 rounded-xl shadow-lg text-sm font-semibold ' +
    (type === 'error' ? 'bg-red-600 text-white' : 'bg-slate-900 text-white dark:bg-white dark:text-slate-900');
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; }, 3500);
  setTimeout(() => el.remove(), 3900);
}

const KIND_HE = new Proxy({ exam: 'בחינה', assignment: 'מטלה', meeting: 'מפגש', other: 'אירוע' },
  { get: (o, k) => (k in o ? t(o[k]) : undefined) });  // KIND_HE.exam -> translated label
// month and weekday names from the browser, in the page language
const HE_MONTHS = Array.from({ length: 12 }, (_, m) => new Intl.DateTimeFormat(LOCALE, { month: 'long' }).format(new Date(2026, m, 1)));
const HE_DAYS_SHORT = Array.from({ length: 7 }, (_, d) => new Intl.DateTimeFormat(LOCALE, { weekday: 'short' }).format(new Date(2026, 1, 1 + d)));  // 1 Feb 2026 is a Sunday
const HE_DAYS_LONG = Array.from({ length: 7 }, (_, d) => new Intl.DateTimeFormat(LOCALE, { weekday: 'long' }).format(new Date(2026, 1, 1 + d)));

function pad(n) { return String(n).padStart(2, '0'); }
function isoDate(d) { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
function fmtTime(iso) { return iso.slice(11, 16); }
function fmtDate(iso) { const [y, m, d] = iso.slice(0, 10).split('-'); return `${d}/${m}/${y}`; }

function refreshIcons() { requestAnimationFrame(() => window.lucide && lucide.createIcons()); }

// A semester typed in either language ('2027B', '2027 Summer', '2027ב') -> the stored code '2027ב'
function semCode(value) {
  const v = (value || '').trim();
  if (!/^\d{4}/.test(v)) return v;
  const rest = v.slice(4).trim().toLowerCase();
  const map = { a: 'א', b: 'ב', c: 'ג', s: 'ג', summer: 'ג', 'א': 'א', 'ב': 'ב', 'ג': 'ג' };
  return rest in map ? v.slice(0, 4) + map[rest] : v;
}
