/* ============================================================
   Pandoc Studio — 前端逻辑
   参数 → 预览 → 转换，全部围绕一份 state.options
   ============================================================ */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

// 原生桌面窗口（WebView2）环境检测：下载需交给系统浏览器完成
function isDesktop() {
  return !!(window.pywebview && window.pywebview.api && window.pywebview.api.download)
    || new URLSearchParams(location.search).has('desktop');
}

const HN = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6'];
const HN_NAME = ['一级标题', '二级标题', '三级标题', '四级标题', '五级标题', '六级标题'];
const FONT_ALIAS = {
  '宋体': ['SimSun'], '黑体': ['SimHei'], '楷体': ['KaiTi', 'STKaiti'],
  '仿宋': ['FangSong'], '微软雅黑': ['Microsoft YaHei'], '等线': ['DengXian'],
  '思源宋体': ['Noto Serif SC'], '思源黑体': ['Noto Sans SC'], '华文宋体': ['STSong'],
};

function famOf(name) {
  if (!name) return '';
  const list = [name].concat(FONT_ALIAS[name] || []);
  return list.map((n) => `"${n}"`).join(', ');
}

// 配置结构版本：升级默认值时递增，旧版本本地缓存不再覆盖新默认
const OPT_SCHEMA = 3;

const PALETTE = [
  '000000', '1F3864', '2E5496', '404040', '595959',
  'C00000', 'B45309', '1F7A4D', '5B21B6', '0E7490',
];

const FMT_HINTS = {
  docx: 'Word 可编辑文档 · 可分栏',
  markdown: '干净的 Markdown 源码 · 图片自动随包',
  pdf: '定稿打印 · 双栏自动 TeX',
  pptx: '标题按层级自动分页',
  latex: '论文投稿源文件',
  html: '单文件自带样式',
  epub: '电子书阅读器',
};

const state = {
  options: null,
  defaults: null,
  files: [],
  active: 0,
  hLevel: 'h1',
  zoom: 1,
  ready: false,
  status: null,
  lastResult: null,
  currentPreset: (() => { try { return localStorage.getItem('ps-preset') || 'paper'; } catch (e) { return 'paper'; } })(),
  assets: {}, // 图片名 -> data URI，随预览 / 转换一起注入 Markdown
};

const PRESET_NAMES = { paper: '学术论文', gov: '公文标准', report: '商务报告', minimal: '极简阅读' };

/* ---------------- 工具 ---------------- */
function deepClone(o) { return JSON.parse(JSON.stringify(o)); }

function getPath(obj, path) {
  return path.split('.').reduce((o, k) => (o == null ? undefined : o[k]), obj);
}
function setPath(obj, path, v) {
  const keys = path.split('.');
  let cur = obj;
  for (let i = 0; i < keys.length - 1; i++) {
    if (typeof cur[keys[i]] !== 'object' || cur[keys[i]] === null) cur[keys[i]] = {};
    cur = cur[keys[i]];
  }
  cur[keys[keys.length - 1]] = v;
}
function num(v, d = 0) {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : d;
}
function fmt(v) {
  if (typeof v === 'number') return (Math.round(v * 100) / 100).toString();
  return v == null ? '' : String(v);
}
function toast(msg, kind = '') {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast show ' + kind;
  clearTimeout(t._hi);
  t._hi = setTimeout(() => { t.className = 'toast ' + kind; }, 2600);
}
function fmtBytes(n) {
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(2) + ' MB';
}

/* ---------------- 图片资源 ---------------- */
const IMAGE_RE = /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i;
const isImageFile = (f) => (f.type || '').startsWith('image/') || IMAGE_RE.test(f.name || '');
const isPdfFile = (f) => /\.pdf$/i.test(f.name || '') || f.type === 'application/pdf';

/* 拖拽 / 浏览器模式拿不到绝对路径，这些格式必须把字节交给服务端用 pandoc 转。
   docx / odt / epub 本质都是 zip，按文本读只会得到满屏乱码。 */
const DOC_BIN_RE = /\.(docx|odt|epub|html?|rtf|tex|latex|rst|org|textile|ipynb|csv|tsv|opml|mediawiki|wiki|docbook)$/i;
const DOC_LEGACY_RE = /\.(doc|wps|pages)$/i;

function readAsDataURL(file) {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result || ''));
    r.onerror = () => resolve('');
    r.readAsDataURL(file);
  });
}

function readAsText(file) {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve({ name: file.name, content: String(r.result || '') });
    r.onerror = () => resolve(null);
    r.readAsText(file, 'utf-8');
  });
}

/* 把文件字节 POST 给服务端，由 pandoc 转成 Markdown 后回传 */
async function uploadOpen(file) {
  try {
    const r = await fetch('/api/open-upload?name=' + encodeURIComponent(file.name), {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: file,
    });
    return await r.json();
  } catch (e) {
    return { ok: false, error: '上传失败：' + e.message };
  }
}

function addAsset(name, dataUrl) {
  if (!name || !dataUrl || !dataUrl.startsWith('data:')) return;
  state.assets[name] = dataUrl;
  state.assets[name.toLowerCase()] = dataUrl;
}

function assetFor(url) {
  const token = String(url || '').trim().replace(/^<|>$/g, '').split(/[?#]/)[0];
  const base = token.split(/[\\/]/).pop() || '';
  let decoded = base;
  try { decoded = decodeURIComponent(base); } catch (e) { /* keep raw */ }
  return state.assets[decoded] || state.assets[decoded.toLowerCase()] || '';
}

const REMOTE_IMG = /^(data:|https?:|file:|\/\/)/i;

function rewriteImageRefs(md) {
  if (!Object.keys(state.assets).length) return md;
  const inline = /(!\[[^\]]*\]\(\s*)([^)]*)(\))/g;
  let out = md.replace(inline, (whole, head, inner, tail) => {
    const m = inner.trim().match(/^(\S+)(.*)$/s);
    if (!m) return whole;
    const url = m[1].replace(/^<|>$/g, '');
    if (REMOTE_IMG.test(url)) return whole;
    const data = assetFor(url);
    return data ? `${head}${data}${m[2] ? ' ' + m[2].trim() : ''}${tail}` : whole;
  });
  // 引用式图片定义：[logo]: images/logo.png
  out = out.replace(/(^\[[^\]]+\]:\s*)(<[^>]+>|\S+)(.*)$/gm, (whole, head, url, rest) => {
    if (REMOTE_IMG.test(url.replace(/^<|>$/g, ''))) return whole;
    const data = assetFor(url);
    return data ? `${head}${data}${rest}` : whole;
  });
  // 原始 HTML：<img src="...">
  out = out.replace(/(<img[^>]+src=["'])([^"']+)(["'])/gi, (whole, head, url, tail) => {
    if (REMOTE_IMG.test(url)) return whole;
    const data = assetFor(url);
    return data ? `${head}${data}${tail}` : whole;
  });
  return out;
}

function withAssets(md) { return rewriteImageRefs(String(md || '')); }

function missingImageCount(md) {
  const refs = [];
  const re = /!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)/g;
  let m;
  while ((m = re.exec(md || ''))) refs.push(m[1].replace(/^<|>$/g, ''));
  return refs.filter((u) => !REMOTE_IMG.test(u) && !assetFor(u)).length;
}

function insertImagesAtCursor(items) {
  if (!items.length) return;
  const md = $('#md');
  const text = items.map((it) => `![${it.name.replace(/[\[\]]/g, '_')}](${it.data})`).join('\n\n');
  const s = md.selectionStart, t = md.selectionEnd;
  const before = md.value.slice(0, s), after = md.value.slice(t);
  const join = before && !before.endsWith('\n') ? '\n\n' : '';
  md.value = before + join + text + (after.startsWith('\n') ? '' : '\n\n') + after;
  md.selectionStart = md.selectionEnd = (before + join + text).length;
  saveCurrent(); updateCount(); renderGutter(); schedulePreview();
}

/* ---------------- 绑定引擎 ---------------- */
function readCtrl(el) {
  if (el.classList.contains('seg')) return el.dataset.value;
  if (el.dataset.type === 'bool') return el.classList.contains('on');
  const v = el.value;
  if (el.type === 'range' || el.type === 'number') return num(v);
  if (el.tagName === 'SELECT' && /^-?\d+(\.\d+)?$/.test(v)) return num(v);
  return v;
}

function bindAll() {
  document.addEventListener('input', (e) => {
    const el = e.target.closest('[data-bind]');
    if (!el || el.tagName === 'SELECT' || el.classList.contains('seg')) return;
    if (el.dataset.type === 'bool') return;
    setPath(state.options, el.dataset.bind, readCtrl(el));
    paintRange(el);
    syncGroup(el.dataset.bind, el);
    refreshShows();
    afterChange(el.dataset.bind);
  });

  document.addEventListener('change', (e) => {
    const el = e.target.closest('select[data-bind]');
    if (!el) return;
    setPath(state.options, el.dataset.bind, readCtrl(el));
    syncGroup(el.dataset.bind, el);
    refreshShows();
    afterChange(el.dataset.bind);
  });

  document.addEventListener('click', (e) => {
    // 桌面版：下载链接交给系统浏览器，并提示用户去浏览器确认
    const dl = e.target.closest('a.dl[data-dl]');
    if (dl && isDesktop()) {
      e.preventDefault();
      const url = dl.dataset.dl;
      const api = window.pywebview && window.pywebview.api;
      if (api && api.download) {
        try { api.download(url); } catch (err) { /* ignore */ }
        toast('已用默认浏览器打开下载，请在浏览器中保存文件。');
      } else {
        // 尚未注入 API（?desktop=1 但 pywebview 未就绪）：退化为普通新窗口
        window.open(url, '_blank');
        toast('已在新窗口打开下载，请在浏览器中保存文件。');
      }
      return;
    }
    const segBtn = e.target.closest('.seg[data-bind] button');
    if (segBtn) {
      const seg = segBtn.parentElement;
      setPath(state.options, seg.dataset.bind, segBtn.dataset.val);
      syncSeg(seg);
      afterChange(seg.dataset.bind);
      return;
    }
    const tog = e.target.closest('.toggle[data-bind]');
    if (tog) {
      const v = !tog.classList.contains('on');
      tog.classList.toggle('on', v);
      setPath(state.options, tog.dataset.bind, v);
      afterChange(tog.dataset.bind);
    }
  });
}

function syncSeg(seg) {
  const v = getPath(state.options, seg.dataset.bind);
  seg.dataset.value = v;
  $$('button', seg).forEach((b) => b.classList.toggle('on', String(b.dataset.val) === String(v)));
}

function paintRange(el) {
  if (el.type !== 'range') return;
  const min = num(el.min, 0), max = num(el.max, 100);
  const p = ((num(el.value, min) - min) / (max - min)) * 100;
  el.style.setProperty('--p', p + '%');
}

