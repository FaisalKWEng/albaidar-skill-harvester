'use strict'
// واجهة البيدر: صفحة واحدة بلا مكتبات. كل نص يأتي من المواد يُكتب نصًا لا شيفرة، فلا innerHTML هنا أبدًا.
;(() => {
  const TOKEN = document.querySelector('meta[name="albaidar-token"]')?.content || ''
  const $ = (s, r = document) => r.querySelector(s)
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s))
  const PAGE = 50
  const MAX_FILE = 15 * 1024 * 1024
  const TABS = ['inbox', 'picks', 'manager', 'branches', 'library', 'log']

  const CRAFT = { writing: 'كتابة', video: 'فيديو', image: 'صورة', publishing: 'نشر' }
  const AXIS = {
    hook: 'الافتتاح', structure: 'البنية', pacing: 'الإيقاع', tone: 'النبرة', visual: 'الصورة', explain: 'الشرح',
    suspense: 'التشويق', sound: 'الصوت', ending: 'الخاتمة', character: 'الشخصية', publishing: 'النشر',
    packaging: 'التغليف', image_design: 'تصميم الصورة', post: 'المنشور'
  }
  const FORM = { any: 'كل قالب', short: 'قصير', long: 'طويل' }
  const MATURITY = { candidate: 'مرشّحة', repeated: 'مكرَّرة', tried: 'مجرَّبة', proven: 'مثبتة' }
  const DEST = { pending: 'تنتظر', delivered: 'سُلّمت', rejected: 'مستبعدة', hold: 'معلّقة', send: 'تُرسل' }
  const LEDGER_ST = { delivered: 'سُلّم', pending: 'ينتظر', rejected: 'مرفوض' }
  const PROG_ST = { active: 'قائم', proposed: 'مقترح', pending_definition: 'ناقص التعريف' }
  const BY = { owner: 'أنت', baidar: 'البيدر', system: 'النظام' }
  const STATUS_TABS = [
    { id: 'pending', label: 'تنتظر الحصاد', statuses: ['pending'] },
    { id: 'candidate', label: 'مرشّحة', statuses: ['candidate'], private: true },
    { id: 'deferred', label: 'مؤجّلة', statuses: ['deferred'] },
    { id: 'harvested', label: 'حُصدت', statuses: ['harvested'] },
    { id: 'out', label: 'متروكة وملغاة', statuses: ['skipped', 'cancelled', 'rejected'] },
    { id: 'all', label: 'الكل', statuses: null }
  ]
  const QUICK = ['ما حال البيدر؟', 'افرز المرشّحات', 'احصد', 'وزّع وابنِ الدفاتر', 'ما الذي ينتظر قراري؟']
  const URLISH = /^(https?:\/\/\S+|www\.\S+|([\w-]+\.)+[a-z]{2,}(\/\S*)?)$/i

  const S = {
    meta: null, branchNames: {}, overview: null, tab: null,
    filter: { st: 'pending', kind: '', cat: '', q: '' }, reveal: false,
    items: [], total: 0, offset: 0, units: [], openId: null, files: [], listSeq: 0, roundPoll: null,
    pickFiles: [], picks: []
  }

  // ---------------------------------------------------------------- أدوات

  function el (tag, props, ...kids) {
    const n = document.createElement(tag)
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue
        if (k === 'class') n.className = v
        else if (k === 'text') n.textContent = v
        else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v)
        else if (typeof v !== 'string' && k in n) n[k] = v
        else n.setAttribute(k, v === true ? '' : String(v))
      }
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue
      n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)))
    }
    return n
  }

  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\/[^\s]+$/i.test(u.trim())) ? u.trim() : null
  const short = (s, n = 50) => { s = String(s || ''); return s.length > n ? s.slice(0, n - 1) + '…' : s }
  const statusLabel = (s) => (S.meta?.statuses || []).find(x => x.id === s)?.label || s
  const viaLabel = (v) => (S.meta?.vias || []).find(x => x.id === v)?.label || v || ''
  const GEN = (g) => !g ? '' : g === 'general' ? 'عامة' : g === 'rare' ? 'نادرة' : String(g).startsWith('topic:') ? 'لنوع: ' + String(g).slice(6) : g

  function fmtTime (iso) {
    if (!iso) return ''
    const d = new Date(iso)
    if (isNaN(d)) return String(iso)
    try { return d.toLocaleString('ar-u-nu-latn', { dateStyle: 'medium', timeStyle: 'short' }) } catch { return d.toLocaleString() }
  }
  function fmtDur (ms) {
    const s = Math.max(0, Math.round(ms / 1000))
    if (s < 60) return `${s} ث`
    const m = Math.floor(s / 60)
    return `${m} د ${s % 60} ث`
  }
  function modelName (m) {
    const s = String(m || '')
    const fam = /fable/.test(s) ? 'فيبل' : /opus/.test(s) ? 'أوبس' : /sonnet/.test(s) ? 'سونت' : /haiku/.test(s) ? 'هايكو' : ''
    const ver = (s.match(/(\d+)-(\d+)/) || []).slice(1).join('.')
    return fam ? `${fam}${ver ? ' ' + ver : ''}` : s
  }
  function titleOf (it) {
    return it.title_shown || it.title || (it.text ? String(it.text).split('\n')[0].slice(0, 120) : '') || it.ref || it.id
  }

  let toastTimer = null
  function toast (msg, bad = false) {
    const t = $('#toast')
    t.textContent = msg
    t.className = 'toast' + (bad ? ' bad' : '')
    t.hidden = false
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { t.hidden = true }, bad ? 7000 : 3500)
  }
  const fail = (e) => toast(e?.message || String(e), true)

  // زر يطلب ضغطة ثانية للتأكيد بدل نافذة المتصفح
  function confirmClick (btn, label, fn) {
    if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.orig; fn(); return }
    btn.dataset.orig = btn.textContent
    btn.dataset.armed = '1'
    btn.textContent = label
    setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.orig } }, 5000)
  }

  let reloading = false
  async function api (op, body = {}) {
    let res
    try {
      res = await fetch('/api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Albaidar-Token': TOKEN },
        body: JSON.stringify({ ...body, op })
      })
    } catch {
      throw new Error('تعذّر الاتصال بخادم البيدر. هل هو يعمل؟')
    }
    let data = null
    try { data = await res.json() } catch { /* رد غير مفهوم */ }
    if (res.status === 403 && !reloading) {
      reloading = true
      toast('أُعيد تشغيل خادم البيدر، فأعيد تحميل الصفحة…', true)
      setTimeout(() => location.reload(), 1500)
    }
    if (!data) throw new Error(`رد غير مفهوم من خادم البيدر (${res.status}).`)
    if (!data.ok) { const e = new Error(data.error || 'خطأ'); e.code = data.code; throw e }
    return data
  }

  // ---------------------------------------------------------------- عرض النص المنسّق (بلا innerHTML)

  const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/
  const INLINE = /(\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s<>()]*[^\s<>().,،؛:!?»"']))/g
  const isBlockStart = (l) => /^\s*#{1,6}\s/.test(l) || /^\s*```/.test(l) || /^\s*>/.test(l) || /^\s*\|/.test(l) || LIST.test(l)
  const link = (url, text) => el('a', { href: url, target: '_blank', rel: 'noopener noreferrer', text })

  function inline (s) {
    const frag = document.createDocumentFragment()
    const re = new RegExp(INLINE.source, 'g')
    let last = 0
    let m
    while ((m = re.exec(s))) {
      if (m.index > last) frag.append(s.slice(last, m.index))
      if (m[2] != null) frag.append(el('strong', { text: m[2] }))
      else if (m[3] != null) frag.append(el('code', { text: m[3] }))
      else if (m[4] != null) frag.append(link(m[5], m[4]))
      else if (m[6] != null) frag.append(link(m[6], m[6]))
      last = re.lastIndex
    }
    if (last < s.length) frag.append(s.slice(last))
    return frag
  }

  function parseList (lines, start) {
    const m0 = lines[start].match(LIST)
    const base = m0[1].length
    const list = el(/\d/.test(m0[2]) ? 'ol' : 'ul')
    let i = start
    let lastLi = null
    while (i < lines.length) {
      const l = lines[i]
      if (!l.trim()) {
        const nx = lines[i + 1]
        if (nx && LIST.test(nx) && nx.match(LIST)[1].length >= base) { i++; continue }
        break
      }
      const m = l.match(LIST)
      if (m) {
        const ind = m[1].length
        if (ind < base) break
        if (ind > base && lastLi) { const [sub, next] = parseList(lines, i); lastLi.append(sub); i = next; continue }
        lastLi = el('li', null, inline(m[3]))
        list.append(lastLi)
        i++
        continue
      }
      if (lastLi && /^\s+\S/.test(l) && !isBlockStart(l)) { lastLi.append(' ', inline(l.trim())); i++; continue }
      break
    }
    return [list, i]
  }

  function parseTable (lines, i) {
    const cells = (l) => {
      let s = l.trim()
      if (s.startsWith('|')) s = s.slice(1)
      if (s.endsWith('|')) s = s.slice(0, -1)
      return s.split('|').map(c => c.trim())
    }
    const head = cells(lines[i])
    i += 2
    const tbody = el('tbody')
    while (i < lines.length && /^\s*\|/.test(lines[i])) {
      tbody.append(el('tr', null, cells(lines[i]).map(c => el('td', null, inline(c)))))
      i++
    }
    return [el('table', null, el('thead', null, el('tr', null, head.map(c => el('th', null, inline(c))))), tbody), i]
  }

  function md (src) {
    const frag = document.createDocumentFragment()
    let text = String(src || '').replace(/\r\n?/g, '\n')
    if (text.startsWith('---\n')) {
      const end = text.indexOf('\n---', 4)
      if (end > 0) {
        const dl = el('dl', { class: 'kv front' })
        for (const l of text.slice(4, end).split('\n')) {
          const k = l.indexOf(':')
          if (k > 0) dl.append(el('dt', { text: l.slice(0, k).trim() }), el('dd', { text: l.slice(k + 1).trim().replace(/^"(.*)"$/, '$1') }))
        }
        frag.append(dl)
        const after = text.indexOf('\n', end + 1)
        text = after < 0 ? '' : text.slice(after + 1)
      }
    }
    const lines = text.split('\n')
    let i = 0
    while (i < lines.length) {
      const line = lines[i]
      if (!line.trim()) { i++; continue }
      if (/^\s*```/.test(line)) {
        const buf = []
        i++
        while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++])
        i++
        frag.append(el('pre', null, el('code', { text: buf.join('\n') })))
        continue
      }
      const h = line.match(/^\s*(#{1,6})\s+(.*)$/)
      if (h) { frag.append(el('h' + Math.min(6, h[1].length + 1), null, inline(h[2]))); i++; continue }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { frag.append(el('hr')); i++; continue }
      if (/^\s*\|/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        const [t, next] = parseTable(lines, i)
        frag.append(t)
        i = next
        continue
      }
      if (/^\s*>/.test(line)) {
        const buf = []
        while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, ''))
        frag.append(el('blockquote', null, md(buf.join('\n'))))
        continue
      }
      if (LIST.test(line)) { const [l, next] = parseList(lines, i); frag.append(l); i = next; continue }
      const buf = [line.trim()]
      i++
      while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i]) && !/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(lines[i])) buf.push(lines[i++].trim())
      frag.append(el('p', null, inline(buf.join(' '))))
    }
    return frag
  }

  // ---------------------------------------------------------------- الوارد: لوحة الحال

  async function loadOverview () {
    try {
      const r = await api('overview')
      S.overview = r
      renderOverview()
      renderChips()
      setMgrStatus(r.manager)
      const running = !!r.round_running
      if (running && !S.roundPoll) S.roundPoll = setInterval(loadOverview, 10000)
      if (!running && S.roundPoll) { clearInterval(S.roundPoll); S.roundPoll = null; refreshList() }
    } catch (e) { fail(e) }
  }

  function stat (n, label) { return el('div', { class: 'stat' }, el('b', { text: String(n) }), el('span', { text: label })) }

  function renderOverview () {
    const o = S.overview
    const st = o.stats || {}
    const bs = st.by_status || {}
    const running = !!o.round_running
    const lines = o.daily_lines
    const startBtn = el('button', { type: 'button', class: 'btn primary', text: running ? 'تعمل…' : 'شغّل الجولة المحلية', disabled: running })
    startBtn.addEventListener('click', () => confirmClick(startBtn, 'اضغط ثانية للتأكيد', startRound))
    $('#overview').replaceChildren(
      stat(bs.pending || 0, 'معتمدة تنتظر الحصاد'),
      stat(st.ready || 0, 'جاهزة للحصاد الآن'),
      stat(st.waiting_reader || 0, 'تنتظر العين أو القارئ'),
      stat(bs.candidate || 0, 'مرشّحة تنتظر الفرز'),
      stat(bs.harvested || 0, 'حُصدت'),
      stat(st.comments_waiting || 0, 'تعليقات تنتظر البيدر'),
      el('div', { class: 'round' + (running ? ' running' : '') },
        el('div', null,
          el('b', { text: running ? 'الجولة المحلية تعمل الآن…' : 'آخر جولة محلية' }),
          lines && lines.length
            ? el('ul', null, lines.map(l => el('li', { text: l })))
            : el('div', { class: 'muted small', text: 'لم تجرِ الجولة المحلية بعد على هذا الجهاز. تجمع مرشّحات سجل التصفح، وتقرأ الصفحات المعتمدة، وتشغّل العين لثلاثة فيديوهات.' })),
        el('div', { class: 'actions' },
          el('button', { type: 'button', class: 'btn', text: 'سجل الجولة', onclick: showRoundLog }),
          startBtn))
    )
  }

  async function startRound () {
    try {
      const r = await api('round_start')
      toast(r.started ? 'بدأت الجولة المحلية. ستظهر حصيلتها هنا حين تنتهي.' : 'جولة أخرى تعمل الآن.')
      loadOverview()
    } catch (e) { fail(e) }
  }

  async function showRoundLog () {
    try {
      const r = await api('round_log')
      openDrawer(el('h2', { text: r.name ? 'سجل آخر جولة' : 'لا سجل بعد' }),
        r.text ? el('pre', { class: 'report', text: r.text }) : el('p', { class: 'muted', text: 'لم تجرِ الجولة المحلية بعد.' }))
    } catch (e) { fail(e) }
  }

  // ---------------------------------------------------------------- الوارد: الإضافة

  function renderFiles () {
    $('#add-filelist').replaceChildren(...S.files.map((f, i) => el('li', null,
      `${f.name} (${Math.max(1, Math.round(f.size / 1024))} ك.ب)`,
      el('button', { type: 'button', class: 'btn sm ghost', text: 'إزالة', onclick: () => { S.files.splice(i, 1); renderFiles() } }))))
  }
  function addFiles (list) {
    for (const f of Array.from(list || [])) {
      if (f.size > MAX_FILE) { toast(`«${f.name}» أكبر من خمسة عشر ميغابايت.`, true); continue }
      S.files.push(f)
    }
    renderFiles()
  }
  function fileB64 (f) {
    return new Promise((resolve, reject) => {
      const rd = new FileReader()
      rd.onload = () => resolve(String(rd.result).split(',')[1] || '')
      rd.onerror = () => reject(new Error(`تعذّرت قراءة «${f.name}».`))
      rd.readAsDataURL(f)
    })
  }

  function renderResults (results) {
    $('#add-results').replaceChildren(...results.map(r => {
      if (r.error) return el('li', { class: 'bad', text: `لم تُضف «${short(r.value || r.name || '', 60)}»: ${r.error}` })
      if (r.created) return el('li', { class: 'ok', text: `أُضيفت: ${short(r.title || r.id, 80)}` })
      return el('li', { class: 'dup', text: `${short(r.title || r.id, 80)}: ${r.message || 'موجودة من قبل'}` })
    }))
  }

  async function submitAdd (e) {
    e.preventDefault()
    const text = $('#add-text').value.trim()
    const note = $('#add-note').value.trim() || undefined
    const cat = $('#add-cat').value || undefined
    const to = $('#add-to').value ? [$('#add-to').value] : undefined
    const first = $('#add-first').checked
    if (!text && !S.files.length) { toast('الصق رابطًا أو اكتب نصًا، أو اختر ملفًا.', true); return }
    const btn = $('#add-submit')
    btn.disabled = true
    btn.textContent = 'يضيف…'
    const results = []
    try {
      if (text) {
        const lines = text.split(/\n/).map(s => s.trim()).filter(Boolean)
        const urls = lines.every(l => URLISH.test(l))
        const items = urls
          ? lines.map(v => ({ value: /^(https?:\/\/|www\.)/i.test(v) ? v : 'https://' + v }))
          : [{ value: text, as: 'text' }]
        for (const x of items) Object.assign(x, { note, cat, first, to })
        try {
          const r = await api('add', { items, fetch: true, via: 'hub' })
          results.push(...r.results)
        } catch (err) { results.push({ value: short(text, 40), error: err.message }) }
      }
      for (const f of S.files.slice()) {
        try {
          const b64 = await fileB64(f)
          const r = await api('add_file', { name: f.name, content_base64: b64, note, cat, first, to, via: 'hub' })
          results.push(...r.results)
        } catch (err) { results.push({ value: f.name, error: err.message }) }
      }
      renderResults(results)
      if (results.length && results.every(r => !r.error)) {
        $('#add-text').value = ''
        $('#add-note').value = ''
        $('#add-first').checked = false
        $('#add-cat').value = ''
        $('#add-to').value = ''
        S.files = []
        renderFiles()
      }
      loadOverview()
      refreshList()
    } finally {
      btn.disabled = false
      btn.textContent = 'أضف'
    }
  }

  // ---------------------------------------------------------------- الوارد: القائمة

  function renderChips () {
    const bs = S.overview?.stats?.by_status || {}
    const count = (t) => t.statuses
      ? t.statuses.reduce((a, s) => a + (bs[s] || 0), 0)
      : Object.entries(bs).reduce((a, [s, n]) => a + (s === 'candidate' && !S.reveal ? 0 : n), 0)
    $('#status-chips').replaceChildren(...STATUS_TABS.map(t => el('button', {
      type: 'button',
      class: 'chip' + (S.filter.st === t.id ? ' on' : ''),
      onclick: () => { S.filter.st = t.id; renderChips(); loadList() }
    }, t.label, el('span', { class: 'n', text: String(count(t)) }))))
  }

  function renderCandidatesNotice () {
    const n = S.overview?.stats?.by_status?.candidate || 0
    $('#list').replaceChildren(el('div', { class: 'notice' },
      el('div', null,
        el('b', { text: `${n} مرشّحة تنتظر الفرز` }),
        el('div', { class: 'small', text: 'تأتي من سجل التصفح وسجل يوتيوب، وتبقى عناوينها مخفية حتى تطلبها. يفرزها البيدر كل صباح، ولك أن تعتمد منها أو تترك.' })),
      el('button', { type: 'button', class: 'btn', text: 'أظهرها', onclick: () => { S.reveal = true; renderChips(); loadList() } })))
    $('#more').hidden = true
  }

  async function loadList (append = false, keep = false) {
    const tab = STATUS_TABS.find(t => t.id === S.filter.st) || STATUS_TABS[0]
    if (tab.private && !S.reveal) { renderCandidatesNotice(); return }
    let statuses = tab.statuses
    if (!statuses) statuses = (S.meta?.statuses || []).map(s => s.id).filter(s => S.reveal || s !== 'candidate')
    const offset = append ? S.offset : 0
    const limit = keep ? Math.max(PAGE, S.items.length) : PAGE
    const body = { status: statuses, limit, offset }
    if (S.filter.kind) body.kind = S.filter.kind
    if (S.filter.cat) body.cat = S.filter.cat
    if (S.filter.q) body.q = S.filter.q
    const seq = ++S.listSeq
    try {
      const r = await api('list', body)
      if (seq !== S.listSeq) return
      S.total = r.total
      S.items = append ? S.items.concat(r.items) : r.items
      S.offset = offset + r.items.length
      renderList()
    } catch (e) { fail(e) }
  }
  const refreshList = () => { if (S.tab === 'inbox') loadList(false, true) }

  function renderList () {
    const box = $('#list')
    if (!S.items.length) {
      box.replaceChildren(el('div', { class: 'empty', text: S.filter.q || S.filter.kind || S.filter.cat ? 'لا مواد تطابق البحث.' : 'لا مواد هنا.' }))
      $('#more').hidden = true
      return
    }
    box.replaceChildren(...S.items.map(rowFor))
    $('#more').hidden = S.items.length >= S.total
  }

  function actBtn (label, fn, cls = '') {
    return el('button', { type: 'button', class: 'btn sm ' + cls, text: label, onclick: (e) => { e.stopPropagation(); fn() } })
  }
  function quickActions (it) {
    const s = it.status
    if (s === 'candidate') return [actBtn('اعتمد', () => setStatus(it, 'pending')), actBtn('اترك', () => setStatus(it, 'skipped'), 'danger')]
    if (s === 'pending') {
      return [actBtn(it.priority ? 'ليس أولًا' : 'أولًا', () => setFirst(it, !it.priority)),
        actBtn('أجّل', () => setStatus(it, 'deferred')), actBtn('ألغِ', () => setStatus(it, 'cancelled'), 'danger')]
    }
    if (['deferred', 'skipped', 'cancelled', 'rejected'].includes(s)) return [actBtn('أعد', () => setStatus(it, 'pending'))]
    return []
  }

  function rowFor (it) {
    const placeholder = () => el('div', { class: 'thumb', text: it.kind_label || '' })
    let thumb = placeholder()
    if (it.video_id && /^[\w-]{6,20}$/.test(it.video_id)) {
      thumb = el('img', { class: 'thumb', src: `https://i.ytimg.com/vi/${it.video_id}/mqdefault.jpg`, alt: '', loading: 'lazy' })
      thumb.addEventListener('error', () => thumb.replaceWith(placeholder()), { once: true })
    }
    const sub = [it.kind_label, it.cat_label, it.channel || it.site, it.added, viaLabel(it.via)].filter(Boolean).join(' · ')
    return el('div', { class: 'row', onclick: () => openItem(it.id) },
      thumb,
      el('div', null,
        el('div', { class: 'title', text: titleOf(it) }),
        el('div', { class: 'sub', text: sub }),
        el('div', { class: 'badges' },
          el('span', { class: 'badge ' + it.status, text: it.status_label }),
          it.priority ? el('span', { class: 'badge first', text: 'أولًا' }) : null,
          it.pick_label ? el('span', { class: 'badge pick', text: it.pick_label + (it.pick_type_label ? ': ' + it.pick_type_label : '') }) : null,
          (it.hints || []).map(h => el('span', { class: 'badge', text: 'إلى ' + (S.branchNames[h] || h) })),
          it.report ? el('span', { class: 'badge report', text: 'له تقرير' }) : null,
          it.comments_count ? el('span', { class: 'badge', text: `تعليقات ${it.comments_count}` }) : null)),
      el('div', { class: 'acts' }, quickActions(it)))
  }

  async function afterChange (id) {
    loadOverview()
    refreshList()
    if (S.openId === id) openItem(id)
  }
  async function setStatus (it, status, note) {
    try {
      await api('set', { ids: [it.id], status, note: note || undefined })
      toast(`«${short(titleOf(it), 40)}»: ${statusLabel(status)}`)
      afterChange(it.id)
    } catch (e) { fail(e) }
  }
  async function setFirst (it, value) {
    try {
      await api('set', { ids: [it.id], first: !!value })
      toast(value ? 'ستُقرأ وتُحصد قبل غيرها.' : 'أُزيلت الأولوية.')
      afterChange(it.id)
    } catch (e) { fail(e) }
  }
  async function setField (it, changes, msg = 'حُفظ.') {
    try {
      await api('set', { ids: [it.id], ...changes })
      toast(msg)
      afterChange(it.id)
    } catch (e) { fail(e) }
  }

  // ---------------------------------------------------------------- الدرج: تفاصيل المادة

  function openDrawer (...nodes) {
    $('#drawer-body').replaceChildren(...nodes)
    $('#drawer').hidden = false
    $('#shade').hidden = false
  }
  function closeDrawer () {
    S.openId = null
    $('#drawer').hidden = true
    $('#shade').hidden = true
  }

  async function openItem (id) {
    S.openId = id
    try {
      const r = await api('show', { id })
      if (S.openId !== id) return
      openDrawer(...itemView(r.item, r.comments || []))
    } catch (e) { fail(e) }
  }

  function statusButtons (it, reason) {
    const b = (label, status, cls = '') => el('button', { type: 'button', class: 'btn sm ' + cls, text: label, onclick: () => setStatus(it, status, reason()) })
    switch (it.status) {
      case 'candidate': return [b('اعتمد', 'pending'), b('أجّل', 'deferred'), b('اترك', 'skipped', 'danger')]
      case 'pending': return [b('أجّل', 'deferred'), b('ألغِ', 'cancelled', 'danger')]
      case 'deferred': case 'skipped': case 'cancelled': case 'rejected': return [b('أعد إلى المعتمدة', 'pending')]
      default: return []
    }
  }

  function itemView (it, comments) {
    const out = [el('h2', { text: titleOf(it) })]
    const url = safeUrl(it.ref)
    if (url) out.push(link(url, 'افتح المصدر'))
    const kv = el('dl', { class: 'kv' })
    const add = (k, v) => { if (v != null && v !== '') kv.append(el('dt', { text: k }), el('dd', { text: String(v) })) }
    add('الحالة', `${it.status_label}${it.status_by ? '، قرّرها ' + (BY[it.status_by] || it.status_by) : ''}${it.status_at ? '، ' + fmtTime(it.status_at) : ''}`)
    add('السبب', it.note)
    add('النوع', it.kind_label)
    add('الفئة', it.cat_label)
    add('أُضيفت', [it.added, viaLabel(it.via)].filter(Boolean).join(' · '))
    add('القناة', it.channel)
    add('الموقع', it.site)
    add('المدة', it.duration)
    add('شوهدت', it.watched)
    add('الزيارات', it.visits)
    add('موجّهة إلى', (it.hints || []).map(h => S.branchNames[h] || h).join('، '))
    add('حُصدت', it.harvested_at)
    if (!url && it.ref) add('المرجع', it.ref)
    add('المعرّف', it.id)
    out.push(kv)

    // التحكم
    const reasonInput = el('input', { type: 'text', placeholder: 'السبب (اختياري)' })
    const reason = () => reasonInput.value.trim()
    const ctl = el('div', { class: 'block' }, el('h3', { text: 'التحكم' }))
    const sb = statusButtons(it, reason)
    if (sb.length) ctl.append(el('div', { class: 'btnrow' }, sb, reasonInput))
    const first = el('input', { type: 'checkbox', checked: !!it.priority })
    first.addEventListener('change', () => setFirst(it, first.checked))
    const cat = el('select', null, el('option', { value: 'none', text: 'بلا فئة' }),
      (S.meta?.cats || []).map(c => el('option', { value: c.id, text: c.label, selected: c.id === it.cat })))
    cat.addEventListener('change', () => setField(it, { cat: cat.value }))
    ctl.append(el('div', { class: 'btnrow' }, el('label', { class: 'check' }, first, 'أولًا'), el('label', { class: 'check' }, 'الفئة: ', cat)))
    const picks = (S.meta?.branches || []).map(b => {
      const cb = el('input', { type: 'checkbox', value: b.id, checked: (it.hints || []).includes(b.id) })
      return { cb, label: el('label', { class: 'check' }, cb, b.name) }
    })
    if (picks.length) {
      ctl.append(el('div', { class: 'muted small', text: 'وجّهها إلى فروع بعينها (يُقدَّم الفرع في الحصاد ولا تُتجاوز بواباته):' }),
        el('div', { class: 'branches-pick' }, picks.map(p => p.label)),
        el('button', { type: 'button', class: 'btn sm', text: 'احفظ التوجيه', onclick: () => setField(it, { to: picks.filter(p => p.cb.checked).map(p => p.cb.value) }, 'حُفظ التوجيه.') }))
    }
    out.push(ctl)

    // التقرير أو النص
    if (it.report || it.kind === 'text') {
      const box = el('div')
      const btn = el('button', { type: 'button', class: 'btn sm', text: it.report ? 'اعرض التقرير' : 'اعرض النص' })
      btn.addEventListener('click', async () => {
        btn.disabled = true
        try {
          const r = await api('report', { id: it.id })
          box.replaceChildren(el('div', { class: 'report md' }, md(r.text || 'لا نص.')))
        } catch (e) { fail(e) } finally { btn.disabled = false }
      })
      out.push(el('div', { class: 'block' }, el('h3', { text: it.report ? 'تقرير القراءة' : 'النص' }), btn, box))
    }

    // التعليقات
    const list = el('ul', { class: 'comments' },
      comments.length
        ? comments.map(c => el('li', { class: c.by === 'baidar' ? 'baidar' : '' },
          el('div', { class: 'meta', text: `${BY[c.by] || c.by || ''} · ${fmtTime(c.at)}` }), el('div', { text: c.text })))
        : el('li', { class: 'muted', text: 'لا تعليقات بعد.' }))
    const ta = el('textarea', { rows: 2, placeholder: 'اكتب تعليقك: ما الذي تريده من هذه المادة؟ يقرؤه البيدر قبل حصادها.' })
    const send = el('button', { type: 'button', class: 'btn primary sm', text: 'أضف تعليقًا' })
    send.addEventListener('click', async () => {
      const t = ta.value.trim()
      if (!t) return
      send.disabled = true
      try {
        await api('comment', { id: it.id, text: t })
        toast('سُجّل تعليقك.')
        afterChange(it.id)
      } catch (e) { fail(e) } finally { send.disabled = false }
    })
    out.push(el('div', { class: 'block' }, el('h3', { text: 'التعليقات' }), list, ta, el('div', { class: 'btnrow' }, send)))
    return out
  }

  // ---------------------------------------------------------------- مدير البيدر

  let jobTimer = null
  function setMgrStatus (m) {
    if (!m) return
    const line = $('#mgr-status')
    line.textContent = !m.enabled ? (m.reason || 'المدير غير متاح.') : m.busy ? 'يعمل على رسالة…' : `جاهز، بنموذج ${modelName(m.model)}.`
    $('#mgr-send').disabled = !m.enabled || !!m.busy
  }
  const scrollChat = () => { const c = $('#chat'); c.scrollTop = c.scrollHeight }

  function bubble (h) {
    const meta = (extra = '') => el('span', { class: 'meta', text: fmtTime(h.at) + extra })
    if (h.role === 'user') return el('div', { class: 'bubble user' }, h.text, meta())
    if (h.role === 'manager') {
      return el('div', { class: 'bubble manager' }, el('div', { class: 'md' }, md(h.text)),
        (h.denied || []).length ? el('div', { class: 'meta denied', text: 'لم يُسمح للمدير بـ: ' + h.denied.join('، ') }) : null,
        meta(h.ms ? ` · ${fmtDur(h.ms)}` : ''))
    }
    if (h.role === 'error') return el('div', { class: 'bubble error' }, h.text, meta())
    return el('div', { class: 'bubble system', text: h.text })
  }

  async function loadManager () {
    try {
      const r = await api('manager_history')
      const box = $('#chat')
      box.replaceChildren(...(r.history.length ? r.history.map(bubble) : [el('div', { class: 'bubble system', text: 'ابدأ بسؤال مثل: «ما حال البيدر؟» أو اكتب أمرًا: «احصد».' })]))
      setMgrStatus(r.manager)
      scrollChat()
      if (r.manager.busy && r.manager.job) watchJob(r.manager.job)
    } catch (e) { fail(e) }
  }

  async function sendMgr (text) {
    text = (text || '').trim()
    if (!text) return
    try {
      const r = await api('manager_send', { text })
      $('#mgr-input').value = ''
      const box = $('#chat')
      if (box.querySelector('.bubble.system:only-child')) box.replaceChildren()
      box.append(bubble({ role: 'user', text, at: new Date().toISOString() }))
      watchJob(r.job.id)
    } catch (e) { fail(e) }
  }

  function watchJob (jid) {
    clearInterval(jobTimer)
    const waiting = el('div', { class: 'bubble waiting', text: 'المدير يعمل…' })
    $('#chat').append(waiting)
    scrollChat()
    $('#mgr-send').disabled = true
    $('#mgr-status').textContent = 'يعمل على رسالة…'
    const t0 = Date.now()
    let busy = false
    jobTimer = setInterval(async () => {
      waiting.textContent = 'المدير يعمل… ' + fmtDur(Date.now() - t0)
      if (busy) return
      busy = true
      try {
        const r = await api('manager_job', { job: jid })
        const j = r.job
        if (j.status !== 'running') {
          clearInterval(jobTimer)
          waiting.remove()
          $('#chat').append(bubble(j.status === 'done'
            ? { role: 'manager', text: j.reply, at: j.finished, ms: j.ms, denied: j.denied }
            : { role: 'error', text: j.error, at: j.finished }))
          scrollChat()
          setMgrStatus(r.manager)
          loadOverview()
        }
      } catch (e) {
        if (e.code === 'not_found') { clearInterval(jobTimer); waiting.remove(); loadManager() }
      } finally { busy = false }
    }, 2000)
  }

  // ---------------------------------------------------------------- الفروع والمكتبة والسجل

  async function loadBranches () {
    try {
      const [idx, pr] = await Promise.all([api('sheet', { id: 'index' }), api('programs')])
      $('#branches-index').replaceChildren(md(idx.text || 'لا فهرس بعد. يبنيه الأمر «دفاتر».'))
      $('#programs').replaceChildren(...pr.programs.map(p => {
        const c = p.accepts?.crafts
        const crafts = Array.isArray(c) ? c : c && typeof c === 'object' ? Object.keys(c) : []
        return el('div', { class: 'card prog', onclick: () => openSheet(p) },
          el('h3', null, el('span', { text: p.name || p.id }), el('span', { class: 'badge ' + (p.status || ''), text: PROG_ST[p.status] || p.status || '' })),
          p.produces ? el('p', { text: p.produces }) : null,
          crafts.length ? el('p', { class: 'muted small', text: 'يقبل: ' + crafts.map(x => CRAFT[x] || x).join('، ') }) : null,
          (p.gates || []).length ? el('ul', null, p.gates.slice(0, 4).map(g => el('li', { text: g }))) : null)
      }))
    } catch (e) { fail(e) }
  }

  async function openSheet (p) {
    try {
      const r = await api('sheet', { id: p.id })
      $('#sheet-title').textContent = 'دفتر مهارات: ' + (p.name || p.id)
      $('#sheet').replaceChildren(md(r.text || 'لا دفتر لهذا الفرع بعد.'))
      $('#sheet-card').hidden = false
      $('#sheet-card').scrollIntoView({ behavior: 'smooth', block: 'start' })
    } catch (e) { fail(e) }
  }

  async function loadUnits () {
    try {
      const r = await api('units')
      S.units = r.units || []
      const fill = (sel, values, labels, first) => {
        const cur = sel.value
        sel.replaceChildren(el('option', { value: '', text: first }), ...values.map(v => el('option', { value: v, text: labels[v] || v, selected: v === cur })))
      }
      const uniq = (k) => Array.from(new Set(S.units.map(u => u[k]).filter(Boolean)))
      fill($('#u-craft'), uniq('craft'), CRAFT, 'كل الحِرف')
      fill($('#u-maturity'), uniq('maturity'), MATURITY, 'كل درجات النضج')
      renderUnits()
    } catch (e) { fail(e) }
  }

  function renderUnits () {
    const q = $('#u-q').value.trim().toLowerCase()
    const craft = $('#u-craft').value
    const mat = $('#u-maturity').value
    const list = S.units.filter(u => (!craft || u.craft === craft) && (!mat || u.maturity === mat) &&
      (!q || `${u.rule} ${u.evidence}`.toLowerCase().includes(q)))
    $('#u-count').textContent = `${list.length} وحدة من ${S.units.length}`
    $('#units').replaceChildren(...(list.length ? list.map(u => el('div', { class: 'unit' },
      el('div', { class: 'rule', text: u.rule }),
      el('div', { class: 'meta' },
        [CRAFT[u.craft] || u.craft, AXIS[u.axis] || u.axis, FORM[u.form] || u.form, GEN(u.generality),
          u.strength ? `قوة ${u.strength}` : '', MATURITY[u.maturity] || u.maturity, `مصادر ${u.sources || 0}`]
          .filter(Boolean).map(t => el('span', { class: 'badge', text: t }))),
      el('details', null, el('summary', { text: 'الدليل والوجهات' }),
        el('div', { text: u.evidence || '' }),
        (u.destinations || []).length
          ? el('div', { text: 'الوجهات: ' + u.destinations.map(d => `${S.branchNames[d.program] || d.program}: ${DEST[d.status] || d.status}`).join('، ') })
          : null))) : [el('div', { class: 'empty', text: 'لا وحدات تطابق.' })]))
  }

  async function loadLog () {
    try {
      const [lg, mf] = await Promise.all([api('ledger'), api('mustafad')])
      $('#ledger').replaceChildren(...(lg.ledger.length ? lg.ledger.map(r => {
        const src = safeUrl(r.source)
        return el('div', { class: 'lrow' },
          el('div', { class: 'head' },
            el('b', { text: r.date || '' }),
            el('span', { text: S.branchNames[r.program] || (r.program === 'claude-project' ? 'مشروع كلود' : r.program) || '' }),
            el('span', { class: 'badge ' + (r.status === 'delivered' ? 'harvested' : r.status === 'rejected' ? 'rejected' : 'pending'), text: LEDGER_ST[r.status] || r.status || '' }),
            (r.units || []).length ? el('span', { class: 'muted small', text: `${r.units.length} وحدة` }) : null),
          src ? link(src, short(src, 70)) : r.source ? el('div', { class: 'muted small', text: r.source }) : null,
          r.reason ? el('div', { class: 'reason', text: r.reason }) : null)
      }) : [el('div', { class: 'empty', text: 'لا تسليم بعد.' })]))
      $('#mustafad').replaceChildren(...(mf.files.length ? mf.files.map(f =>
        el('button', { type: 'button', class: 'btn ghost', text: f.name.replace(/\.md$/, ''), onclick: () => openMustafad(f.name) })
      ) : [el('div', { class: 'empty', text: 'لا ملفات بعد.' })]))
    } catch (e) { fail(e) }
  }

  async function openMustafad (name) {
    try {
      const r = await api('mustafad_read', { name })
      $('#viewer-title').textContent = name.replace(/\.md$/, '')
      $('#viewer').replaceChildren(md(r.text))
      $('#viewer-card').hidden = false
      $('#viewer-card').scrollIntoView({ behavior: 'smooth', block: 'start' })
    } catch (e) { fail(e) }
  }

  // ---------------------------------------------------------------- التبويبات والبدء

  const LOADERS = {
    inbox: () => { loadOverview(); loadList() },
    manager: () => { if (!S.managerLoaded) { S.managerLoaded = true; loadManager() } else scrollChat() },
    branches: loadBranches,
    library: loadUnits,
    log: loadLog,
    picks: loadPicks
  }

  // ---------------------------------------------------------------- مختارات تويتر

  function renderPickFiles () {
    $('#pick-filelist').replaceChildren(...S.pickFiles.map((f, i) => el('li', null,
      `${f.name} (${Math.max(1, Math.round(f.size / 1024))} ك.ب)`,
      el('button', { type: 'button', class: 'btn sm ghost', text: 'إزالة', onclick: () => { S.pickFiles.splice(i, 1); renderPickFiles() } }))))
  }
  function addPickFiles (list) {
    for (const f of Array.from(list || [])) {
      if (f.size > MAX_FILE) { toast(`«${f.name}» أكبر من خمسة عشر ميغابايت.`, true); continue }
      S.pickFiles.push(f)
    }
    renderPickFiles()
  }

  async function submitPick (e) {
    e.preventDefault()
    const text = $('#pick-text').value.trim()
    const note = $('#pick-note').value.trim() || undefined
    if (!text && !S.pickFiles.length) { toast('الصق رابط التغريدة أو نصها، أو أضف لقطة شاشة.', true); return }
    const btn = $('#pick-submit')
    btn.disabled = true
    btn.textContent = 'يضيف…'
    const results = []
    try {
      if (text) {
        const lines = text.split(/\n/).map(s => s.trim()).filter(Boolean)
        const urls = lines.every(l => URLISH.test(l))
        const items = urls
          ? lines.map(v => ({ value: /^(https?:\/\/|www\.)/i.test(v) ? v : 'https://' + v }))
          : [{ value: text, as: 'text' }]
        for (const x of items) Object.assign(x, { note, pick: 'x' })
        try {
          const r = await api('add', { items, via: 'hub' })
          results.push(...r.results)
        } catch (err) { results.push({ value: short(text, 40), error: err.message }) }
      }
      for (const f of S.pickFiles.slice()) {
        try {
          const b64 = await fileB64(f)
          const r = await api('add_file', { name: f.name, content_base64: b64, note, pick: 'x', via: 'hub' })
          results.push(...r.results)
        } catch (err) { results.push({ value: f.name, error: err.message }) }
      }
      $('#pick-results').replaceChildren(...results.map(r => {
        if (r.error) return el('li', { class: 'bad', text: `لم تُضف «${short(r.value || r.name || '', 60)}»: ${r.error}` })
        if (r.created) return el('li', { class: 'ok', text: `في الصندوق: ${short(r.title || r.id, 80)}` })
        return el('li', { class: 'dup', text: `${short(r.title || r.id, 80)}: ${r.message || 'موجودة من قبل'}، وصارت في الصندوق` })
      }))
      if (results.length && results.every(r => !r.error)) {
        $('#pick-text').value = ''
        $('#pick-note').value = ''
        S.pickFiles = []
        renderPickFiles()
      }
      loadPicks()
      loadOverview()
    } finally {
      btn.disabled = false
      btn.textContent = 'ألقِ في الصندوق'
    }
  }

  async function setPickType (it, type) {
    try {
      await api('set', { ids: [it.id], pick_type: type })
      toast(type === 'none' ? 'أُعيدت إلى غير المصنّفة.' : `صُنّفت: ${type === 'reply' ? 'رد' : 'تغريدة'}`)
      loadPicks()
    } catch (e) { fail(e) }
  }

  function pickCard (it) {
    const url = safeUrl(it.ref)
    let body
    if (it.kind === 'image') {
      body = el('img', { class: 'pick-img', src: '/pick-image?id=' + encodeURIComponent(it.id), alt: 'لقطة التغريدة', loading: 'lazy' })
      body.addEventListener('error', () => body.replaceWith(el('div', { class: 'pick-text muted', text: titleOf(it) })), { once: true })
    } else if (it.kind === 'text') {
      body = el('div', { class: 'pick-text', text: it.text || titleOf(it) })
    } else {
      body = el('div', { class: 'pick-text' }, it.title ? el('div', { text: it.title }) : null,
        url ? link(url, short(url, 60)) : null)
    }
    const t = it.pick_type || 'none'
    const tbtn = (label, type) => el('button', {
      type: 'button',
      class: 'btn sm' + (t === type ? ' primary' : ' ghost'),
      text: label,
      onclick: (e) => { e.stopPropagation(); setPickType(it, t === type ? 'none' : type) }
    })
    const lc = it.last_comment
    return el('div', { class: 'pick-card', onclick: () => openItem(it.id) },
      body,
      lc ? el('div', { class: 'small muted', text: `${BY[lc.by] || lc.by}: ${short(lc.text, 120)}` }) : null,
      el('div', { class: 'pick-foot' },
        el('span', { class: 'badge ' + it.status, text: it.status_label }),
        it.report ? el('span', { class: 'badge report', text: 'قُرئت' }) : null,
        el('span', { class: 'pick-acts' }, tbtn('تغريدة', 'tweet'), tbtn('رد', 'reply'))))
  }

  async function loadPicks () {
    try {
      const statuses = (S.meta?.statuses || []).map(s => s.id).filter(s => s !== 'cancelled')
      const r = await api('list', { pick: 'x', status: statuses, limit: 500 })
      S.picks = r.items
      for (const type of ['tweet', 'reply', 'none']) {
        const list = S.picks.filter(it => (it.pick_type || 'none') === type)
        $('#pick-n-' + type).textContent = String(list.length)
        $('#picks-' + type).replaceChildren(...(list.length
          ? list.map(pickCard)
          : [el('div', { class: 'empty', text: type === 'none' ? 'لا شيء ينتظر التصنيف.' : 'فارغ حتى الآن.' })]))
      }
    } catch (e) { fail(e) }
  }

  function showTab (name) {
    if (!TABS.includes(name)) name = 'inbox'
    S.tab = name
    $$('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === name))
    $$('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + name))
    LOADERS[name]()
    try { history.replaceState(null, '', '#' + name) } catch { /* لا بأس */ }
  }

  function wire () {
    $$('#tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)))
    $('#addbox').addEventListener('submit', submitAdd)
    $('#add-text').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submitAdd(e) })
    $('#add-files').addEventListener('change', (e) => { addFiles(e.target.files); e.target.value = '' })
    const box = $('#addbox')
    box.addEventListener('dragover', (e) => { e.preventDefault(); box.classList.add('drag') })
    box.addEventListener('dragleave', () => box.classList.remove('drag'))
    box.addEventListener('drop', (e) => { e.preventDefault(); box.classList.remove('drag'); addFiles(e.dataTransfer?.files) })
    $('#add-text').addEventListener('paste', (e) => {
      const files = Array.from(e.clipboardData?.files || [])
      if (files.length) { e.preventDefault(); addFiles(files) }
    })
    $('#pickbox').addEventListener('submit', submitPick)
    $('#pick-text').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submitPick(e) })
    $('#pick-files').addEventListener('change', (e) => { addPickFiles(e.target.files); e.target.value = '' })
    const pbox = $('#pickbox')
    pbox.addEventListener('dragover', (e) => { e.preventDefault(); pbox.classList.add('drag') })
    pbox.addEventListener('dragleave', () => pbox.classList.remove('drag'))
    pbox.addEventListener('drop', (e) => { e.preventDefault(); pbox.classList.remove('drag'); addPickFiles(e.dataTransfer?.files) })
    $('#pick-text').addEventListener('paste', (e) => {
      const files = Array.from(e.clipboardData?.files || [])
      if (files.length) { e.preventDefault(); addPickFiles(files) }
    })
    let qTimer = null
    $('#f-q').addEventListener('input', (e) => { clearTimeout(qTimer); qTimer = setTimeout(() => { S.filter.q = e.target.value.trim(); loadList() }, 300) })
    $('#f-kind').addEventListener('change', (e) => { S.filter.kind = e.target.value; loadList() })
    $('#f-cat').addEventListener('change', (e) => { S.filter.cat = e.target.value; loadList() })
    $('#more').addEventListener('click', () => loadList(true))
    $('#drawer-close').addEventListener('click', closeDrawer)
    $('#shade').addEventListener('click', closeDrawer)
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#drawer').hidden) closeDrawer() })
    $('#mgr-form').addEventListener('submit', (e) => { e.preventDefault(); sendMgr($('#mgr-input').value) })
    $('#mgr-input').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendMgr($('#mgr-input').value) } })
    $('#mgr-quick').replaceChildren(...QUICK.map(q => el('button', { type: 'button', class: 'chip', text: q, onclick: () => { if (!$('#mgr-send').disabled) sendMgr(q) } })))
    $('#mgr-new').addEventListener('click', async () => {
      try { await api('manager_reset'); loadManager() } catch (e) { fail(e) }
    })
    $('#u-q').addEventListener('input', renderUnits)
    $('#u-craft').addEventListener('change', renderUnits)
    $('#u-maturity').addEventListener('change', renderUnits)
  }

  async function init () {
    wire()
    try {
      const m = await api('meta')
      S.meta = m
      for (const b of m.branches || []) S.branchNames[b.id] = b.name
      const opts = (sel, list) => sel.append(...list.map(x => el('option', { value: x.id, text: x.label || x.name })))
      opts($('#add-cat'), m.cats || [])
      opts($('#add-to'), m.branches || [])
      opts($('#f-kind'), m.kinds || [])
      opts($('#f-cat'), m.cats || [])
    } catch (e) { fail(e) }
    showTab((location.hash || '').slice(1))
    setInterval(() => { if (S.tab === 'inbox' && !document.hidden && !S.roundPoll) loadOverview() }, 30000)
  }

  init()
})()
