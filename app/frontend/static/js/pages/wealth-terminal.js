// נטו — the wealth page: truth strip, chart, risk table, inside-a-portfolio, what-if and adding data.
// Everything comes from /api/wealth; the boot block only says whether there is anything yet.
(function () {
    'use strict';

    var root = document.getElementById('wealth-root');
    var bootEl = document.getElementById('wealth-data');
    if (!root || !bootEl) return;
    var BOOT = JSON.parse(bootEl.textContent || '{}');

    var VIEW_KEY = 'wealth_view_v1';
    var MODES = ['GROSS', 'NET_FEES', 'NET_TAX'];
    var RANGE_DAYS = { M1: 30, M3: 91, Y1: 365, Y3: 1096 };
    var OPENABLE = { REAL: 1, PROVIDENT: 1, SHADOW: 1 };
    var NO_FX_TITLE = 'אין עדיין שער דולר — רענון שערים';
    var REDUCED = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    var KIND_LABEL = {
        TOTAL: 'הכול יחד', REAL: 'מסחר עצמאי', PROVIDENT: 'קופת גמל', SHADOW: 'תיק נייר', BENCHMARK: 'מדד',
    };
    var WORTH_NOTE = {
        GROSS: 'כאילו לא שולמו עמלות ומס',
        NET_FEES: 'אחרי כל העמלות',
        NET_TAX: 'אחרי עמלות והמס שהיה משולם במכירה היום',
    };
    var FEE_LABEL = {
        COMMISSION: 'עמלות ברוקר', FX_SPREAD: 'המרת מטבע', SLIPPAGE: 'החלקה',
        MGMT_FEE: 'דמי ניהול', DEPOSIT_FEE: 'דמי הפקדה', TAX_WITHHELD: 'מס שנוכה',
    };
    var COLUMNS = [
        { key: 'net_return', label: 'תשואה', title: 'תשואה משוקללת זמן בטווח, במצב האמת שנבחר' },
        { key: 'cagr', label: 'שנתי', title: 'התשואה בחישוב שנתי' },
        { key: 'alpha_vs_benchmark', label: 'אלפא מול S&P', title: 'התשואה השנתית פחות זו של S&P 500 באותם ימים' },
        { key: 'sharpe', label: 'שארפ', title: 'תשואה ממוצעת חלקי תנודתיות, בחישוב שנתי' },
        { key: 'max_drawdown', label: 'ירידה מרבית', title: 'הירידה הגדולה ביותר משיא לשפל' },
        { key: 'total_fees_ils', label: 'עמלות ששולמו', title: 'עמלות, המרת מטבע, החלקה ודמי ניהול, בשקלים' },
        { key: 'tax_drag_ils', label: 'נטל מס', title: 'מס ששולם ועוד השינוי במס שהיה משולם במכירה, בשקלים' },
    ];

    // One fixed colour per line; net worth is the only warm one.
    var FIXED_COLOR = { 'net-worth': '#e8b04b', benchmark: '#aeb8c6' };
    var KIND_COLORS = {
        REAL: ['#5b9df5', '#7fd0ff'],
        PROVIDENT: ['#45c4a0', '#9bd66a'],
        SHADOW: ['#b58cf2', '#f0768b', '#f29a5b', '#6fd3d8', '#d6a0e8'],
    };
    var SHADES = ['#5b9df5', '#45c4a0', '#b58cf2', '#f29a5b', '#f0768b', '#6fd3d8', '#9bd66a', '#d6a0e8'];

    var $ = function (sel, el) { return (el || root).querySelector(sel); };
    var $$ = function (sel, el) { return Array.prototype.slice.call((el || root).querySelectorAll(sel)); };

    // ------------------------------------------------------------------ formatting

    function esc(text) {
        return String(text == null ? '' : text).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function finite(x) { return typeof x === 'number' && isFinite(x); }
    function pct(x, digits, signed) {
        if (!finite(x)) return '–';
        digits = digits == null ? 1 : digits;
        var body = Math.abs(x * 100).toFixed(digits) + '%';
        if (signed === false) return x < 0 ? '−' + body : body;
        return x > 0 ? '+' + body : x < 0 ? '−' + body : body;
    }
    function money(x, currency, digits) {
        if (!finite(x)) return '–';
        digits = digits || 0;
        var body = Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
        return (x < 0 ? '−' : '') + (currency === 'USD' ? '$' : '₪') + body;
    }
    function fixed(x, digits) { return finite(x) ? x.toFixed(digits == null ? 2 : digits).replace('-', '−') : '–'; }
    // Axis money: ₪1.25M / ₪464k, with as many decimals as the tick step needs to keep labels apart.
    function compact(v, currency, step) {
        var sign = currency === 'USD' ? '$' : '₪';
        var abs = Math.abs(v);
        var minus = v < 0 ? '−' : '';
        if (abs >= 1e6) return minus + sign + (abs / 1e6).toFixed(digitsFor(step / 1e6, 2)) + 'M';
        if (abs >= 1e3) return minus + sign + (abs / 1e3).toFixed(digitsFor(step / 1e3, 0)) + 'k';
        return minus + sign + abs.toFixed(digitsFor(step, 0));
    }
    function digitsFor(step, least) {
        if (!(step > 0)) return least;
        return Math.min(3, Math.max(least, Math.ceil(-Math.log10(step) - 1e-9)));
    }
    function tickStep(ticks) {
        return ticks && ticks.length > 1 ? Math.abs(ticks[1].value - ticks[0].value) : 0;
    }
    function tone(x) { return !finite(x) || x === 0 ? 'wl-muted' : x > 0 ? 'wl-up' : 'wl-down'; }
    function num(text, cls) { return '<span class="wl-num ' + (cls || '') + '" dir="ltr">' + esc(text) + '</span>'; }
    function dot(color) { return '<i class="wl-dot" style="background:' + esc(color) + '" aria-hidden="true"></i>'; }
    function isoDaysAgo(days) {
        var d = new Date();
        d.setDate(d.getDate() - days);
        return localIso(d);
    }
    function localIso(d) {
        var m = d.getMonth() + 1;
        var day = d.getDate();
        return d.getFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (day < 10 ? '0' : '') + day;
    }

    // ------------------------------------------------------------------ state

    var state = loadView();
    state.metric = 'pct';
    state.hidden = {};
    state.sort = { key: 'net_return', desc: true };
    state.selected = null;
    state.data = null;
    state.weights = null;
    state.weightIds = '';
    state.hasFx = BOOT.has_fx !== false;
    var chart = null;
    var lastLoad = 0;

    function loadView() {
        var saved = {};
        try { saved = JSON.parse(localStorage.getItem(VIEW_KEY)) || {}; } catch (e) { saved = {}; }
        return {
            currency: saved.currency === 'USD' ? 'USD' : 'ILS',
            mode: MODES.indexOf(saved.mode) >= 0 ? saved.mode : 'NET_FEES',
            range: ['M1', 'M3', 'YTD', 'Y1', 'Y3', 'ALL', 'CUSTOM'].indexOf(saved.range) >= 0 ? saved.range : 'ALL',
            from: saved.from || isoDaysAgo(182),
            to: saved.to || '',
        };
    }
    function saveView() {
        try {
            localStorage.setItem(VIEW_KEY, JSON.stringify({
                currency: state.currency, mode: state.mode, range: state.range, from: state.from, to: state.to,
            }));
        } catch (e) { /* storage unavailable */ }
    }
    function window_() {
        var start = null;
        var end = null;
        if (state.range === 'YTD') start = new Date().getFullYear() + '-01-01';
        else if (state.range === 'CUSTOM') { start = state.from || null; end = state.to || null; }
        else if (state.range !== 'ALL') start = isoDaysAgo(RANGE_DAYS[state.range]);
        return { start: start, end: end };
    }
    function query(mode) {
        var w = window_();
        var q = new URLSearchParams({ mode: mode || state.mode, currency: state.currency });
        if (w.start) q.set('start', w.start);
        if (w.end) q.set('end', w.end);
        return q.toString();
    }

    // ------------------------------------------------------------------ network

    function errorText(body, status) {
        if (body && typeof body.detail === 'string') return body.detail;
        if (body && body.detail && body.detail.message) return body.detail.message;
        return 'השרת ענה ' + status;
    }
    function request(method, url, body, isForm) {
        var opts = { method: method, credentials: 'same-origin', headers: {} };
        if (body !== undefined) {
            if (isForm) opts.body = body;
            else { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
        }
        return fetch(url, opts).then(function (r) {
            return r.json().catch(function () { return null; }).then(function (data) {
                if (!r.ok) {
                    var err = new Error(errorText(data, r.status));
                    err.status = r.status;
                    err.body = data;
                    throw err;
                }
                return data;
            });
        }, function () {
            throw new Error('אין חיבור לשרת. נסו שוב.');
        });
    }
    var getJSON = function (url) { return request('GET', url); };

    function toast(msg, actionLabel, onAction, duration) {
        if (typeof window.AppToast === 'function') window.AppToast(msg, actionLabel, onAction, duration);
    }

    // ------------------------------------------------------------------ segmented controls

    function syncControls() {
        setSeg('currency', state.currency);
        setSeg('mode', state.mode);
        setSeg('range', state.range);
        setSeg('metric', state.metric);
        var usd = $('[data-control="currency"] [data-value="USD"]');
        usd.disabled = !state.hasFx;
        if (state.hasFx) usd.removeAttribute('title'); else usd.title = NO_FX_TITLE;
        $('[data-custom-dates]').hidden = state.range !== 'CUSTOM';
        $('[data-date="from"]').value = state.from || '';
        $('[data-date="to"]').value = state.to || '';
    }
    function setSeg(name, value) {
        $$('[data-control="' + name + '"] [role="radio"]').forEach(function (btn) {
            var on = btn.getAttribute('data-value') === value;
            btn.setAttribute('aria-checked', on ? 'true' : 'false');
            btn.tabIndex = on ? 0 : -1;
        });
    }
    function onChoose(name, value) {
        if (name === 'metric') {
            state.metric = value;
            setSeg('metric', value);
            renderChart();
            return;
        }
        state[name] = value;
        saveView();
        syncControls();
        load();
    }
    $$('[role="radiogroup"][data-control]').forEach(function (group) {
        var name = group.getAttribute('data-control');
        group.addEventListener('click', function (e) {
            var btn = e.target.closest('[role="radio"]');
            if (!btn || btn.disabled || btn.getAttribute('aria-checked') === 'true') return;
            onChoose(name, btn.getAttribute('data-value'));
        });
        group.addEventListener('keydown', function (e) {
            var keys = { ArrowLeft: 1, ArrowRight: -1, ArrowDown: 1, ArrowUp: -1 }; // RTL: left = next
            if (!(e.key in keys)) return;
            var radios = $$('[role="radio"]:not(:disabled)', group);
            var at = radios.indexOf(document.activeElement);
            if (at < 0) return;
            e.preventDefault();
            var next = radios[(at + keys[e.key] + radios.length) % radios.length];
            next.focus();
            onChoose(name, next.getAttribute('data-value'));
        });
    });
    $$('[data-date]').forEach(function (input) {
        input.addEventListener('change', function () {
            state[input.getAttribute('data-date')] = input.value;
            saveView();
            load();
        });
    });

    // ------------------------------------------------------------------ loading

    function setEmpty(empty) { root.setAttribute('data-empty', empty ? 'true' : 'false'); }
    function showError(msg) {
        var box = $('[data-error]');
        box.textContent = msg || '';
        box.hidden = !msg;
    }

    function load() {
        if (root.getAttribute('data-empty') === 'true') return Promise.resolve();
        var ticket = ++lastLoad;
        $('[data-loading]').hidden = !!state.data;
        var calls = [getJSON('/api/wealth/timeseries?' + query())].concat(MODES.map(function (m) {
            return getJSON('/api/wealth/leaderboard?' + query(m));
        }));
        return Promise.all(calls).then(function (res) {
            if (ticket !== lastLoad) return;
            $('[data-loading]').hidden = true;
            showError('');
            var boards = {};
            MODES.forEach(function (m, i) { boards[m] = res[i + 1].rows || []; });
            state.data = { lines: res[0].series || [], warnings: res[0].warnings || [], boards: boards };
            if (res[0].has_fx === false && state.hasFx) { state.hasFx = false; syncControls(); }
            if (res[0].has_fx === true && !state.hasFx) { state.hasFx = true; syncControls(); }
            render();
        }).catch(function (err) {
            if (ticket !== lastLoad) return;
            $('[data-loading]').hidden = true;
            if (err.status === 400 && state.currency === 'USD' && !state.hasFx) return; // handled by boot
            showError(err.message);
        });
    }

    function render() {
        var d = state.data;
        state.colors = colorMap(d.lines);
        $('[data-notices]').innerHTML = d.warnings.map(function (w) {
            return '<div class="wl-notice" role="status">לא נכלל בתרשים: ' + esc(w) + ". נסו 'רענון שערים'.</div>";
        }).join('');
        var hasLines = d.lines.length > 0;
        $('[data-nodata]').hidden = hasLines;
        $('[data-blocks]').hidden = !hasLines;
        if (!hasLines) { destroyChart(); return; }
        renderStrip();
        renderPills();
        renderChart();
        renderBoard();
        renderTabs();
        renderWhatIf();
    }

    function colorMap(lines) {
        var used = {};
        var out = {};
        lines.forEach(function (line) {
            if (FIXED_COLOR[line.id]) { out[line.id] = FIXED_COLOR[line.id]; return; }
            var palette = KIND_COLORS[line.type] || ['#8492a6'];
            var n = used[line.type] || 0;
            out[line.id] = palette[n % palette.length];
            used[line.type] = n + 1;
        });
        return out;
    }

    // ------------------------------------------------------------------ 2. truth strip

    function renderStrip() {
        var box = $('[data-strip]');
        var b = state.data.boards;
        var pick = function (m) { return b[m].filter(function (r) { return r.id === 'net-worth'; })[0]; };
        var gross = (pick('GROSS') || {}).net_return;
        var fees = (pick('NET_FEES') || {}).net_return;
        var tax = (pick('NET_TAX') || {}).net_return;
        var row = pick(state.mode);
        if (!finite(gross) || !finite(fees) || !finite(tax) || !row) { box.hidden = true; return; }
        box.hidden = false;
        var worthLine = state.data.lines.filter(function (l) { return l.id === 'net-worth'; })[0];
        var worth = worthLine ? worthLine.value[worthLine.value.length - 1] : row.value;
        var feeCost = gross - fees;
        var taxCost = fees - tax;
        var steps = [
            { key: 'GROSS', label: 'תשואה ברוטו', value: gross, note: 'לפני כל עלות' },
            { key: 'NET_FEES', label: 'אחרי עמלות', value: fees, note: pct(feeCost, 1, false) + ' לעמלות' },
            { key: 'NET_TAX', label: 'אחרי עמלות ומס', value: tax, note: pct(taxCost, 1, false) + ' למס' },
        ];
        var html = '<div class="wl-strip-row">' +
            '<div><div class="wl-stat-label">שווי כולל</div>' +
            '<div data-worth>' + num(money(worth, state.currency), 'wl-worth') + '</div>' +
            '<div class="wl-stat-note">' + esc(WORTH_NOTE[state.mode]) + '</div></div>';
        steps.forEach(function (s) {
            var note = s.key === 'GROSS' ? esc(s.note) : num(s.note.split(' ')[0]) + ' ' + esc(s.note.split(' ').slice(1).join(' '));
            html += '<div class="wl-step' + (s.key === state.mode ? '' : ' is-dim') + '" data-step="' + s.key + '">' +
                '<div class="wl-stat-label">' + esc(s.label) + '</div>' +
                '<div class="wl-step-value">' + num(pct(s.value), tone(s.value)) + '</div>' +
                '<div class="wl-stat-note">' + note + '</div></div>';
        });
        html += '<div class="wl-costs">' +
            '<div><div class="wl-stat-label">עמלות ששולמו</div><div class="wl-cost-value">' + num(money(row.total_fees_ils)) + '</div></div>' +
            '<div><div class="wl-stat-label">נטל מס</div><div class="wl-cost-value">' + num(money(row.tax_drag_ils)) + '</div></div>' +
            '</div></div>';
        if (gross > 0 && tax > 0) {
            var w = function (x) { return Math.max(0, Math.min(100, (x / gross) * 100)).toFixed(2) + '%'; };
            html += '<div class="wl-truthbar" aria-hidden="true">' +
                '<span style="width:' + w(tax) + ';background:#e8b04b" title="נשאר לך"></span>' +
                '<span style="width:' + w(taxCost) + ';background:rgba(240,118,139,.7)" title="מס"></span>' +
                '<span style="width:' + w(feeCost) + ';background:rgba(181,140,242,.7)" title="עמלות"></span></div>' +
                '<div class="wl-legend"><span>' + dot('#e8b04b') + 'נשאר לך</span><span>' + dot('rgba(240,118,139,.7)') +
                'מס</span><span>' + dot('rgba(181,140,242,.7)') + 'עמלות</span></div>';
        }
        box.innerHTML = html;
    }

    // ------------------------------------------------------------------ 3. chart + pills

    function drawable() {
        return state.data.lines.filter(function (l) { return !(state.metric === 'value' && l.type === 'BENCHMARK'); });
    }
    function lineSource(line) {
        return state.metric === 'pct' ? line.pct.map(function (v) { return v * 100; }) : line.value;
    }
    function allDates(lines) {
        var seen = {};
        lines.forEach(function (l) { l.dates.forEach(function (d) { seen[d] = 1; }); });
        return Object.keys(seen).sort();
    }
    // Value of each line on each chart label (null before a line starts).
    function aligned(lines, labels) {
        var out = {};
        lines.forEach(function (l) {
            var src = lineSource(l);
            var byDate = {};
            l.dates.forEach(function (d, i) { byDate[d] = src[i]; });
            out[l.id] = labels.map(function (d) { return d in byDate ? byDate[d] : null; });
        });
        return out;
    }

    function renderPills() {
        var box = $('[data-pills]');
        box.innerHTML = drawable().map(function (line) {
            var on = !state.hidden[line.id];
            return '<button type="button" class="wl-pill" data-line-id="' + esc(line.id) + '" aria-pressed="' + on + '"' +
                ' title="' + esc((on ? 'הסתרת ' : 'הצגת ') + line.name) + '">' +
                '<i class="wl-dot" style="background:' + (on ? state.colors[line.id] : 'transparent') +
                ';box-shadow:inset 0 0 0 1.5px ' + state.colors[line.id] + '" aria-hidden="true"></i>' +
                '<span class="wl-pill-name" dir="auto">' + esc(line.name) + '</span>' +
                '<span class="wl-num wl-pill-value" dir="ltr"></span>' +
                '<span class="wl-pill-spread"></span></button>';
        }).join('');
        updatePills(null);
    }
    box_on($('[data-pills]'), 'click', '.wl-pill', function (btn) {
        var id = btn.getAttribute('data-line-id');
        state.hidden[id] = !state.hidden[id];
        var on = !state.hidden[id];
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        btn.title = (on ? 'הסתרת ' : 'הצגת ') + $('.wl-pill-name', btn).textContent;
        $('.wl-dot', btn).style.background = on ? state.colors[id] : 'transparent';
        if (chart) {
            chart.data.datasets.forEach(function (ds, i) {
                if (ds.lineId === id) chart.setDatasetVisibility(i, on);
            });
            chart.update('none');
        }
        updatePills(null);
    });

    // Pills show the reading at the hovered day (index into chart labels), or each line's latest.
    function updatePills(index) {
        if (!state.data) return;
        var lines = drawable();
        var labels = chart ? chart.data.labels : allDates(lines);
        var values = chart ? chart.$wlValues : aligned(lines, labels);
        var reading = function (line) {
            var arr = values[line.id] || [];
            if (index != null) return arr[index];
            var src = lineSource(line);
            return src[src.length - 1];
        };
        var bench = lines.filter(function (l) { return l.type === 'BENCHMARK'; })[0];
        var benchNow = bench ? reading(bench) : null;
        lines.forEach(function (line) {
            var pill = $('.wl-pill[data-line-id="' + cssEsc(line.id) + '"]');
            if (!pill) return;
            var v = reading(line);
            $('.wl-pill-value', pill).textContent = v == null ? '–'
                : state.metric === 'pct' ? pct(v / 100) : money(v, state.currency);
            var spreadEl = $('.wl-pill-spread', pill);
            var spread = state.metric === 'pct' && line.type !== 'BENCHMARK' && v != null && benchNow != null ? v - benchNow : null;
            if (spread == null) { spreadEl.innerHTML = ''; return; }
            spreadEl.innerHTML = '<span class="wl-num ' + (spread >= 0 ? 'wl-up' : 'wl-down') + '" dir="ltr">' +
                esc(pct(spread / 100)) + '</span> מול S&amp;P';
        });
        var date = index != null ? labels[index] : (labels.length ? labels[labels.length - 1] : '');
        $('[data-chart-date]').textContent = date || '';
    }

    function destroyChart() {
        if (chart) { chart.destroy(); chart = null; }
    }

    // A thin vertical guide at the hovered day.
    var guidePlugin = {
        id: 'wlGuide',
        afterDatasetsDraw: function (c) {
            var active = c.tooltip && c.tooltip.getActiveElements ? c.tooltip.getActiveElements() : [];
            if (!active.length) return;
            var x = active[0].element.x;
            var ctx = c.ctx;
            ctx.save();
            ctx.strokeStyle = '#3a475a';
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(x, c.chartArea.top);
            ctx.lineTo(x, c.chartArea.bottom);
            ctx.stroke();
            ctx.restore();
        },
    };

    // The floating reading at the hovered day: the visible lines from the highest down,
    // and between each two neighbours the gap that the eye sees on the chart.
    var tip = document.createElement('div');
    tip.className = 'wl-tip';
    tip.dir = 'rtl';
    tip.hidden = true;
    function hideTip() { tip.hidden = true; }
    function showTip(c, index, caretX) {
        var pctMode = state.metric === 'pct';
        var show = function (v) { return pctMode ? pct(v / 100) : money(v, state.currency); };
        var gap = function (v) { return pctMode ? pct(v / 100, 1, false) : money(v, state.currency); };
        var rows = [];
        c.data.datasets.forEach(function (ds, i) {
            var v = ds.data[index];
            if (c.isDatasetVisible(i) && finite(v)) rows.push({ name: ds.label, color: ds.borderColor, value: v });
        });
        if (!rows.length) { hideTip(); return; }
        rows.sort(function (a, b) { return b.value - a.value; });
        var d = c.data.labels[index] || '';
        var html = '<div class="wl-tip-date">' + num(d.length === 10 ? displayDate(d) : d) + '</div>';
        rows.forEach(function (row, i) {
            if (i) html += '<div class="wl-tip-gap">' + num(gap(rows[i - 1].value - row.value)) + ' פער</div>';
            html += '<div class="wl-tip-row">' + dot(row.color) + '<span class="wl-tip-name" dir="auto">' + esc(row.name) +
                '</span>' + num(show(row.value)) + '</div>';
        });
        tip.innerHTML = html;
        tip.hidden = false;
        // Beside the guide line, on the side with more room; never over the hovered day itself.
        var area = c.chartArea;
        var left = caretX > (area.left + area.right) / 2 ? caretX - tip.offsetWidth - 12 : caretX + 12;
        tip.style.left = Math.max(0, Math.min(left, c.width - tip.offsetWidth)) + 'px';
        tip.style.top = area.top + 'px';
    }

    function renderChart() {
        if (!state.data || typeof window.Chart === 'undefined') return;
        destroyChart();
        hideTip();
        renderPills();
        var lines = drawable();
        var labels = allDates(lines);
        var values = aligned(lines, labels);
        var currency = state.currency;
        var pctMode = state.metric === 'pct';
        var canvas = document.getElementById('wealth-chart');
        var narrow = window.innerWidth < 640;
        chart = new window.Chart(canvas, {
            type: 'line',
            data: {
                labels: labels,
                datasets: lines.map(function (line) {
                    return {
                        lineId: line.id,
                        label: line.name,
                        data: values[line.id],
                        borderColor: state.colors[line.id],
                        backgroundColor: state.colors[line.id],
                        borderWidth: line.id === 'net-worth' ? 3 : 1.75,
                        borderDash: line.type === 'BENCHMARK' ? [6, 4] : [],
                        pointRadius: 0,
                        pointHoverRadius: 3,
                        tension: 0,
                        spanGaps: false,
                        hidden: !!state.hidden[line.id],
                    };
                }),
            },
            options: {
                animation: false,
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        enabled: false,
                        external: function (ctx) {
                            var t = ctx.tooltip;
                            if (!t || t.opacity === 0 || !t.dataPoints || !t.dataPoints.length) {
                                updatePills(null);
                                hideTip();
                            } else {
                                updatePills(t.dataPoints[0].dataIndex);
                                showTip(ctx.chart, t.dataPoints[0].dataIndex, t.caretX);
                            }
                        },
                    },
                },
                scales: {
                    x: {
                        grid: { display: false },
                        border: { display: false },
                        ticks: {
                            color: '#8492a6',
                            maxRotation: 0,
                            autoSkip: true,
                            maxTicksLimit: narrow ? 4 : 8,
                            font: { size: 11 },
                            callback: function (value) {
                                var d = this.getLabelForValue(value) || '';
                                return d.length === 10 ? d.slice(8, 10) + '.' + d.slice(5, 7) + '.' + d.slice(2, 4) : d;
                            },
                        },
                    },
                    y: {
                        position: 'right',
                        grid: { color: '#1e2836' },
                        border: { display: false },
                        ticks: {
                            color: '#8492a6',
                            font: { size: 11 },
                            maxTicksLimit: 6,
                            callback: function (v, i, ticks) {
                                var step = tickStep(ticks);
                                if (!pctMode) return compact(v, currency, step);
                                var digits = digitsFor(step, 0);
                                var shown = Math.abs(v).toFixed(digits);
                                return (Number(shown) === 0 ? '' : v > 0 ? '+' : '−') + shown + '%';
                            },
                        },
                    },
                },
            },
            plugins: [guidePlugin],
        });
        chart.$wlValues = values;
        updatePills(null);
    }
    var chartBox = $('.wl-chart');
    chartBox.appendChild(tip);
    ['mouseleave', 'touchend', 'touchcancel'].forEach(function (type) {
        chartBox.addEventListener(type, function () {
            if (!chart) return;
            chart.tooltip.setActiveElements([], { x: 0, y: 0 });
            chart.update('none');
            updatePills(null);
            hideTip();
        }, { passive: true });
    });

    // ------------------------------------------------------------------ 4. table

    function renderBoard() {
        var rows = state.data.boards[state.mode].slice();
        var key = state.sort.key;
        var val = function (r) { return finite(r[key]) ? r[key] : -Infinity; };
        rows.sort(function (a, b) { return state.sort.desc ? val(b) - val(a) : val(a) - val(b); });
        var selected = activePortfolio();
        var head = '<thead><tr><th scope="col">תיק</th>' + COLUMNS.map(function (c) {
            var active = c.key === key;
            var arrow = active ? '<span class="wl-arrow" aria-hidden="true">' + (state.sort.desc ? '▼' : '▲') + '</span>' : '';
            return '<th scope="col" aria-sort="' + (active ? (state.sort.desc ? 'descending' : 'ascending') : 'none') + '">' +
                '<button type="button" class="wl-sort' + (active ? ' is-active' : '') + '" data-sort="' + c.key + '" title="' +
                esc(c.title) + '">' + esc(c.label) + arrow + '</button></th>';
        }).join('') + '</tr></thead>';
        var body = '<tbody>' + rows.map(function (r) {
            var openable = OPENABLE[r.type];
            var name = openable
                ? '<button type="button" class="wl-name-main" dir="auto" data-open="' + esc(r.id) + '">' + esc(r.name) + '</button>'
                : '<span class="wl-name-main" dir="auto">' + esc(r.name) + '</span>';
            return '<tr data-row-id="' + esc(r.id) + '" class="' + (openable ? 'is-openable' : '') + (r.id === selected ? ' is-selected' : '') + '">' +
                '<th scope="row"><span class="wl-name">' + dot(state.colors[r.id] || '#8492a6') +
                '<span class="wl-name-text">' + name + '<span class="wl-kind">' + esc(r.type === 'TOTAL' ? 'כל הכסף האמיתי' : (KIND_LABEL[r.type] || '')) + '</span></span></span></th>' +
                COLUMNS.map(function (c) { return '<td>' + cell(r, c.key) + '</td>'; }).join('') + '</tr>';
        }).join('') + '</tbody>';
        $('[data-board]').innerHTML = head + body;
    }
    function cell(r, key) {
        var v = r[key];
        if (key === 'sharpe') return num(fixed(v));
        if (key === 'total_fees_ils' || key === 'tax_drag_ils') return num(money(v));
        if (key === 'max_drawdown') return num(pct(v, 1, false), v ? 'wl-down' : 'wl-muted');
        return num(pct(v), tone(v));
    }
    box_on($('[data-board]'), 'click', '[data-sort]', function (btn) {
        var key = btn.getAttribute('data-sort');
        state.sort = { key: key, desc: state.sort.key === key ? !state.sort.desc : true };
        renderBoard();
        var again = $('[data-sort="' + key + '"]');
        if (again) again.focus();
    });
    $('[data-board]').addEventListener('click', function (e) {
        if (e.target.closest('[data-sort]')) return;
        var tr = e.target.closest('tr[data-row-id]');
        if (!tr || !tr.classList.contains('is-openable')) return;
        openPortfolio(tr.getAttribute('data-row-id'), true);
    });

    // ------------------------------------------------------------------ 5. inside a portfolio

    function openable() {
        return state.data.boards[state.mode].filter(function (r) { return OPENABLE[r.type]; });
    }
    function activePortfolio() {
        var list = openable();
        var ok = list.some(function (r) { return r.id === state.selected; });
        return ok ? state.selected : (list[0] ? list[0].id : null);
    }
    function openPortfolio(id, scroll) {
        state.selected = id;
        renderBoard();
        renderTabs();
        if (scroll) {
            var dive = document.getElementById('wl-dive');
            if (dive && dive.scrollIntoView) dive.scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'start' });
        }
    }
    function renderTabs() {
        var active = activePortfolio();
        var tabs = $('[data-tabs]');
        tabs.innerHTML = openable().map(function (p) {
            var on = p.id === active;
            return '<button type="button" role="tab" aria-selected="' + on + '" tabindex="' + (on ? 0 : -1) + '" data-tab-id="' +
                esc(p.id) + '" aria-controls="wl-dive-panel">' + esc(p.name) + '</button>';
        }).join('');
        loadHoldings(active);
    }
    box_on($('[data-tabs]'), 'click', '[data-tab-id]', function (btn) {
        openPortfolio(btn.getAttribute('data-tab-id'), false);
    });
    $('[data-tabs]').addEventListener('keydown', function (e) {
        var step = { ArrowLeft: 1, ArrowRight: -1 }[e.key];
        if (!step) return;
        var tabs = $$('[role="tab"]', this);
        var at = tabs.indexOf(document.activeElement);
        if (at < 0) return;
        e.preventDefault();
        var next = tabs[(at + step + tabs.length) % tabs.length];
        openPortfolio(next.getAttribute('data-tab-id'), false);
        var again = $('[data-tab-id="' + cssEsc(next.getAttribute('data-tab-id')) + '"]');
        if (again) again.focus();
    });

    var holdingsTicket = 0;
    function loadHoldings(id) {
        var box = $('[data-dive]');
        box.id = 'wl-dive-panel';
        box.setAttribute('role', 'tabpanel');
        if (!id) { box.innerHTML = ''; return; }
        var ticket = ++holdingsTicket;
        if (!box.innerHTML) box.innerHTML = '<p class="wl-muted">טוען…</p>';
        getJSON('/api/wealth/portfolios/' + encodeURIComponent(id) + '/holdings').then(function (h) {
            if (ticket !== holdingsTicket) return;
            renderHoldings(h);
        }).catch(function (err) {
            if (ticket !== holdingsTicket) return;
            box.innerHTML = '<p class="wl-down">לא הצלחתי לטעון את התיק: ' + esc(err.message) + '</p>';
        });
    }
    function renderHoldings(h) {
        var total = h.total_ils;
        var slices = h.holdings.map(function (x, i) {
            return { label: x.ticker, value: x.value_ils, color: SHADES[i % SHADES.length] };
        });
        if (h.cash_ils > 1) slices.push({ label: 'מזומן', value: h.cash_ils, color: '#5b6779' });
        var share = function (v) { return total > 0 ? v / total : 0; };
        var asOf = 'נכון ל־' + num(h.as_of) + (h.fx != null ? ', לפי ' + num('₪' + fixed(h.fx, 3)) + ' לדולר' : '');
        var html = '<div class="wl-dive-total">' + num(money(total), 'wl-dive-amount') + '<span class="wl-muted">' + asOf + '</span></div>';
        html += '<div class="wl-alloc" role="img" aria-label="חלוקת התיק">' + slices.map(function (s) {
            return '<span style="width:' + (share(s.value) * 100).toFixed(2) + '%;background:' + s.color + '" title="' +
                esc(s.label + ' ' + pct(share(s.value), 1, false)) + '"></span>';
        }).join('') + '</div>';
        html += '<div class="wl-legend">' + slices.map(function (s) {
            return '<span>' + dot(s.color) + num(s.label) + ' ' + num(pct(share(s.value), 1, false)) + '</span>';
        }).join('') + '</div>';
        html += '<div class="wl-scroll"><table class="wl-table wl-holdings"><thead><tr>' +
            ['נייר', 'יחידות', 'שער', 'שווי', 'רווח לפני מס', 'מס במכירה', 'רווח אחרי מס'].map(function (t) {
                return '<th scope="col">' + t + '</th>';
            }).join('') + '</tr></thead><tbody>';
        if (!h.holdings.length) {
            html += '<tr><td colspan="7" class="wl-muted">אין כרגע ניירות בתיק: הכול במזומן.</td></tr>';
        }
        h.holdings.forEach(function (x) {
            html += '<tr><th scope="row">' + num(x.ticker) + '</th>' +
                '<td>' + num(fixed(x.quantity, x.quantity % 1 ? 2 : 0)) + '</td>' +
                '<td>' + num(money(x.price, x.currency, 2)) + '</td>' +
                '<td>' + num(money(x.value_ils)) + '</td>' +
                '<td>' + num(money(x.pnl_gross_ils), tone(x.pnl_gross_ils)) + ' ' + num(pct(x.pnl_gross_pct), 'wl-faint') + '</td>' +
                '<td>' + (x.est_tax_ils ? num(money(-x.est_tax_ils), 'wl-muted') : num('–', 'wl-muted')) + '</td>' +
                '<td>' + num(money(x.pnl_net_ils), tone(x.pnl_net_ils)) + '</td></tr>';
        });
        html += '</tbody></table></div>';
        var fees = Object.keys(h.fees_by_kind_ils || {});
        if (fees.length) {
            html += '<div class="wl-fees"><span class="wl-muted">עלויות עד היום</span>' + fees.map(function (k) {
                return '<span>' + esc(FEE_LABEL[k] || k) + ' ' + num(money(h.fees_by_kind_ils[k]), 'wl-muted') + '</span>';
            }).join('') + '</div>';
        }
        html += '<button type="button" class="wl-delete" data-delete="' + esc(h.portfolio_id) + '">מחיקת התיק</button>';
        $('[data-dive]').innerHTML = html;
    }

    // Delete only after the undo window passes untouched.
    box_on($('[data-dive]'), 'click', '[data-delete]', function (btn) {
        var id = btn.getAttribute('data-delete');
        btn.disabled = true;
        var undone = false;
        var undo = function () { undone = true; btn.disabled = false; };
        if (typeof window.AppToast === 'function') {
            toast('התיק יימחק', 'בטל', undo, 6000);
        } else if (!window.confirm('למחוק את התיק?')) {
            undo();
            return;
        }
        setTimeout(function () {
            if (undone) return;
            request('DELETE', '/api/wealth/portfolios/' + encodeURIComponent(id)).then(function () {
                toast('התיק נמחק');
                state.selected = null;
                return refreshPortfolios();
            }).catch(function (err) {
                btn.disabled = false;
                toast(err.message);
            });
        }, typeof window.AppToast === 'function' ? 6000 : 0);
    });

    // ------------------------------------------------------------------ 6. what-if

    function blend(lines, weights) {
        var used = lines.filter(function (l) { return (weights[l.id] || 0) > 0; });
        var sum = used.reduce(function (s, l) { return s + weights[l.id]; }, 0);
        if (!used.length || sum <= 0) return null;
        var maps = used.map(function (l) {
            var m = {};
            l.dates.forEach(function (d, i) { m[d] = l.daily_return[i]; });
            return m;
        });
        var dates = used[0].dates.filter(function (d) { return maps.every(function (m) { return d in m; }); });
        if (dates.length < 2) return null;
        var growth = 1;
        var peak = 1;
        var drawdown = 0;
        var returns = [];
        var path = [1];
        dates.slice(1).forEach(function (d) {
            var r = used.reduce(function (s, l, i) { return s + (weights[l.id] / sum) * (maps[i][d] || 0); }, 0);
            returns.push(r);
            growth *= 1 + r;
            peak = Math.max(peak, growth);
            drawdown = Math.min(drawdown, growth / peak - 1);
            path.push(growth);
        });
        var mean = returns.reduce(function (s, r) { return s + r; }, 0) / returns.length;
        var sd = Math.sqrt(returns.reduce(function (s, r) { return s + (r - mean) * (r - mean); }, 0) / Math.max(returns.length - 1, 1));
        var days = (Date.parse(dates[dates.length - 1]) - Date.parse(dates[0])) / 86400000;
        return {
            total: growth - 1,
            cagr: days > 0 ? Math.pow(growth, 365.25 / days) - 1 : NaN,
            drawdown: drawdown,
            sharpe: sd > 0 ? (mean / sd) * Math.sqrt(252) : NaN,
            path: path,
        };
    }
    function candidates() {
        return state.data.lines.filter(function (l) { return OPENABLE[l.type]; });
    }
    function todaysMix() {
        var list = candidates();
        var owned = list.filter(function (l) { return l.type !== 'SHADOW'; });
        var total = owned.reduce(function (s, l) { return s + l.value[l.value.length - 1]; }, 0);
        var out = {};
        list.forEach(function (l) {
            out[l.id] = l.type === 'SHADOW' || total <= 0 ? 0 : Math.round((l.value[l.value.length - 1] / total) * 100);
        });
        return out;
    }
    function renderWhatIf() {
        var list = candidates();
        var ids = list.map(function (l) { return l.id; }).join('|');
        if (!state.weights || ids !== state.weightIds) {
            state.weights = todaysMix();
            state.weightIds = ids;
        }
        var box = $('[data-whatif]');
        box.innerHTML = '<div class="wl-sliders">' + list.map(function (l) {
            return '<label class="wl-slider"><span class="wl-slider-name">' + dot(state.colors[l.id]) + '<span dir="auto">' + esc(l.name) +
                '</span></span><input type="range" dir="ltr" min="0" max="100" step="1" data-weight-id="' + esc(l.id) + '" value="' +
                (state.weights[l.id] || 0) + '" aria-label="' + esc('משקל ' + l.name) + '">' +
                '<span class="wl-num" dir="ltr" data-share="' + esc(l.id) + '"></span></label>';
        }).join('') + '</div><div data-whatif-result></div>';
        renderWhatIfResult();
    }
    function renderWhatIfResult() {
        var list = candidates();
        var sum = list.reduce(function (s, l) { return s + (state.weights[l.id] || 0); }, 0);
        list.forEach(function (l) {
            var el = $('[data-share="' + cssEsc(l.id) + '"]');
            if (el) el.textContent = pct(sum > 0 ? (state.weights[l.id] || 0) / sum : 0, 0, false);
        });
        var bench = state.data.lines.filter(function (l) { return l.type === 'BENCHMARK'; })[0];
        var mine = blend(list, state.weights);
        var today = blend(list, todaysMix());
        var sp = bench ? blend([bench], (function () { var w = {}; w[bench.id] = 1; return w; })()) : null;
        var out = $('[data-whatif-result]');
        if (!mine) {
            out.innerHTML = '<p class="wl-muted" style="margin-top:14px">תנו משקל לפחות לתיק אחד כדי לראות תוצאה.</p>';
            return;
        }
        var rows = [
            { key: 'mine', label: 'החלוקה שלך', stats: mine, color: '#e8b04b' },
            { key: 'today', label: 'החלוקה של היום', stats: today, color: '#8492a6' },
            { key: 'sp', label: 'S&P 500', stats: sp, color: '#aeb8c6' },
        ];
        out.innerHTML = spark([today ? { path: today.path, color: '#8492a6', dashed: true } : null,
            { path: mine.path, color: '#e8b04b' }]) +
            '<div class="wl-scroll"><table class="wl-table"><thead><tr><th scope="col"><span class="wl-label">חלוקה</span></th>' +
            ['תשואה', 'שנתי', 'ירידה מרבית', 'שארפ'].map(function (t) { return '<th scope="col">' + t + '</th>'; }).join('') +
            '</tr></thead><tbody>' + rows.filter(function (r) { return r.stats; }).map(function (r) {
                var s = r.stats;
                return '<tr data-whatif-row="' + r.key + '"><th scope="row">' + dot(r.color) + esc(r.label) + '</th>' +
                    '<td>' + num(pct(s.total), tone(s.total)) + '</td>' +
                    '<td>' + num(pct(s.cagr), tone(s.cagr)) + '</td>' +
                    '<td>' + num(pct(s.drawdown, 1, false), 'wl-down') + '</td>' +
                    '<td>' + num(fixed(s.sharpe)) + '</td></tr>';
            }).join('') + '</tbody></table></div>';
    }
    function spark(paths) {
        paths = paths.filter(Boolean);
        var all = [];
        paths.forEach(function (p) { all = all.concat(p.path); });
        if (all.length < 2) return '';
        var lo = Math.min.apply(null, all);
        var hi = Math.max.apply(null, all);
        var d = function (path) {
            return path.map(function (v, i) {
                var x = (i / Math.max(path.length - 1, 1)) * 300;
                var y = 70 - ((v - lo) / (hi - lo || 1)) * 64 - 3;
                return (i ? 'L' : 'M') + x.toFixed(1) + ',' + y.toFixed(1);
            }).join('');
        };
        return '<svg class="wl-spark" viewBox="0 0 300 70" preserveAspectRatio="none" role="img" aria-label="צמיחת החלוקה שלך מול החלוקה של היום" dir="ltr">' +
            paths.map(function (p) {
                return '<path d="' + d(p.path) + '" fill="none" stroke="' + p.color + '" stroke-width="' + (p.dashed ? 1.25 : 1.75) +
                    '"' + (p.dashed ? ' stroke-dasharray="4 3"' : '') + ' vector-effect="non-scaling-stroke"/>';
            }).join('') + '</svg>';
    }
    $('[data-whatif]').addEventListener('input', function (e) {
        var input = e.target.closest('[data-weight-id]');
        if (!input) return;
        state.weights[input.getAttribute('data-weight-id')] = Number(input.value);
        renderWhatIfResult();
    });
    $('[data-whatif-reset]').addEventListener('click', function () {
        if (!state.data) return;
        state.weights = todaysMix();
        renderWhatIf();
    });

    // ------------------------------------------------------------------ 7. adding data

    function refreshPortfolios() {
        return getJSON('/api/wealth/portfolios').then(function (list) {
            var empty = !list.length;
            setEmpty(empty);
            if (empty) { state.data = null; destroyChart(); return; }
            return load();
        });
    }
    // After new rows: show them now, then fetch prices for any new ticker and show again (best effort).
    function afterWrite() {
        return refreshPortfolios().then(function () {
            return request('POST', '/api/wealth/market/refresh', {}).then(function (res) {
                var written = res && res.written ? res.written : {};
                if ((written['USDILS=X'] || 0) > 0 && !state.hasFx) { state.hasFx = true; syncControls(); }
                var any = Object.keys(written).some(function (k) { return written[k] > 0; });
                if (any) return refreshPortfolios();
            }, function () { /* prices stay as they are; the gold notice says what is missing */ });
        });
    }

    // IBI's monthly PDFs, one or many, old or new: each settles on its own date, and the panel says
    // per statement what was read and what had to be estimated. It stays until the next action.
    var statementFile = $('[data-file="statement"]');
    var statementResult = $('[data-statement-result]');
    function hideStatementResult() { statementResult.hidden = true; }
    $$('[data-add], [data-refresh]').forEach(function (btn) {
        if (btn.getAttribute('data-add') !== 'statement') btn.addEventListener('click', hideStatementResult);
    });
    $('[data-add="statement"]').addEventListener('click', function () {
        hideStatementResult();
        statementFile.click();
    });
    function displayDate(iso) {
        var p = String(iso || '').split('-');
        return p.length === 3 ? p[2] + '/' + p[1] + '/' + p[0] : String(iso || '');
    }
    function qty(x) { return finite(x) ? String(Math.round(x * 10000) / 10000) : '–'; }
    function estimatedLine(e) {
        if (e.kind === 'BUY') return 'קנייה משוערת: ' + num(qty(e.quantity) + ' ' + e.ticker) + ' לפי שער סוף החודש';
        if (e.kind === 'SELL') return 'מכירה משוערת: ' + num(qty(e.quantity) + ' ' + e.ticker) + ' לפי שער סוף החודש';
        if (e.kind === 'DEPOSIT') return 'הפקדה משוערת: ' + num(money(e.amount_ils, 'ILS', 2));
        return 'משיכה משוערת: ' + num(money(e.amount_ils, 'ILS', 2));
    }
    // One block per statement, in date order: its date, where it settled, then what was read.
    function statementBlock(res) {
        var day = num(displayDate(res.statement_date));
        var lead = res.refreshed ? day + ' עודכן: ' : '';
        var counts = num(String(res.dividends)) + ' דיבידנדים, ' + num(String(res.fees)) + ' עמלות';
        var html;
        if (res.placement === 'opening') {
            html = '<p>' + lead + 'התיק נפתח ב-' + day + ': ' + num(String(res.holdings)) +
                ' ניירות, שווי ' + num(money(res.total_ils, 'ILS', 2)) + '.</p>';
        } else if (res.placement === 'start') {
            html = '<p>' + lead + 'ההיסטוריה מתחילה עכשיו ב-' + day + ': ' + num(String(res.holdings)) +
                ' ניירות, שווי ' + num(money(res.total_ils, 'ILS', 2)) + '.</p>';
        } else if (res.placement === 'between') {
            html = '<p>' + (lead || day + ' ') + 'שובץ בין הדוחות: ' + counts + '</p>';
        } else {
            html = '<p>' + (lead || day + ': ') + counts + '</p>';
        }
        if (res.estimated && res.estimated.length) {
            html += '<ul>' + res.estimated.map(function (e) {
                return '<li class="wl-estimated">' + estimatedLine(e) + '</li>';
            }).join('') + '</ul>';
        }
        if (res.unparsed && res.unparsed.length) {
            html += '<details><summary>שורות שלא זוהו: ' + num(String(res.unparsed.length)) + '</summary><pre dir="auto">' +
                res.unparsed.map(esc).join('\n') + '</pre></details>';
        }
        return '<div class="wl-statement">' + html + '</div>';
    }
    function renderStatementResult(res) {
        var html = (res.statements || []).map(statementBlock).join('');
        html += (res.failed || []).map(function (f) {
            return '<p class="wl-failed">' + esc(f.filename) + ': ' + esc(f.detail) + '</p>';
        }).join('');
        statementResult.classList.remove('is-error');
        statementResult.innerHTML = html;
        statementResult.hidden = false;
    }
    statementFile.addEventListener('change', function () {
        var files = statementFile.files ? Array.prototype.slice.call(statementFile.files) : [];
        if (!files.length) return;
        var btn = $('[data-add="statement"]');
        btn.disabled = true;
        hideStatementResult();
        var form = new FormData();
        files.forEach(function (file) { form.append('file', file); });
        request('POST', '/api/wealth/import/ibi-statement', form, true).then(function (res) {
            var done = res.statements || [];
            toast(done.length === 1 ? 'הדוח של ' + displayDate(done[0].statement_date) + ' נקלט'
                : 'נקלטו ' + done.length + ' דוחות');
            renderStatementResult(res);
            return afterWrite();
        }).catch(function (err) {
            statementResult.classList.add('is-error');
            statementResult.textContent = err.message;
            statementResult.hidden = false;
        }).then(function () {
            btn.disabled = false;
            statementFile.value = '';
        });
    });

    var ibiFile = $('[data-file="ibi"]');
    var ibiErrors = $('[data-ibi-errors]');
    $('[data-add="ibi"]').addEventListener('click', function () { ibiFile.click(); });
    ibiFile.addEventListener('change', function () {
        var file = ibiFile.files && ibiFile.files[0];
        if (!file) return;
        var btn = $('[data-add="ibi"]');
        btn.disabled = true;
        ibiErrors.hidden = true;
        var form = new FormData();
        form.append('file', file);
        request('POST', '/api/wealth/import/ibi', form, true).then(function (res) {
            toast('נוספו ' + res.inserted + ' שורות' + (res.duplicates ? ', ' + res.duplicates + ' כבר היו' : ''));
            return afterWrite();
        }).catch(function (err) {
            var errors = err.body && err.body.detail && err.body.detail.errors;
            ibiErrors.innerHTML = (errors && errors.length ? errors : [err.message]).map(function (e) {
                return '<li>' + esc(e) + '</li>';
            }).join('');
            ibiErrors.hidden = false;
        }).then(function () {
            btn.disabled = false;
            ibiFile.value = '';
        });
    });

    function toggleForm(kind) {
        var form = $('[data-form="' + kind + '"]');
        var btn = $('[data-add="' + kind + '"]');
        var open = form.hidden;
        $$('[data-form]').forEach(function (f) { f.hidden = true; });
        $$('[data-add][aria-expanded]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
        form.hidden = !open;
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) {
            var date = $('input[type="date"]', form);
            if (date && !date.value) date.value = localIso(new Date());
            var first = $('input:not([type="hidden"])', form);
            if (first) first.focus();
        }
    }
    $('[data-add="provident"]').addEventListener('click', function () { toggleForm('provident'); });
    $('[data-add="shadow"]').addEventListener('click', function () { toggleForm('shadow'); });

    function formError(form, msg) {
        var el = $('[data-form-error]', form);
        el.textContent = msg || '';
        el.hidden = !msg;
    }
    function numberOrNull(value) {
        if (value === '' || value == null) return null;
        var n = Number(value);
        return isFinite(n) ? n : null;
    }

    var providentForm = $('[data-form="provident"]');
    providentForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var f = providentForm.elements;
        var body = { date: f.date.value, balance: numberOrNull(f.balance.value) };
        var deposit = numberOrNull(f.deposit.value);
        var fee = numberOrNull(f.management_fee.value);
        if (deposit != null) body.deposit = deposit;
        if (fee != null) body.management_fee = fee;
        formError(providentForm, '');
        request('POST', '/api/wealth/provident/entry', body).then(function (res) {
            toast(res.inserted ? 'הדוח נשמר' : 'הדוח כבר היה שמור');
            providentForm.reset();
            toggleForm('provident');
            return afterWrite();
        }).catch(function (err) { formError(providentForm, importError(err)); });
    });
    var providentFile = $('[data-file="provident"]');
    $('[data-file-open="provident"]').addEventListener('click', function () { providentFile.click(); });
    providentFile.addEventListener('change', function () {
        var file = providentFile.files && providentFile.files[0];
        if (!file) return;
        var form = new FormData();
        form.append('file', file);
        formError(providentForm, '');
        request('POST', '/api/wealth/import/provident', form, true).then(function (res) {
            toast('נוספו ' + res.inserted + ' שורות' + (res.duplicates ? ', ' + res.duplicates + ' כבר היו' : ''));
            toggleForm('provident');
            return afterWrite();
        }).catch(function (err) { formError(providentForm, importError(err)); }).then(function () {
            providentFile.value = '';
        });
    });
    function importError(err) {
        var errors = err.body && err.body.detail && err.body.detail.errors;
        return errors && errors.length ? errors.join(' · ') : err.message;
    }

    function slug(name) {
        return String(name).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
    }
    var shadowForm = $('[data-form="shadow"]');
    shadowForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var f = shadowForm.elements;
        var name = f.name.value.trim();
        if (!name) return;
        formError(shadowForm, '');
        getJSON('/api/wealth/portfolios').then(function (list) {
            var taken = {};
            list.forEach(function (p) { taken[p.id] = 1; });
            var id = slug(name);
            if (!id) {
                var n = 1;
                while (taken['shadow-' + n]) n += 1;
                id = 'shadow-' + n;
            }
            return request('POST', '/api/wealth/shadow/portfolios', {
                id: id, name: name, initial_deposit_ils: numberOrNull(f.initial_deposit_ils.value) || 0,
            });
        }).then(function () {
            toast('תיק הנייר נוצר');
            shadowForm.reset();
            toggleForm('shadow');
            return afterWrite();
        }).catch(function (err) { formError(shadowForm, err.message); });
    });

    $('[data-refresh]').addEventListener('click', function () {
        var btn = this;
        btn.disabled = true;
        request('POST', '/api/wealth/market/refresh', {}).then(function (res) {
            toast('השערים עודכנו');
            var written = res && res.written ? res.written : {};
            if ((written['USDILS=X'] || 0) > 0 && !state.hasFx) { state.hasFx = true; syncControls(); }
            return refreshPortfolios();
        }).catch(function (err) { toast(err.message); }).then(function () { btn.disabled = false; });
    });

    // ------------------------------------------------------------------ helpers + boot

    function box_on(el, type, selector, handler) {
        el.addEventListener(type, function (e) {
            var target = e.target.closest(selector);
            if (target && el.contains(target)) handler(target, e);
        });
    }
    function cssEsc(value) {
        return window.CSS && CSS.escape ? CSS.escape(value) : String(value).replace(/["\\]/g, '\\$&');
    }

    if (!state.hasFx && state.currency === 'USD') state.currency = 'ILS';
    syncControls();
    var resizeTimer = null;
    window.addEventListener('resize', function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () { if (state.data && state.data.lines.length) renderChart(); }, 200);
    });
    if (BOOT.has_portfolios) load();
})();