/* 同一条参数可能绑在多个控件上（如正文字号：滑块 + 数字框），改一处要同步其余 */
function syncGroup(path, except) {
  if (!path) return;
  const v = getPath(state.options, path);
  $$('[data-bind]').forEach((el) => {
    if (el === except || el.dataset.bind !== path) return;
    if (el.classList.contains('seg') || el.dataset.type === 'bool') return;
    if (el.tagName === 'SELECT') { el.value = fmt(v); return; }
    if (el.type === 'range') { el.value = fmt(v); paintRange(el); return; }
    el.value = v == null ? '' : v;
  });
}

/* 滑块旁的数值标签（data-show）必须跟着实时刷新，否则拖到哪都显示旧数字 */
function refreshShows() {
  $$('[data-show]').forEach((el) => {
    el.textContent = fmt(getPath(state.options, el.dataset.show));
  });
}

function syncUI() {
  $$('[data-bind]').forEach((el) => {
    const v = getPath(state.options, el.dataset.bind);
    if (el.classList.contains('seg')) { syncSeg(el); return; }
    if (el.dataset.type === 'bool') {
      el.classList.toggle('on', !!v);
      return;
    }
    if (el.tagName === 'SELECT') { el.value = fmt(v); return; }
    if (el.type === 'range') { el.value = fmt(v); paintRange(el); return; }
    el.value = v == null ? '' : v;
  });
  $$('[data-show]').forEach((el) => {
    el.textContent = fmt(getPath(state.options, el.dataset.show));
  });
  // 纸张自定义尺寸输入框显隐
  $('#customSize').classList.toggle('hidden', state.options.page.paper !== 'custom');
  // 只显示与当前目标格式相关的分组，避免无关参数干扰
  const slideGroup = $('#slideGroup');
  if (slideGroup) slideGroup.classList.toggle('hidden', state.options.target !== 'pptx');
  const peField = $('#pdfEngineField');
  if (peField) peField.classList.toggle('hidden', state.options.target !== 'pdf');
  const layoutGroup = $('#layoutGroup');
  if (layoutGroup) {
    const supported = ['docx', 'pdf'].includes(state.options.target);
    layoutGroup.classList.toggle('hidden', !supported);
    const note = $('#layoutNote');
    if (note) {
      note.textContent = state.options.layout.columns === 2
        ? '通用 arXiv 双栏：A4、标题/摘要跨栏，正文两栏；PDF 自动使用 XeLaTeX。'
        : '单栏输出沿用当前页面与正文设置。双栏仅对 PDF / Word 生效。';
    }
  }
  // 隐私：PPT 专属面板
  paintFormats();
  $$('#tableStyles .tstyle').forEach((b) => {
    b.classList.toggle('on', b.dataset.val === state.options.table.style);
  });
  if ($('#tFontCjk')) $('#tFontCjk').value = state.options.title_block.font_cjk || '';
  if ($('#tFontLatin')) $('#tFontLatin').value = state.options.title_block.font_latin || '';
  paintGeneral();
  // 标题面板（字体下拉 / 色板 / 样张）也要跟着 state 走，
  // 否则「应用字体到全文」后标题面板还显示旧字体。
  syncHControls();
  renderBodySpecimen();
  updatePageInfo();
}

function afterChange(path) {
  if (path && path.startsWith('page.')) updatePageInfo();
  if (path && path.startsWith('body.')) renderBodySpecimen();
  if (path && path.startsWith('body.font')) paintGeneral();
  if (path === 'layout.columns') {
    const note = $('#layoutNote');
    if (note) {
      note.textContent = state.options.layout.columns === 2
        ? '通用 arXiv 双栏：A4、标题/摘要跨栏，正文两栏；PDF 自动使用 XeLaTeX。'
        : '单栏输出沿用当前页面与正文设置。双栏仅对 PDF / Word 生效。';
    }
    if (state.options.layout.columns === 2) toast('双栏已启用：PDF 将自动使用 XeLaTeX');
  }
  renderHSpecimen();
  schedulePreview();
}

/* ---------------- 格式卡片 ---------------- */
function paintFormats() {
  $$('#formats .fmt').forEach((b) => {
    b.classList.toggle('on', b.dataset.target === state.options.target);
  });
  const pdfBtn = $('#formats .fmt[data-target="pdf"]');
  const hasTex = state.status && state.status.engines && state.status.engines.xelatex;
  if (pdfBtn) pdfBtn.classList.toggle('off-avail', !hasTex);
  const engines = state.status?.engines || {};
  $$('.badge[data-needs]').forEach((el) => {
    const ok = engines[el.dataset.needs];
    el.className = 'badge' + (ok ? '' : ' off');
    el.textContent = ok ? 'TeX' : '缺引擎';
  });
  $('#fmtHint').textContent = FMT_HINTS[state.options.target] || '决定排版能力边界';
}

/* ---------------- 字体 ---------------- */
const FONT_CORRECTED = [];

/* 用后端返回的别名表把配置里的字体名校正为本机可用字体 */
function resolveFonts(options) {
  const map = (state.status && state.status.fonts && state.status.fonts.map) || {};
  const poolCjk = (state.status && state.status.fonts && state.status.fonts.cjk) || [];
  const poolLatin = (state.status && state.status.fonts && state.status.fonts.latin) || [];
  const norm = (s) => String(s || '').replace(/[\s\-_]+/g, '').toLowerCase();
  const fix = (value, pool) => {
    const raw = String(value || '').trim();
    if (!raw) return '';
    const hit = map[norm(raw)];
    const direct = pool.find((x) => norm(x) === norm(raw));
    const result = hit || direct || pool[0] || raw;
    if (result !== raw) FONT_CORRECTED.push(raw);
    return result;
  };
  const b = options.body;
  if (b) {
    b.font_cjk = fix(b.font_cjk, poolCjk);
    b.font_latin = fix(b.font_latin, poolLatin);
  }
  if (options.code) options.code.font = fix(options.code.font, poolLatin);
  const t = options.title_block;
  if (t) {
    t.font_cjk = fix(t.font_cjk, poolCjk);
    t.font_latin = fix(t.font_latin, poolLatin);
  }
  if (options.headings) {
    Object.values(options.headings).forEach((h) => {
      if (!h || typeof h !== 'object') return;
      h.font_cjk = fix(h.font_cjk, poolCjk);
      h.font_latin = fix(h.font_latin, poolLatin);
    });
  }
}

function fillFonts() {
  const fonts = state.status?.fonts || { cjk: [], latin: [] };
  const fill = (sel, list) => {
    sel.innerHTML = '';
    list.forEach((name) => {
      const o = document.createElement('option');
      o.value = name;
      o.textContent = name;
      o.style.fontFamily = `"${name}"`;
      sel.appendChild(o);
    });
  };
  fill($('#cjkFont'), fonts.cjk);
  fill($('#latinFont'), fonts.latin);
  // 通用设置里的全局字体下拉（与正文页共用同一字体列表，值由 syncUI 写入）
  fill($('#genFontCjk'), fonts.cjk);
  fill($('#genFontLatin'), fonts.latin);

  const fillOptional = (sel, list) => {
    if (!sel) return;
    sel.innerHTML = '';
    const d = document.createElement('option');
    d.value = '';
    d.textContent = '跟随正文';
    sel.appendChild(d);
    list.forEach((name) => {
      const o = document.createElement('option');
      o.value = name;
      o.textContent = name;
      o.style.fontFamily = `"${name}"`;
      sel.appendChild(o);
    });
  };
  fillOptional($('#hFontCjk'), fonts.cjk);
  fillOptional($('#hFontLatin'), fonts.latin);
  fillOptional($('#tFontCjk'), fonts.cjk);
  fillOptional($('#tFontLatin'), fonts.latin);
  const pe = $('#pdfEngine');
  const engines = state.status?.engines || {};
  $$('option', pe).forEach((o) => {
    if (!o.dataset.base) o.dataset.base = o.textContent;
    const ok = o.value === 'web' ? !!state.status?.browser : !!engines[o.value];
    o.textContent = o.dataset.base + (ok ? '' : '（未安装）');
    o.disabled = !ok;
  });
  if (!engines[state.options.extra.pdf_engine]) {
    state.options.extra.pdf_engine = 'web';
    pe.value = 'web';
  }
}

/* ---------------- 标题面板 ---------------- */
function renderHChips() {
  const box = $('#hchips');
  box.innerHTML = '';
  HN.forEach((k, i) => {
    const h = state.options.headings[k];
    const b = document.createElement('button');
    b.className = 'hchip' + (k === state.hLevel ? ' on' : '');
    b.innerHTML = `<span class="lbl">H${i + 1}</span><span class="num">${fmt(h.size)}pt</span>`;
    b.onclick = () => { state.hLevel = k; renderHChips(); syncHControls(); };
    box.appendChild(b);
  });
}

function syncHControls() {
  const h = state.options.headings[state.hLevel];
  const idx = HN.indexOf(state.hLevel);
  $('#hSpecLabel').textContent = HN_NAME[idx];
  $('#hSpecimen .tag').textContent = 'H' + (idx + 1);
  $('#hSize').value = h.size;
  $('#hSizeNum').value = h.size;
  $('#hSizeVal').textContent = fmt(h.size);
  paintRange($('#hSize'));
  $('#hBefore').value = h.before;
  $('#hAfter').value = h.after;
  $('#hBeforeVal').textContent = fmt(h.before);
  $('#hAfterVal').textContent = fmt(h.after);
  paintRange($('#hBefore'));
  paintRange($('#hAfter'));
  if ($('#hFontCjk')) $('#hFontCjk').value = h.font_cjk || '';
  if ($('#hFontLatin')) $('#hFontLatin').value = h.font_latin || '';
  $$('#hAlign button').forEach((b) => b.classList.toggle('on', b.dataset.val === h.align));
  $$('#hStyle button').forEach((b) => {
    const on = b.dataset.val === 'bold' ? h.bold : h.italic;
    b.classList.toggle('on', !!on);
  });
  renderSwatches();
  renderHSpecimen();
}

function renderSwatches() {
  const box = $('#hColors');
  const cur = state.options.headings[state.hLevel].color.toUpperCase();
  box.innerHTML = '';
  PALETTE.forEach((c) => {
    const b = document.createElement('button');
    b.className = 'sw' + (c === cur ? ' on' : '');
    b.style.background = '#' + c;
    b.title = '#' + c;
    b.onclick = () => { state.options.headings[state.hLevel].color = c; renderSwatches(); afterChange(''); };
    box.appendChild(b);
  });
  const inp = document.createElement('input');
  inp.type = 'color';
  inp.className = 'sw-custom';
  inp.value = '#' + cur;
  inp.title = '自定义颜色';
  inp.oninput = () => {
    state.options.headings[state.hLevel].color = inp.value.slice(1).toUpperCase();
    renderSwatches();
    renderHSpecimen();
    schedulePreview();
  };
  box.appendChild(inp);
}

function renderHSpecimen() {
  if (!state.options) return;
  const h = state.options.headings[state.hLevel];
  const el = $('#hSpecimen .demo');
  const idx = HN.indexOf(state.hLevel);
  el.textContent = HN_NAME[idx] + ' 示例文字';
  const fam = [famOf(h.font_latin), famOf(h.font_cjk)].filter(Boolean).join(', ');
  el.style.fontFamily = fam ? `${fam}, ${fontStack()}` : fontStack();
  el.style.fontSize = h.size + 'pt';
  el.style.lineHeight = '1.2';
  el.style.color = '#' + h.color;
  el.style.textAlign = h.align;
  el.style.fontWeight = h.bold ? '700' : '400';
  el.style.fontStyle = h.italic ? 'italic' : 'normal';
  el.style.textIndent = '0';
}

function fontStack() {
  const b = state.options.body;
  return `${famOf(b.font_latin)}, ${famOf(b.font_cjk)}, "PingFang SC", serif`;
}

function renderBodySpecimen() {
  if (!state.options) return;
  const b = state.options.body;
  const el = $('#bodySpecimen .demo');
  el.style.fontFamily = fontStack();
  el.style.fontSize = b.size + 'pt';
  el.style.lineHeight = b.line;
  el.style.color = '#1a1a1a';
  el.style.textAlign = b.align === 'both' ? 'justify' : b.align;
  el.style.textIndent = b.indent + 'em';
  el.textContent = '中文排版效果 Aa 123，观察字号与行距。';
}

/* ---------------- 页面信息 ---------------- */
const PAPERS = {
  A3: [297, 420], A4: [210, 297], A5: [148, 210], B5: [176, 250],
  Letter: [215.9, 279.4], Legal: [215.9, 355.6], '16K': [184, 260],
};
function pageSize() {
  const p = state.options.page;
  let w = p.width, h = p.height;
  if (p.paper !== 'custom' && PAPERS[p.paper]) [w, h] = PAPERS[p.paper];
  if (p.orient === 'landscape') [w, h] = [h, w];
  return { w, h };
}
function updatePageInfo() {
  const { w, h } = pageSize();
  $('#pgInfo').textContent = `${state.options.page.paper === 'custom' ? '自定义' : state.options.page.paper} · ${w}×${h}mm`;
  resizeFrame();
}

/* ---------------- 预览 ---------------- */
const SKELETON = `<!DOCTYPE html><html><head><meta charset="utf-8">
<style id="ds"></style>
<style>html,body{margin:0;padding:0;background:#fff;overflow:hidden}
body{width:100%}
</style></head><body><div class="page" id="doc"></div></body></html>`;

let previewSeq = 0;
let previewTimer = null;

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(doPreview, 170);
}

async function doPreview() {
  if (!state.ready) return;
  const file = state.files[state.active];
  if (!file) return;
  const seq = ++previewSeq;
  const bar = $('#pgInfo');
  const old = bar.textContent;
  bar.textContent = '渲染中…';
  try {
    const res = await fetch('/api/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ markdown: withAssets(file.content), options: state.options,
                             target: state.options.target, sourceDir: file.sourceDir || '' }),
    });
    const d = await res.json();
    if (seq !== previewSeq) return;
    if (!d.ok) {
      bar.textContent = '渲染失败';
      showPreviewError(d.error || '未知错误');
      return;
    }
    const doc = $('#paper').contentDocument;
    doc.getElementById('ds').textContent = d.css;
    doc.getElementById('doc').innerHTML = d.html;
    resizeFrame();
    updatePageInfo();
  } catch (e) {
    if (seq === previewSeq) bar.textContent = old;
  }
}

function showPreviewError(msg) {
  const doc = $('#paper').contentDocument;
  if (!doc) return;
  doc.getElementById('doc').innerHTML =
    `<div style="padding:60px 40px;font-family:monospace;color:#b02a26;font-size:12px;white-space:pre-wrap">${escapeHtml(msg)}</div>`;
  resizeFrame();
}

function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function resizeFrame() {
  const frame = $('#paper');
  const { w } = pageSize();
  frame.style.width = w + 'mm';
  try {
    const doc = frame.contentDocument;
    if (!doc) return;
    const h = Math.max(doc.body.scrollHeight, doc.documentElement.scrollHeight);
    frame.style.height = h + 'px';
  } catch (e) { /* ignore */ }
}

function setZoom(z) {
  state.zoom = Math.min(2, Math.max(0.3, z));
  $('#paperWrap').style.zoom = state.zoom;
  $('#zVal').textContent = Math.round(state.zoom * 100) + '%';
}

function fitZoom() {
  const avail = $('#previewScroll').clientWidth - 64;
  const { w } = pageSize();
  const px = w * 3.7795;
  setZoom(avail / px);
}

/* ---------------- 文件管理 ---------------- */
function curFile() { return state.files[state.active]; }

function renderFileTabs() {
  const box = $('#fileTabs');
  box.innerHTML = '';
  state.files.forEach((f, i) => {
    const b = document.createElement('button');
    b.className = 'ftab' + (i === state.active ? ' on' : '');
    const nm = document.createElement('span');
    nm.textContent = f.name;
    b.appendChild(nm);
    if (state.files.length > 1) {
      const x = document.createElement('span');
      x.className = 'x';
      x.textContent = '×';
      x.onclick = (e) => { e.stopPropagation(); removeFile(i); };
      b.appendChild(x);
    }
    b.onclick = () => switchFile(i);
    box.appendChild(b);
  });
}

function switchFile(i) {
  if (i === state.active) return;
  saveCurrent();
  state.active = i;
  $('#md').value = state.files[i].content;
  renderFileTabs();
  updateCount();
  renderGutter();
  doPreview();
}

function saveCurrent() {
  const f = curFile();
  if (f) f.content = $('#md').value;
}

function removeFile(i) {
  if (state.files.length === 1) { toast('至少保留一个文档'); return; }
  saveCurrent();  // 删别的标签时，当前编辑中的内容也要先落盘
  state.files.splice(i, 1);
  if (state.active >= state.files.length) state.active = state.files.length - 1;
  $('#md').value = state.files[state.active].content;
  renderFileTabs();
  updateCount();
  renderGutter();
  doPreview();
}

/* 统一入口：按扩展名分流，md 进编辑器、图片内嵌、pdf 直接进转换流程 */
async function importFiles(list) {
  const arr = Array.from(list || []);
  if (!arr.length) return;
  saveCurrent();  // 先把编辑器里未落盘的改动写回，避免下面替换内容时丢失
  const pdfs = arr.filter(isPdfFile);
  const images = arr.filter((f) => !isPdfFile(f) && isImageFile(f));
  const docs = arr.filter((f) => !isPdfFile(f) && !isImageFile(f));
  // 纯文本直接在前端读；docx / odt / epub 等交给服务端 pandoc 转，
  // 否则 zip 二进制被当文本读出来全是乱码
  const textDocs = docs.filter((f) => !DOC_BIN_RE.test(f.name || '') && !DOC_LEGACY_RE.test(f.name || ''));
  const binDocs = docs.filter((f) => DOC_BIN_RE.test(f.name || '') || DOC_LEGACY_RE.test(f.name || ''));

  const imageItems = await Promise.all(images.map(async (f) => {
    const data = await readAsDataURL(f);
    if (data) addAsset(f.name, data);
    return { name: f.name, data };
  })).then((xs) => xs.filter((x) => x.data));
  const items = (await Promise.all(textDocs.map(readAsText))).filter(Boolean);
  const valid = items.map((it) => ({ name: it.name, content: rewriteImageRefs(it.content) }));
  let opened = 0;
  if (valid.length) {
    if (state.files.length === 1 && !state.files[0].content.trim()) state.files = [];
    state.files = state.files.concat(valid);
    state.active = state.files.length - valid.length;
    $('#md').value = curFile().content;
    renderFileTabs();
    updateCount();
    renderGutter();
    doPreview();
    opened += valid.length;
  } else if (imageItems.length && !pdfs.length) {
    insertImagesAtCursor(imageItems);
  }

  for (const f of binDocs) {
    toast(`正在把 ${f.name} 转成 Markdown…`);
    const d = await uploadOpen(f);
    if (!d) continue;
    if (!d.ok) { toast(d.error || `${f.name} 转换失败`, 'err'); continue; }
    if (await applyOpenedDoc(d)) opened++;
  }

  if (pdfs.length) {
    if (pdfs.length > 1) toast(`一次只处理一个 PDF，已选择 ${pdfs[0].name}`);
    await openPdfFromFile(pdfs[0], { auto: true });
  }

  const bits = [];
  if (opened) bits.push(`${opened} 个文档`);
  if (imageItems.length) bits.push(`${imageItems.length} 张图片`);
  if (bits.length) toast(`已导入 ${bits.join('、')}`);
  if (opened || imageItems.length || pdfs.length) hideLanding();
}

/* ---------------- 入口页 ---------------- */
function showLanding() {
  const el = $('#landing');
  if (el) el.classList.remove('hidden');
  paintLandingEnv();
}

function hideLanding() {
  const el = $('#landing');
  if (el) el.classList.add('hidden');
}

function paintLandingEnv() {
  const box = $('#landingEnv');
  if (!box || !state.status) return;
  const st = state.status;
  const cjk = (st.fonts && st.fonts.cjk) ? st.fonts.cjk.length : 0;
  const chips = [
    `<span class="chip"><span class="dot${st.pandoc ? '' : ' off'}"></span>${st.pandoc ? escapeHtml(st.pandoc) : 'pandoc 未就绪'}</span>`,
    `<span class="chip"><span class="dot${st.browser ? '' : ' off'}"></span>${st.browser ? '网页转 PDF 可用' : 'PDF 引擎未就绪'}</span>`,
    `<span class="chip"><span class="dot${st.pdf && st.pdf.hasKey ? '' : ' off'}"></span>${st.pdf && st.pdf.hasKey ? 'PDF 识别已就绪' : 'PDF 识别需配置模型'}</span>`,
    `<span class="chip">${cjk} 款中文字体可用</span>`,
  ];
  box.innerHTML = chips.join('');
}

function bindLanding() {
  const openBtn = $('#landingOpen');
  if (openBtn) {
    openBtn.onclick = async () => {
      const before = state.files.reduce((n, f) => n + (f.content || '').length, 0);
      await pickAndOpen();
      const after = state.files.reduce((n, f) => n + (f.content || '').length, 0);
      if (after > before) hideLanding();
    };
  }
  $('#landingSkip') && ($('#landingSkip').onclick = hideLanding);
  $('#landingSettings') && ($('#landingSettings').onclick = () => openSettings());

  // 点品牌名回首页
  const brand = document.querySelector('.brand');
  if (brand) {
    brand.style.cursor = 'pointer';
    brand.title = '返回首页';
    brand.onclick = showLanding;
  }

  // 直接把文件拖到入口页
  const el = $('#landing');
  if (!el) return;
  ['dragenter', 'dragover'].forEach((ev) => el.addEventListener(ev, (e) => {
    e.preventDefault();
    openBtn && openBtn.classList.add('dragging');
  }));
  ['dragleave', 'drop'].forEach((ev) => el.addEventListener(ev, (e) => {
    e.preventDefault();
    openBtn && openBtn.classList.remove('dragging');
    if (ev !== 'drop') return;
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    hideLanding();
    importFiles(files);
  }));
}

/* ---------------- 打开本机文件 ---------------- */
/* 桌面版走 Windows 原生文件对话框（能拿到绝对路径，md 所在目录即资源根目录）；
   浏览器版拿不到路径，退回 <input type=file> 的常规导入。 */
function nativeFilePicker() {
  const api = window.pywebview && window.pywebview.api;
  return api && typeof api.pick_files === 'function' ? api : null;
}

function isDesktopShell() {
  return /[?&]desktop=1/.test(location.search) || !!window.pywebview;
}

/* pywebview 的 api 是页面加载后异步注入的，刚启动时点「打开」可能还没就绪 */
async function nativeApiReady() {
  const api = nativeFilePicker();
  if (api) return api;
  if (!isDesktopShell()) return null;
  const t0 = Date.now();
  while (Date.now() - t0 < 1500) {
    await new Promise((r) => setTimeout(r, 80));
    const a = nativeFilePicker();
    if (a) return a;
  }
  return null;
}

async function pickAndOpen() {
  const api = await nativeApiReady();
  if (!api) {
    if (isDesktopShell()) {
      toast('文件对话框尚未就绪，请稍后重试', 'err');
      return;
    }
    $('#fileInput').click();
    return;
  }
  let paths;
  try {
    paths = await api.pick_files();
  } catch (e) {
    paths = null;
  }
  // null = 原生对话框不可用（例如线程受限），退回页面文件选择
  if (paths === null || paths === undefined) {
    toast('系统文件对话框不可用，改用文件选择');
    $('#fileInput').click();
    return;
  }
  if (!paths.length) return;
  // PDF 走单一路的转换队列，多选时只保留第一个，避免互相覆盖任务
  const pdfPaths = paths.filter((p) => /\.pdf$/i.test(p));
  const rest = paths.filter((p) => !/\.pdf$/i.test(p));
  const queue = rest.concat(pdfPaths.slice(0, 1));
  if (pdfPaths.length > 1) {
    toast(`一次只处理一个 PDF，已选择 ${pdfPaths[0].split(/[\\/]/).pop()}`);
  }
  let opened = 0;
  for (const p of queue) {
    if (await openLocalFile(p)) opened++;
  }
  if (!opened) toast('没有可打开的文件', 'err');
  else hideLanding();
}

async function openLocalFile(path) {
  let d;
  try {
    const r = await fetch('/api/local-open', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    d = await r.json();
  } catch (e) {
    toast('打开失败：' + e.message, 'err');
    return false;
  }
  if (!d.ok) { toast(d.error || '打开失败', 'err'); return false; }
  return applyOpenedDoc(d);
}

/* 本地打开和上传打开共用：把服务端转换结果落到编辑器里 */
function applyOpenedDoc(d) {
  if (d.kind === 'pdf') return openPdfFromLocal(d).then(() => true);

  // 已经开过同一个文件（同目录同名）就直接切过去，避免堆出一排重复标签
  const exist = state.files.findIndex((f) => f.name === d.name && (f.sourceDir || '') === (d.dir || ''));
  if (exist >= 0) {
    saveCurrent();
    state.active = exist;
    $('#md').value = state.files[exist].content;
    renderFileTabs(); updateCount(); renderGutter(); doPreview();
    toast(`已切换到 ${d.name}`, 'ok');
    return true;
  }

  saveCurrent();
  if (state.files.length === 1 && !state.files[0].content.trim()) state.files = [];
  state.files.push({ name: d.name, content: d.content, sourceDir: d.dir });
  state.active = state.files.length - 1;
  $('#md').value = d.content;
  renderFileTabs(); updateCount(); renderGutter(); doPreview();
  if (d.converted) {
    const where = d.media ? '，图片已提取到同目录' : '';
    toast(`已把 ${d.origin || d.name} 转成 Markdown${where}`, 'ok');
  } else {
    toast(`已打开 ${d.name}`, 'ok');
  }
  return true;
}

function updateCount() {
  const text = $('#md').value;
  const chars = text.replace(/\s/g, '').length;
  const lines = text.split('\n').length;
  $('#wordCount').textContent = `${chars} 字 · ${lines} 行`;
  updateEmptyHint();
}

/* 空文档时在工作区中间给一个统一入口，省掉「先选类型」这一步 */
function updateEmptyHint() {
  const box = $('#editorEmpty');
  if (!box) return;
  const empty = !($('#md').value || '').trim();
  box.classList.toggle('show', empty);
}

function renderGutter() {
  const n = $('#md').value.split('\n').length;
  const g = $('#gutter');
  g.innerHTML = Array.from({ length: n }, (_, i) => `<span class="ln">${i + 1}</span>`).join('');
  g.scrollTop = $('#md').scrollTop;
  markActiveLine();
}

function markActiveLine() {
  const md = $('#md');
  const g = $('#gutter');
  if (!md || !g) return;
  const line = md.value.slice(0, md.selectionStart).split('\n').length;
  const rows = g.children;
  for (let i = 0; i < rows.length; i++) rows[i].classList.toggle('on', i === line - 1);
}

/* ---------------- 转换 ---------------- */
async function doConvert() {
  saveCurrent();
  const btn = $('#btnConvert');
  const docs = state.files.map((f) => ({ name: f.name, content: withAssets(f.content),
                                         sourceDir: f.sourceDir || '' }));
  if (!docs.length) { toast('没有待转换的内容', 'err'); return; }
  // 有本地目录的文件由 pandoc 的 --resource-path 解析相对路径，不算缺失
  const missing = state.files.reduce((n, f) => n + (f.sourceDir ? 0 : missingImageCount(withAssets(f.content))), 0);
  if (missing) toast(`有 ${missing} 张图片未找到，请和 md 一起打开或拖入`, 'err');
  btn.disabled = true;
  const oldHtml = btn.innerHTML;
  btn.innerHTML = '<span class="spin"></span> 转换中…';
  const drawer = $('#drawer');
  $('#drawerBody').innerHTML = '<div style="color:var(--ink-dim);font-size:12px">正在调用 pandoc，请稍候…</div>';
  drawer.classList.add('open');
  $('#drawerBody').scrollTop = 0;
  try {
    const res = await fetch('/api/convert', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ docs, options: state.options, target: state.options.target, zip: docs.length > 1 }),
    });
    const d = await res.json();
    state.lastResult = d;
    renderResults(d);
    if (d.ok) toast(`转换完成，共 ${d.items.length} 个文件`, 'ok');
    else toast(d.errors?.[0]?.error || '转换失败', 'err');
  } catch (e) {
    $('#drawerBody').innerHTML = `<div class="errbox"><div class="t">请求失败</div><pre>${escapeHtml(e.message)}</pre></div>`;
    toast('请求失败', 'err');
  } finally {
    btn.disabled = false;
    btn.innerHTML = oldHtml;
  }
}

function renderResults(d) {
  const body = $('#drawerBody');
  const parts = [];

  const dlLabel = isDesktop() ? '浏览器中下载' : '下载';
  (d.items || []).forEach((it) => {
    const ext = (it.name.split('.').pop() || '').toUpperCase();
    parts.push(`<div class="result">
      <div class="ico">${ext}</div>
      <div class="meta"><div class="nm" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</div>
      <div class="sz">${fmtBytes(it.size)}${it.media?.length ? ` · ${it.media.length} 张图片` : ''}</div></div>
      <a class="dl" href="${it.url}" data-dl="${it.url}" download="${escapeHtml(it.name)}">${dlLabel}</a>
    </div>`);
  });

  if (d.zip) {
    parts.push(`<div class="result" style="border-color:var(--accent)">
      <div class="ico">ZIP</div>
      <div class="meta"><div class="nm">全部打包下载</div><div class="sz">${d.items.length} 个文件</div></div>
      <a class="dl" href="${d.zip}" data-dl="${d.zip}" download>${dlLabel}</a>
    </div>`);
  }

  (d.errors || []).forEach((e) => {
    parts.push(`<div class="errbox"><div class="t">${escapeHtml(e.name)} · ${escapeHtml(e.error)}</div>
      ${e.log ? `<pre>${escapeHtml(e.log)}</pre>` : ''}</div>`);
  });

  if (d.dir) {
    parts.push(`<div style="display:flex;gap:8px;margin:2px 0 10px">
      <button class="btn sm" onclick="revealDir()">打开输出文件夹</button>
      <button class="btn sm ghost" id="btnCmdFromResult">查看命令</button>
    </div>`);
    const keep = state.status?.retention;
    const txt = keep
      ? `请尽快下载：未下载的文件 ${Math.round(keep.undownloaded)} 秒后自动清理，`
        + `下载后 ${Math.round(keep.downloaded)} 秒回收后台副本。`
      : '转换完成后只会保留最终文件，过程文件已自动清理。';
    parts.push(`<div class="keepnote">${txt}</div>`);
  }

  if (d.log) {
    parts.push(`<div class="logbox"><div class="t">pandoc 日志</div><pre>${escapeHtml(d.log)}</pre></div>`);
  }

  body.innerHTML = parts.join('');
  const b = $('#btnCmdFromResult');
  if (b) b.onclick = () => showCommand(d.cmd);
}

function revealDir() {
  const job = state.lastResult?.job;
  if (!job) return;
  fetch('/api/reveal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job }),
  }).then((r) => r.json()).then((d) => {
    if (!d.ok) toast(d.error || '无法打开目录', 'err');
  });
}

/* ---------------- 命令行 ---------------- */
async function showCommand(cmdText) {
  const pre = $('#cmdText');
  pre.textContent = cmdText || '正在生成…';
  $('#cmdModal').classList.add('open');
  if (cmdText) return;
  try {
    const res = await fetch('/api/export-opts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ options: state.options, target: state.options.target }),
    });
    const d = await res.json();
    pre.textContent = d.cmd || d.error || '生成失败';
  } catch (e) {
    pre.textContent = '生成失败：' + e.message;
  }
}

/* ---------------- 通用设置 ---------------- */
const ACADEMIC_SIZES = { h1: 16, h2: 14, h3: 12, h4: 12, h5: 12, h6: 11 };
const ACADEMIC_COLORS = [
  ['000000', '学术黑'], ['1F3864', '深蓝'], ['8B1A1A', '暗红'],
  ['1F5B3D', '墨绿'], ['4A3F6B', '紫灰'], ['B45309', '棕橙'],
];

function paintGeneral() {
  // 全局字体下拉跟随正文
  if ($('#genFontCjk')) $('#genFontCjk').value = state.options.body.font_cjk || '';
  if ($('#genFontLatin')) $('#genFontLatin').value = state.options.body.font_latin || '';
  // 规范卡片高亮：跟随当前套用的预设
  $$('#presetCards .pcard').forEach((b) => {
    b.classList.toggle('on', b.dataset.preset === (state.currentPreset || 'paper'));
  });
  const now = $('#presetNow');
  if (now) now.textContent = PRESET_NAMES[state.currentPreset] || '自定义';
  // 配色圆盘高亮：取一级标题颜色
  const cur = (state.options.headings.h1.color || '000000').toUpperCase();
  $$('#globalPalette .swatch').forEach((b) => {
    b.classList.toggle('on', b.dataset.color === cur);
  });
}

function buildPalette() {
  const box = $('#globalPalette');
  if (!box) return;
  box.innerHTML = ACADEMIC_COLORS.map(([hex, name]) =>
    `<button class="swatch" data-color="${hex}" title="${name}" style="background:#${hex}"></button>`
  ).join('');
}

function applyGlobalColor(hex) {
  Object.values(state.options.headings).forEach((h) => { h.color = hex; });
  state.options.title_block.color = hex;
  syncUI(); syncHControls(); paintGeneral(); schedulePreview();
  toast('已应用配色到所有标题');
}

function applyGlobalFont(cjk, latin) {
  const set = (obj) => {
    if (cjk) obj.font_cjk = cjk;
    if (latin) obj.font_latin = latin;
  };
  set(state.options.body);
  Object.values(state.options.headings).forEach(set);
  set(state.options.title_block);
  syncUI(); syncHControls(); paintGeneral(); schedulePreview();
  toast('已应用字体到全文');
}

function applyGlobalSize() {
  Object.entries(ACADEMIC_SIZES).forEach(([k, v]) => {
    state.options.headings[k].size = v;
  });
  state.options.title_block.size = 18;
  syncUI(); syncHControls(); renderHChips(); schedulePreview();
  toast('标题字号已按学术比例重排');
}

function bindGeneral() {
  buildPalette();
  paintGeneral();
  $('#presetCards').addEventListener('click', (e) => {
    const card = e.target.closest('.pcard');
    if (!card) return;
    applyPreset(card.dataset.preset);
  });
  // 这里的下拉只改正文，避免「只是看一眼字体」就把所有标题字体冲掉；
  // 要覆盖全部层级，按下面的「应用到全文」。
  $('#genFontCjk').addEventListener('change', (e) => {
    state.options.body.font_cjk = e.target.value;
    syncUI(); syncHControls(); schedulePreview();
  });
  $('#genFontLatin').addEventListener('change', (e) => {
    state.options.body.font_latin = e.target.value;
    syncUI(); syncHControls(); schedulePreview();
  });
  $('#btnApplyGlobalFont').onclick = () => {
    applyGlobalFont($('#genFontCjk').value, $('#genFontLatin').value);
  };
  $('#btnApplyGlobalSize').onclick = applyGlobalSize;
  $('#globalPalette').addEventListener('click', (e) => {
    const b = e.target.closest('.swatch');
    if (b) applyGlobalColor(b.dataset.color);
  });
  $('#btnRestoreAcademic').onclick = () => {
    if (!confirm('恢复为出厂的学术论文默认配置？当前改动会丢失。')) return;
    state.options = deepClone(state.defaults);
    state.currentPreset = 'paper';
    try { localStorage.setItem('ps-preset', 'paper'); } catch (e) { /* ignore */ }
    syncUI(); syncHControls(); renderHChips(); paintGeneral(); schedulePreview();
    toast('已恢复学术默认');
  };
}

/* ---------------- 预设 ---------------- */
const PRESETS = {
  gov: () => ({
    body: { font_cjk: '仿宋', font_latin: 'Times New Roman', size: 16, line: 1.75, indent: 2, align: 'both', before: 0, after: 0 },
    headings: {
      h1: { size: 22, bold: true, italic: false, color: '000000', align: 'center', before: 18, after: 12 },
      h2: { size: 16, bold: true, italic: false, color: '000000', align: 'left', before: 12, after: 6 },
      h3: { size: 16, bold: true, italic: false, color: '000000', align: 'left', before: 10, after: 4 },
    },
    page: { m_top: 37, m_bottom: 35, m_left: 28, m_right: 26 },
    title_block: { size: 26, bold: true, color: '000000', align: 'center' },
  }),
  paper: () => ({
    // 学术论文标准：宋体小四正文、黑体标题、全篇黑色、三线表、A4、正文左对齐
    body: { font_cjk: '宋体', font_latin: 'Times New Roman', size: 12, line: 1.5, indent: 2, align: 'left', before: 0, after: 0 },
    headings: {
      h1: { size: 16, bold: true, italic: false, color: '000000', align: 'center', before: 18, after: 10, font_cjk: '黑体', font_latin: '' },
      h2: { size: 14, bold: true, italic: false, color: '000000', align: 'left', before: 14, after: 8, font_cjk: '黑体', font_latin: '' },
      h3: { size: 12, bold: true, italic: false, color: '000000', align: 'left', before: 12, after: 6, font_cjk: '黑体', font_latin: '' },
      h4: { size: 12, bold: true, italic: false, color: '000000', align: 'left', before: 10, after: 4, font_cjk: '黑体', font_latin: '' },
      h5: { size: 12, bold: true, italic: false, color: '000000', align: 'left', before: 8, after: 4, font_cjk: '黑体', font_latin: '' },
      h6: { size: 11, bold: true, italic: false, color: '000000', align: 'left', before: 8, after: 4, font_cjk: '黑体', font_latin: '' },
    },
    title_block: { size: 18, bold: true, italic: false, color: '000000', align: 'center', font_cjk: '黑体', font_latin: '' },
    page: { paper: 'A4', m_top: 25, m_bottom: 25, m_left: 25, m_right: 25 },
    table: { style: 'three_line' },
    layout: { columns: 1 },
    number_sections: false,
  }),
  report: () => ({
    body: { font_cjk: '微软雅黑', font_latin: 'Segoe UI', size: 10.5, line: 1.7, indent: 0, align: 'both', before: 0, after: 8 },
    headings: {
      h1: { size: 22, bold: true, italic: false, color: '1F3864', align: 'left', before: 20, after: 10 },
      h2: { size: 16, bold: true, italic: false, color: '2E5496', align: 'left', before: 16, after: 8 },
      h3: { size: 13, bold: true, italic: false, color: '2E5496', align: 'left', before: 12, after: 6 },
    },
    page: { m_top: 25, m_bottom: 25, m_left: 25, m_right: 25 },
  }),
  minimal: () => ({
    body: { font_cjk: '宋体', font_latin: 'Georgia', size: 11.5, line: 1.8, indent: 0, align: 'left', before: 0, after: 12 },
    headings: {
      h1: { size: 20, bold: true, italic: false, color: '1A1A1A', align: 'left', before: 24, after: 12 },
      h2: { size: 15, bold: true, italic: false, color: '333333', align: 'left', before: 18, after: 8 },
      h3: { size: 13, bold: false, italic: false, color: '444444', align: 'left', before: 14, after: 6 },
    },
    page: { m_top: 28, m_bottom: 28, m_left: 32, m_right: 32 },
  }),
};

function applyPreset(key) {
  const fn = PRESETS[key];
  if (!fn) return;
  state.currentPreset = key;
  const patch = fn();
  Object.entries(patch).forEach(([k, v]) => {
    if (k === 'headings') {
      Object.entries(v).forEach(([lvl, hv]) => Object.assign(state.options.headings[lvl], hv));
    } else if (typeof v === 'object' && v) {
      Object.assign(state.options[k], v);
    } else {
      state.options[k] = v;
    }
  });
  syncUI();
  syncHControls();
  renderHChips();
  paintGeneral();
  schedulePreview();
  try { localStorage.setItem('ps-preset', key); } catch (e) { /* ignore */ }
  toast(`已套用「${PRESET_NAMES[key] || key}」`);
}

/* ---------------- 设置弹窗 ---------------- */
function openSettings(tab) {
  const m = $('#settingsModal');
  if (!m) return;
  selectSettingsTab(tab || 'general');
  m.classList.add('open');
  loadModelConfig();
  paintAbout();
}

function closeSettings() {
  $('#settingsModal')?.classList.remove('open');
}

function selectSettingsTab(tab) {
  $$('#settingsTabs button').forEach((b) => b.classList.toggle('on', b.dataset.stab === tab));
  $$('#settingsPanels .set-pane').forEach((p) => p.classList.toggle('on', p.dataset.spanel === tab));
}

function paintModelForm(cfg) {
  if (!$('#stBase')) return;
  $('#stBase').value = cfg.base || '';
  $('#stBase').placeholder = cfg.defaultBase || 'https://api.deepseek.com';
  $('#stModel').value = cfg.model || '';
  $('#stModel').placeholder = cfg.defaultModel || 'deepseek-flash';
  $('#stKey').value = '';
  $('#stKey').placeholder = cfg.hasKey ? `已保存 ${cfg.masked}（留空则沿用）` : 'sk-…';
  $('#stKeyState').textContent = cfg.hasKey ? cfg.masked : '未配置';
  const pm = $('#stPymupdf');
  if (pm) {
    pm.textContent = cfg.pymupdf === false ? '缺少（pip install pymupdf）' : '可用';
    pm.style.color = cfg.pymupdf === false ? 'var(--warn)' : '';
  }
}

async function loadModelConfig() {
  try {
    const d = await (await fetch('/api/config')).json();
    if (!d.ok) return;
    state.status.pdf = Object.assign({}, state.status.pdf, d);
    paintModelForm(state.status.pdf);
    paintPdfKeyState();
    paintAbout();
  } catch (e) { /* 忽略：状态条仍有初始值 */ }
}

async function saveModelConfig(patch) {
  try {
    const res = await fetch('/api/config', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    const d = await res.json();
    if (!d.ok) throw new Error(d.error || '保存失败');
    state.status.pdf = Object.assign({}, state.status.pdf, d);
    paintModelForm(state.status.pdf);
    paintPdfKeyState();
    paintAbout();
    return d;
  } catch (e) {
    toast('保存失败：' + e.message, 'err');
    return null;
  }
}

async function testModelConnection() {
  const box = $('#stTestResult');
  if (!box) return;
  box.hidden = false;
  box.classList.remove('hidden');
  box.className = 'note';
  box.style.color = '';
  box.textContent = '正在连接…';
  try {
    const res = await fetch('/api/model/test', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        base: $('#stBase').value.trim(),
        model: $('#stModel').value.trim(),
        api_key: $('#stKey').value.trim(),
      }),
    });
    const d = await res.json();
    if (d.ok) {
      const names = (d.models || []).slice(0, 6).join('、');
      box.innerHTML = `连接成功：<b>${escapeHtml(d.base)}</b><br>模型 ${escapeHtml(d.model)}`
        + (d.known ? '' : ' <span style="color:var(--warn)">（不在返回的模型列表里，确认拼写）</span>')
        + (names ? `<br>可用：${escapeHtml(names)}${d.models.length > 6 ? ' …' : ''}` : '');
    } else {
      box.innerHTML = `<span style="color:var(--danger)">连接失败：${escapeHtml(d.error || '未知错误')}</span>`;
    }
  } catch (e) {
    box.innerHTML = `<span style="color:var(--danger)">请求失败：${escapeHtml(e.message)}</span>`;
  }
}

async function clearModelKey() {
  if (!confirm('清除本机保存的 API Key？PDF 识别会立刻不可用。')) return;
  const d = await saveModelConfig({ clear: true });
  if (d) {
    $('#stTestResult').hidden = true;
    toast('已清除 API Key', 'ok');
  }
}

function paintAbout() {
  const s = state.status || {};
  if (!$('#stPandoc')) return;
  $('#stPandoc').textContent = s.pandoc
    ? `${s.pandoc}${s.pandocPath ? ' · ' + s.pandocPath : ''}`
    : '未安装（仅能导出 HTML）';
  const eng = s.engines || {};
  const tex = ['xelatex', 'lualatex', 'pdflatex'].filter((k) => eng[k]);
  const bits = [];
  if (eng.web) bits.push('Web');
  if (tex.length) bits.push(tex.join(' / '));
  $('#stEngines').textContent = bits.length ? bits.join(' · ') : '不可用';
  $('#stBrowser').textContent = s.browser ? String(s.browser).split(/[\\/]/).pop() : '未找到';
  const f = s.fonts || {};
  $('#stFonts').textContent = `${(f.cjk || []).length} 中文 / ${(f.latin || []).length} 西文`;
  const cfg = s.pdf || {};
  $('#stModelInfo').textContent = cfg.hasKey
    ? `${cfg.model || ''} · ${cfg.masked || '已配置'}`
    : '未配置（PDF 识别不可用）';
  $('#stOutput').textContent = s.outputDir || '—';
}

function bindSettings() {
  $('#btnSettings').onclick = () => openSettings();
  $('#btnOpenSettings').onclick = () => openSettings();
  $('#settingsClose').onclick = closeSettings;
  $('#settingsDone').onclick = closeSettings;
  $('#settingsModal').addEventListener('click', (e) => {
    if (e.target.id === 'settingsModal') closeSettings();
  });
  $('#settingsTabs').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-stab]');
    if (b) selectSettingsTab(b.dataset.stab);
  });
  $('#stSaveModel').onclick = async () => {
    const patch = { base: $('#stBase').value.trim(), model: $('#stModel').value.trim() };
    const key = $('#stKey').value.trim();
    if (key) patch.api_key = key;
    const d = await saveModelConfig(patch);
    if (d) toast('模型服务配置已保存', 'ok');
  };
  $('#stTestKey').onclick = testModelConnection;
  $('#stClearKey').onclick = clearModelKey;
  $('#pdfGoSettings').onclick = () => {
    $('#pdfModal').classList.remove('open');
    openSettings('model');
  };
  $('#themeSeg').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    setTheme(b.dataset.val);
    paintThemeTitle();
  });
  $('#btnOpenOutput').onclick = async () => {
    try {
      const d = await (await fetch('/api/reveal-output', { method: 'POST' })).json();
      if (!d.ok) toast(d.error || '无法打开输出目录', 'err');
    } catch (e) { toast('无法打开输出目录：' + e.message, 'err'); }
  };
  $('#btnAboutCmd').onclick = () => { closeSettings(); showCommand(''); };
}

/* ---------------- 初始化 ---------------- */
async function init() {
  let status;
  try {
    status = await (await fetch('/api/status')).json();
  } catch (e) {
    document.body.innerHTML = '<div style="padding:40px;color:#f0605a;font-family:monospace">无法连接后端服务，请重新运行 start.bat</div>';
    return;
  }
  state.status = status;
  state.defaults = deepClone(status.defaults);

  // 配置结构升级后丢弃旧缓存，避免老的彩色默认值盖住新的学术默认
  const savedVer = Number(localStorage.getItem('ps-opt-schema') || 0);
  let saved = localStorage.getItem('ps-options');
  if (saved && savedVer !== OPT_SCHEMA) {
    localStorage.removeItem('ps-options');
    saved = null;
  }
  state.options = saved ? mergeDeep(deepClone(status.defaults), JSON.parse(saved)) : deepClone(status.defaults);
  // 深合并，防止旧版本缺字段
  state.options = mergeDeep(deepClone(status.defaults), state.options);
  localStorage.setItem('ps-opt-schema', String(OPT_SCHEMA));
  resolveFonts(state.options);

  const savedFiles = localStorage.getItem('ps-files');
  state.files = savedFiles ? JSON.parse(savedFiles) : [{ name: '未命名.md', content: status.sample }];
  if (!state.files.length) state.files = [{ name: '未命名.md', content: status.sample }];

  // 环境状态条
  const chips = [];
  const okPandoc = !!status.pandoc;
  chips.push(`<span class="chip"><span class="dot${okPandoc ? '' : ' off'}"></span><b>${(status.pandoc || 'pandoc 未安装').replace(/^pandoc\s*/i, '')}</b></span>`);
  const tex = ['xelatex', 'lualatex', 'pdflatex'].filter((k) => status.engines?.[k]);
  const pdfLabel = [status.browser ? 'Web' : '', tex.length ? 'TeX' : ''].filter(Boolean).join(' + ') || '不可用';
  chips.push(`<span class="chip">PDF <b>${pdfLabel}</b></span>`);
  chips.push('<span class="chip" data-model></span>');
  $('#envChips').innerHTML = chips.join('');
  paintPdfKeyState();

  fillFonts();
  bindAll();
  bindGeneral();
  bindSettings();
  syncUI();
  renderHChips();
  syncHControls();

  $('#md').value = curFile().content;
  renderFileTabs();
  updateCount();
  renderGutter();

  // 预览 iframe
  const frame = $('#paper');
  frame.srcdoc = SKELETON;
  frame.addEventListener('load', () => {
    state.ready = true;
    doPreview();
    setTimeout(fitZoom, 120);
  });

  bindTitleControls();
  bindEvents();
  bindPdfFlow();
  paintThemeTitle();

  if (FONT_CORRECTED.length) {
    setTimeout(() => toast(`已自动替换本机缺少的字体：${[...new Set(FONT_CORRECTED)].join('、')}`), 400);
  }

  // 支持 #heading / #body 这类深链接，直接打开对应面板
  const hash = (location.hash || '').replace('#', '');
  if (['format', 'page', 'body', 'heading', 'extra'].includes(hash)) {
    const tab = $(`#tabs .tab[data-tab="${hash}"]`);
    if (tab) tab.click();
  } else if (hash === 'settings') {
    openSettings();
  }

  bindLanding();
  // 启动即显示入口页；带 ?work=1 或已有深链接时直接进工作区。
  // 注意不要用「文档是否为空」判断：初始示例文档本身非空，会把入口页挡掉。
  const resumes = new URLSearchParams(location.search).get('work');
  if (!resumes) showLanding();
  else hideLanding();
}

function mergeDeep(base, override) {
  const out = Array.isArray(base) ? base.slice() : Object.assign({}, base);
  if (!override || typeof override !== 'object') return out;
  Object.keys(override).forEach((k) => {
    if (override[k] && typeof override[k] === 'object' && !Array.isArray(override[k])
        && base[k] && typeof base[k] === 'object') {
      out[k] = mergeDeep(base[k], override[k]);
    } else if (override[k] !== undefined) {
      out[k] = override[k];
    }
  });
  return out;
}

function bindTitleControls() {
  const h = () => state.options.headings[state.hLevel];
  const sync = () => { syncHControls(); schedulePreview(); };

  $('#hSize').addEventListener('input', (e) => {
    h().size = num(e.target.value);
    $('#hSizeNum').value = h().size;
    $('#hSizeVal').textContent = fmt(h().size);
    paintRange(e.target);
    renderHSpecimen();
    renderHChips2();
    schedulePreview();
  });
  $('#hSizeNum').addEventListener('input', (e) => {
    h().size = num(e.target.value, 22);
    $('#hSize').value = h().size;
    paintRange($('#hSize'));
    $('#hSizeVal').textContent = fmt(h().size);
    renderHSpecimen();
    renderHChips2();
    schedulePreview();
  });
  $$('#hAlign button').forEach((b) => {
    b.onclick = () => {
      h().align = b.dataset.val;
      $$('#hAlign button').forEach((x) => x.classList.toggle('on', x === b));
      renderHSpecimen();
      schedulePreview();
    };
  });
  $$('#hStyle button').forEach((b) => {
    b.onclick = () => {
      const key = b.dataset.val === 'bold' ? 'bold' : 'italic';
      h()[key] = !h()[key];
      b.classList.toggle('on', !!h()[key]);
      renderHSpecimen();
      schedulePreview();
    };
  });
  $('#hFontCjk').addEventListener('change', (e) => {
    h().font_cjk = e.target.value;
    renderHSpecimen();
    schedulePreview();
  });
  $('#hFontLatin').addEventListener('change', (e) => {
    h().font_latin = e.target.value;
    renderHSpecimen();
    schedulePreview();
  });

  $('#hBefore').addEventListener('input', (e) => {
    h().before = num(e.target.value);
    $('#hBeforeVal').textContent = fmt(h().before);
    paintRange(e.target);
    schedulePreview();
  });
  $('#hAfter').addEventListener('input', (e) => {
    h().after = num(e.target.value);
    $('#hAfterVal').textContent = fmt(h().after);
    paintRange(e.target);
    schedulePreview();
  });
}

function renderHChips2() {
  $$('#hchips .hchip').forEach((b, i) => {
    const n = b.querySelector('.num');
    if (n) n.textContent = fmt(state.options.headings[HN[i]].size) + 'pt';
  });
}

function bindEvents() {
  // 选项卡
  $$('#tabs .tab').forEach((t) => {
    t.onclick = () => {
      $$('#tabs .tab').forEach((x) => x.classList.toggle('on', x === t));
      $$('.pane').forEach((p) => p.classList.toggle('on', p.dataset.pane === t.dataset.tab));
    };
  });

  // 格式卡片
  $$('#formats .fmt').forEach((b) => {
    b.onclick = () => {
      state.options.target = b.dataset.target;
      paintFormats();
      syncUI();
      schedulePreview();
    };
  });

  // 表格样式
  $$('#tableStyles .tstyle').forEach((b) => {
    b.onclick = () => {
      state.options.table.style = b.dataset.val;
      $$('#tableStyles .tstyle').forEach((x) => x.classList.toggle('on', x === b));
      schedulePreview();
    };
  });

  // 文档大标题字体
  $('#tFontCjk').addEventListener('change', (e) => {
    state.options.title_block.font_cjk = e.target.value;
    schedulePreview();
  });
  $('#tFontLatin').addEventListener('change', (e) => {
    state.options.title_block.font_latin = e.target.value;
    schedulePreview();
  });

  // 编辑器
  const md = $('#md');
  md.addEventListener('input', () => {
    saveCurrent();
    updateCount();
    renderGutter();
    schedulePreview();
  });
  md.addEventListener('scroll', () => { $('#gutter').scrollTop = md.scrollTop; });
  md.addEventListener('click', markActiveLine);
  md.addEventListener('keyup', markActiveLine);
  md.addEventListener('select', markActiveLine);
  md.addEventListener('keydown', (e) => {
    if (e.key === 'Tab') {
      e.preventDefault();
      const s = md.selectionStart, t = md.value;
      md.value = t.slice(0, s) + '  ' + t.slice(md.selectionEnd);
      md.selectionStart = md.selectionEnd = s + 2;
      saveCurrent(); updateCount(); renderGutter(); schedulePreview();
    }
  });

  // 文件：一条入口按扩展名自动分流
  $('#fileInput').addEventListener('change', (e) => {
    importFiles(e.target.files);
    e.target.value = '';
  });
  $('#imageInput').addEventListener('change', (e) => {
    importFiles(e.target.files);
    e.target.value = '';
  });
  $('#btnInsertImage').onclick = () => $('#imageInput').click();
  $('#btnOpen').onclick = pickAndOpen;
  $('#eeOpen').onclick = pickAndOpen;
  $('#eeBlank').onclick = newBlankDoc;

  // 直接粘贴剪贴板图片
  $('#md').addEventListener('paste', async (e) => {
    const items = Array.from(e.clipboardData?.items || []).filter((it) => it.type.startsWith('image/'));
    if (!items.length) return;
    e.preventDefault();
    const images = await Promise.all(items.map(async (it, i) => {
      const file = it.getAsFile();
      if (!file) return null;
      const name = file.name || `粘贴图片-${Date.now()}-${i + 1}.png`;
      const data = await readAsDataURL(file);
      if (data) addAsset(name, data);
      return { name, data };
    }));
    insertImagesAtCursor(images.filter(Boolean));
  });
  $('#btnSample').onclick = () => {
    saveCurrent();
    // 只有一个空白文档时直接占用它，否则新建标签页，不覆盖已有内容
    let name = '示例.md';
    if (state.files.length === 1 && !state.files[0].content.trim()) {
      state.files = [];
    } else {
      const used = new Set(state.files.map((f) => f.name));
      let n = 2;
      while (used.has(name)) { name = `示例-${n}.md`; n++; }
    }
    state.files.push({ name, content: state.status.sample, sourceDir: '' });
    state.active = state.files.length - 1;
    $('#md').value = curFile().content;
    renderFileTabs(); updateCount(); renderGutter(); doPreview();
    toast(`已新建 ${name}`, 'ok');
  };

  // 拖拽
  const editor = $('#editor');
  ['dragenter', 'dragover'].forEach((ev) => editor.addEventListener(ev, (e) => {
    e.preventDefault(); editor.classList.add('dragging');
  }));
  ['dragleave', 'drop'].forEach((ev) => editor.addEventListener(ev, (e) => {
    e.preventDefault();
    if (ev === 'drop' && e.dataTransfer.files.length) importFiles(e.dataTransfer.files);
    editor.classList.remove('dragging');
  }));

  // 缩放
  $('#zIn').onclick = () => setZoom(state.zoom + 0.1);
  $('#zOut').onclick = () => setZoom(state.zoom - 0.1);
  $('#zFit').onclick = fitZoom;

  // 转换
  $('#btnConvert').onclick = doConvert;
  $('#drawerClose').onclick = () => $('#drawer').classList.remove('open');

  // 主题切换
  paintThemeTitle();
  $('#btnTheme').onclick = toggleTheme;

  // 命令
  $('#cmdClose').onclick = () => $('#cmdModal').classList.remove('open');
  $('#btnCopyCmd').onclick = () => {
    const text = $('#cmdText').textContent;
    navigator.clipboard.writeText(text).then(
      () => toast('已复制到剪贴板', 'ok'),
      () => {
        const ta = document.createElement('textarea');
        ta.value = text; document.body.appendChild(ta); ta.select();
        document.execCommand('copy'); ta.remove();
        toast('已复制到剪贴板', 'ok');
      },
    );
  };
  $('#cmdModal').addEventListener('click', (e) => {
    if (e.target.id === 'cmdModal') $('#cmdModal').classList.remove('open');
  });

  // 边距联动
  $('#marginLink').onclick = () => {
    $('#marginLink').classList.toggle('on');
  };
  $$('input[data-margin]').forEach((inp) => {
    inp.addEventListener('input', () => {
      if (!$('#marginLink').classList.contains('on')) return;
      const v = num(inp.value);
      ['m_top', 'm_bottom', 'm_left', 'm_right'].forEach((k) => { state.options.page[k] = v; });
      $$('input[data-margin]').forEach((x) => { x.value = v; });
      updatePageInfo();
      schedulePreview();
    });
  });

  // 快捷键
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      // 在单行输入框里（API Key、路径等）不误触发转换；编辑器里仍可用
      const tag = (e.target.tagName || '').toUpperCase();
      if (tag === 'INPUT' && e.target.id !== 'md') return;
      e.preventDefault(); doConvert();
    }
    if (e.key === 'Escape') closeOverlays();
  });

  // 自动保存
  setInterval(() => { saveCurrent(); flushSave(); }, 3000);
  window.addEventListener('beforeunload', () => { saveCurrent(); flushSave(); });

  bindLayout();
}

/* ---------------- 布局：三栏宽度可调 + 窄屏视图 ---------------- */
const LAYOUT_KEY = 'ps-layout';
const LAYOUT_DEFAULT = { panel: 374, preview: 560 };

function applyWidths(w) {
  const ws = $('.workspace');
  if (!ws) return;
  ws.style.setProperty('--panel-w', w.panel + 'px');
  ws.style.setProperty('--preview-w', w.preview + 'px');
  const p = $('.panel'), pv = $('.preview');
  if (p) { p.style.width = w.panel + 'px'; p.style.flexBasis = w.panel + 'px'; }
  if (pv) { pv.style.flexBasis = w.preview + 'px'; }
}

function loadWidths() {
  try {
    const s = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
    return {
      panel: Math.max(280, Math.min(600, num(s.panel, LAYOUT_DEFAULT.panel))),
      preview: Math.max(300, Math.min(900, num(s.preview, LAYOUT_DEFAULT.preview))),
    };
  } catch (e) { return Object.assign({}, LAYOUT_DEFAULT); }
}

function saveWidths(w) {
  try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(w)); } catch (e) { /* ignore */ }
}

function bindLayout() {
  const ws = $('.workspace');
  if (!ws) return;
  const w = loadWidths();
  applyWidths(w);

  // 窄屏视图切换
  $$('#viewSwitch button').forEach((b) => {
    b.onclick = () => {
      $$('#viewSwitch button').forEach((x) => x.classList.toggle('on', x === b));
      ws.dataset.view = b.dataset.view;
      if (b.dataset.view === 'preview') setTimeout(fitZoom, 60);
    };
  });

  // 宽屏拖动分隔条
  const drag = (handle, side) => (e) => {
    if (window.innerWidth <= 980) return;
    e.preventDefault();
    handle.classList.add('drag');
    const startX = e.clientX;
    const base = Object.assign({}, loadWidths());
    const move = (ev) => {
      const dx = ev.clientX - startX;
      const total = ws.clientWidth - 12;
      if (side === 'panel') {
        base.panel = Math.max(280, Math.min(total - base.preview - 320, base.panel + dx));
      } else {
        base.preview = Math.max(300, Math.min(total - base.panel - 320, base.preview - dx));
      }
      applyWidths(base);
    };
    const up = () => {
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      handle.classList.remove('drag');
      saveWidths(base);
    };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  };
  $('#splitA').addEventListener('mousedown', drag($('#splitA'), 'panel'));
  $('#splitB').addEventListener('mousedown', drag($('#splitB'), 'preview'));
  const reset = () => { applyWidths(LAYOUT_DEFAULT); saveWidths(LAYOUT_DEFAULT); };
  $('#splitA').addEventListener('dblclick', reset);
  $('#splitB').addEventListener('dblclick', reset);
}

init();

/* ============================================================
   PDF 转 Markdown（文件按扩展名自动进来）
   ============================================================ */
const pdfState = { file: null, target: 'docx', polling: null, job: null };

async function openPdfFromFile(file, opts = {}) {
  if (!file || !isPdfFile(file)) { toast('请选择 PDF 文件', 'err'); return; }
  await onPdfFileChosen(file);
  openPdfModal(!!opts.auto);
}

async function openPdfFromLocal(d) {
  pdfState.file = { name: d.name, size: d.size || 0, b64: d.b64 };
  $('#pdfFileName').textContent = `${d.name} · ${fmtBytes(d.size || 0)}`;
  $('#pdfStart').disabled = false;
  openPdfModal(true);
}

/* PDF 弹窗里的模型状态提示，Key 统一在「设置 → 模型服务」里管理 */
function paintPdfKeyState() {
  const cfg = state.status?.pdf || {};
  const el = $('#pdfKeyState');
  if (!el) return;
  el.innerHTML = cfg.hasKey
    ? `模型服务：<b>${escapeHtml(cfg.model || '')}</b> · ${escapeHtml(cfg.masked || '')}`
    : '<span style="color:var(--warn)">未配置 API Key，PDF 识别不可用</span>';
  paintModelPill();
}

function paintModelPill() {
  const cfg = state.status?.pdf || {};
  const chip = $('.chip[data-model]');
  if (!chip) return;
  chip.innerHTML = `<span class="dot${cfg.hasKey ? '' : ' off'}"></span>识别 <b>${cfg.hasKey ? '已就绪' : '未配置'}</b>`;
}

/* 主题切换（顶栏、设置面板共用） */
function setTheme(next) {
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('ps-theme', next); } catch (e) { /* ignore */ }
  if (location.search) {
    try {
      const u = new URL(location.href);
      if (u.searchParams.has('theme')) { u.searchParams.delete('theme'); history.replaceState(null, '', u); }
    } catch (e) { /* ignore */ }
  }
  paintThemeTitle();
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  setTheme(next);
  toast(next === 'light' ? '已切换到浅色模式' : '已切换到暗色模式');
}

function paintThemeTitle() {
  const light = document.documentElement.dataset.theme === 'light';
  const a = $('#btnTheme');
  if (a) a.title = light ? '当前：浅色模式（点击切换）' : '当前：暗色模式（点击切换）';
  $$('#themeSeg button').forEach((b) => b.classList.toggle('on', b.dataset.val === (light ? 'light' : 'dark')));
}

/* 立即落盘，避免返回首页后内容还在内存里 */
function flushSave() {
  try {
    localStorage.setItem('ps-options', JSON.stringify(state.options));
    if (JSON.stringify(state.files).length < 400000) {
      localStorage.setItem('ps-files', JSON.stringify(state.files));
    }
  } catch (e) { /* 忽略配额错误 */ }
}

/* 立即落盘，避免关闭页面后内容还在内存里 */
function flushSave() {
  try {
    localStorage.setItem('ps-options', JSON.stringify(state.options));
    if (JSON.stringify(state.files).length < 400000) {
      localStorage.setItem('ps-files', JSON.stringify(state.files));
    }
  } catch (e) { /* 忽略配额错误 */ }
}

function openPdfModal(auto) {
  const m = $('#pdfModal');
  if (!m) return;
  paintPdfKeyState();
  $('#pdfProgress').hidden = true;
  $('#pdfBar').style.width = '0%';
  $('#pdfProgText').textContent = '准备中…';
  $('#pdfFoot').textContent = '公式转 LaTeX，图片按图区整体提取，表格转管道表';
  // 跟随编辑器当前选择的目标格式
  const cur = state.options?.target;
  if (cur && $$('#pdfFmts .pfmt').some((b) => b.dataset.target === cur)) pdfState.target = cur;
  paintPdfTargets();
  if (pdfState.file) {
    $('#pdfFileName').textContent = `${pdfState.file.name} · ${fmtBytes(pdfState.file.size || 0)}`;
    $('#pdfStart').disabled = false;
  } else {
    $('#pdfFileName').textContent = '尚未选择文件';
    $('#pdfStart').disabled = true;
  }
  m.classList.add('open');

  // 自动识别进来的 PDF：Key 就绪就直接开跑，省掉一次点击
  if (auto && pdfState.file) {
    if (state.status?.pdf?.hasKey) startPdfConvert();
    else toast('已识别 PDF，先在「设置 → 模型服务」配置 API Key', 'err');
  }
}

function paintPdfTargets() {
  $$('#pdfFmts .pfmt').forEach((b) => b.classList.toggle('on', b.dataset.target === pdfState.target));
}

async function pickPdf() {
  $('#pdfFile').click();
}

async function onPdfFileChosen(file) {
  if (!file) return;
  if (!isPdfFile(file)) {
    toast('请选择 PDF 文件', 'err');
    return;
  }
  const b64 = await readFileBase64(file);
  pdfState.file = { name: file.name, size: file.size, b64 };
  $('#pdfFileName').textContent = `${file.name} · ${fmtBytes(file.size)}`;
  $('#pdfStart').disabled = false;
}

function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => {
      const s = String(r.result || '');
      const i = s.indexOf(',');
      resolve(i >= 0 ? s.slice(i + 1) : s);
    };
    r.onerror = () => reject(new Error('读取文件失败'));
    r.readAsDataURL(file);
  });
}

async function startPdfConvert() {
  if (!pdfState.file) { toast('请先选择 PDF 文件', 'err'); return; }
  if (!state.status?.pdf?.hasKey) {
    toast('请先在「设置 → 模型服务」配置 API Key', 'err');
    $('#pdfModal').classList.remove('open');
    openSettings('model');
    return;
  }
  const btn = $('#pdfStart');
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = '转换中…';
  $('#pdfProgress').hidden = false;
  $('#pdfBar').style.width = '2%';
  $('#pdfProgText').textContent = '正在读取文件…';

  try {
    $('#pdfProgText').textContent = '正在上传并解析…';
    const res = await fetch('/api/pdf/convert', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pdf: pdfState.file.b64, name: pdfState.file.name,
                             target: pdfState.target, options: state.options }),
    });
    const d = await res.json();
    if (!d.ok) throw new Error(d.error || '启动转换失败');
    pdfState.job = d.job;
    pollPdf(d.job);
  } catch (e) {
    failPdf(e.message);
    btn.disabled = false;
    btn.textContent = old;
  }
}

function failPdf(msg) {
  $('#pdfProgText').innerHTML = `<span style="color:var(--danger)">${escapeHtml(msg)}</span>`;
  $('#pdfFoot').textContent = '转换失败，可修正后重试';
}

function stageText(d) {
  const total = d.total || 1;
  const cur = Math.min(d.page + 1, total);
  switch (d.stage) {
    case 'render': return `正在渲染第 ${cur} / ${total} 页…`;
    case 'vision': return `已识别 ${Math.min(d.page, total)} / ${total} 页（并发处理中）…`;
    case 'convert': return `正在转换为 ${pdfState.target.toUpperCase()}…`;
    case 'done': return '完成';
    default: return '排队中…';
  }
}

async function pollPdf(job) {
  clearInterval(pdfState.polling);
  const tick = async () => {
    try {
      const d = await (await fetch('/api/pdf/status?job=' + encodeURIComponent(job))).json();
      if (!d.ok) throw new Error(d.error || '任务已失效');
      const total = d.total || 1;
      let pct = 2;
      if (d.stage === 'render' || d.stage === 'vision') pct = Math.min(88, (d.page / total) * 88);
      else if (d.stage === 'convert') pct = 94;
      else if (d.done && d.success) pct = 100;
      $('#pdfBar').style.width = pct + '%';
      $('#pdfProgText').textContent = stageText(d);

      if (d.done) {
        clearInterval(pdfState.polling);
        if (!d.success) { failPdf(d.error || '转换失败'); restartPdfBtn(); return; }
        await finishPdf(job, d);
      }
    } catch (e) {
      clearInterval(pdfState.polling);
      failPdf(e.message);
      restartPdfBtn();
    }
  };
  pdfState.polling = setInterval(tick, 1500);
  tick();
}

function restartPdfBtn() {
  const btn = $('#pdfStart');
  btn.disabled = false;
  btn.textContent = '开始转换';
}

/* Escape 统一关闭所有弹层 */
function closeOverlays() {
  ['#cmdModal', '#pdfModal', '#settingsModal']
    .forEach((s) => $(s)?.classList.remove('open'));
  $('#drawer')?.classList.remove('open');
}

async function finishPdf(job, d) {
  // 取回 Markdown，载入编辑器，方便用户继续微调
  let md = '';
  try {
    const r = await (await fetch('/api/pdf/markdown?job=' + encodeURIComponent(job))).json();
    if (r.ok) md = r.markdown || '';
  } catch (e) { /* 忽略：仍可下载成品 */ }

  if (md) {
    saveCurrent();
    if (state.files.length === 1 && !state.files[0].content.trim()) state.files = [];
    const used = new Set(state.files.map((f) => f.name));
    let name = (d.stem || 'document') + '.md';
    let n = 2;
    while (used.has(name)) { name = `${d.stem || 'document'}-${n}.md`; n++; }
    state.files.push({ name, content: md, sourceDir: '' });
    state.active = state.files.length - 1;
    $('#md').value = md;
    renderFileTabs(); updateCount(); renderGutter(); doPreview();
  }

  $('#pdfModal').classList.remove('open');
  restartPdfBtn();
  toast(`PDF 已转换完成：${d.pages} 页 / ${d.figures} 图`, 'ok');

  // 展示成品下载
  const drawer = $('#drawer');
  const it = d.item;
  const dlLabel = isDesktop() ? '浏览器中下载' : '下载';
  const usage = d.usage || {};
  const parts = [];
  if (it) {
    parts.push(`<div class="result">
      <div class="ico">${(it.name.split('.').pop() || '').toUpperCase()}</div>
      <div class="meta"><div class="nm">${escapeHtml(it.name)}</div>
      <div class="sz">${fmtBytes(it.size)}</div></div>
      <a class="dl" href="${it.url}" data-dl="${it.url}" download="${escapeHtml(it.name)}">${dlLabel}</a>
    </div>`);
  }
  parts.push(`<div class="keepnote">PDF ${d.pages} 页，提取插图 ${d.figures} 张；`
    + `本次约消耗 ${(usage.input || 0) + (usage.output || 0)} tokens。`
    + `Markdown 已载入编辑器，可直接微调后再次转换。</div>`);
  const failed = d.failed || [];
  if (failed.length) {
    const list = failed.map((f) => `第 ${f[0]} 页：${escapeHtml(f[1])}`).join('；');
    parts.push(`<div class="keepnote" style="color:var(--warn)">有 ${failed.length} 页未能转换，正文中已用提示标出：${list}</div>`);
  }
  if (d.log) parts.push(`<div class="logbox"><div class="t">转换日志</div><pre>${escapeHtml(d.log)}</pre></div>`);
  $('#drawerBody').innerHTML = parts.join('');
  drawer.classList.add('open');
  $('#drawerBody').scrollTop = 0;
  paintFormats();
}

function newBlankDoc() {
  saveCurrent();
  let name = '未命名.md';
  const used = new Set(state.files.map((f) => f.name));
  let n = 2;
  while (used.has(name)) { name = `未命名-${n}.md`; n++; }
  state.files.push({ name, content: '', sourceDir: '' });
  state.active = state.files.length - 1;
  $('#md').value = '';
  renderFileTabs(); updateCount(); renderGutter(); doPreview();
  $('#md').focus();
  toast(`已新建 ${name}`, 'ok');
}

function bindPdfFlow() {
  const close = $('#pdfClose');
  if (close) close.onclick = () => $('#pdfModal').classList.remove('open');
  const modal = $('#pdfModal');
  if (modal) modal.addEventListener('click', (e) => {
    if (e.target === modal) modal.classList.remove('open');
  });
  const pick = $('#pdfPick');
  if (pick) pick.onclick = pickPdf;
  const fileInp = $('#pdfFile');
  if (fileInp) fileInp.addEventListener('change', (e) => {
    onPdfFileChosen(e.target.files[0]);
    e.target.value = '';
  });
  $$('#pdfFmts .pfmt').forEach((b) => {
    b.onclick = () => {
      pdfState.target = b.dataset.target;
      // 反向同步到编辑器，转换后编辑器里的目标格式保持一致
      state.options.target = pdfState.target;
      paintFormats();
      paintPdfTargets();
      $('#pdfFoot').textContent = `目标：${pdfState.target.toUpperCase()} · 公式转 LaTeX，图片按图区整体提取`;
    };
  });
  const start = $('#pdfStart');
  if (start) start.onclick = startPdfConvert;

  // 深链：?pdf=1 直接打开 PDF 面板（也便于排查）
  try {
    if (new URLSearchParams(location.search).get('pdf')) openPdfModal(false);
  } catch (e) {}
}
