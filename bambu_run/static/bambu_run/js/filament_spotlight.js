/*
 * The Spotlight page. The server sends the words and numbers of every chart; this draws them, and runs the dialog to
 * make a chart. What can be chosen there comes from the server too, so the rules live in one place (spotlight.py).
 */
(() => {
    'use strict';

    const SERIES_COLORS = 5;
    const MAX_VALUE_LABELS = 13;
    const COUNT_UP_MS = 1100;
    const PREVIEW_DELAY_MS = 150;
    const CANVAS_CHARTS = ['columns', 'line', 'area'];
    const NAMES = ['type', 'sub_type', 'color', 'product', 'brand', 'printer', 'project', 'result', 'state'];
    const isStill = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const css = (element, name) => getComputedStyle(element).getPropertyValue(name).trim();

    /** Make an element. Text goes in as text, so names of prints can't add markup. */
    function make(tag, className, ...children) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        element.append(...children.filter(child => child !== null && child !== undefined));
        return element;
    }

    // ---------- colors ----------

    /** Give each series its color: the filament's own, red for failed, grey for the rest, or the next in the row. */
    function getFill(series, index, isOnly) {
        if (series.hex) return series.hex;
        if (series.name === 'Failed') return 'var(--spot-failed)';
        if (series.is_rest) return 'var(--spot-quiet)';
        return isOnly ? null : `var(--spot-${index % SERIES_COLORS + 1})`;
    }

    function makeDot(label, fill) {
        const dot = make('i', label.is_clear ? 'spot-dot spot-clear' : 'spot-dot');
        dot.style.setProperty('--fill', fill);
        return dot;
    }

    function makeName(label) {
        const name = make('span', 'spot-name', label.hex ? makeDot(label, label.hex) : null, make('span', '', label.name));
        name.title = label.full;
        return name;
    }

    // ---------- charts made of elements ----------

    function drawBars(chart, from = 0) {
        const totals = chart.labels.map((_, i) => chart.series.reduce((sum, series) => sum + (series.values[i] || 0), 0));
        // A year is as good as forever: without this limit the bars that matter would all look the same
        const limit = chart.soon ? 52 : Infinity;
        const highest = Math.max(...totals.map((total, i) => chart.labels[i].is_rest ? 0 : Math.min(total, limit)), 0) || 1;
        const isSplit = chart.series.length > 1;
        const bars = make('div', 'spot-bars');
        chart.labels.forEach((label, i) => {
            if (i < from) return;
            const text = isSplit ? sumText(chart, i) : chart.series[0].texts[i];
            const isQuiet = label.is_rest || chart.soon && totals[i] >= chart.soon;
            const value = make('span', `spot-value${isQuiet ? ' spot-later' : ''}`, text);
            if (label.is_rest) { // no bar: all the rest together would dwarf the ones that matter
                bars.append(make('div', 'spot-bar spot-later', make('span', '', 'All others'), value));
                return;
            }
            const track = make('div', 'spot-track');
            chart.series.forEach((series, s) => {
                if (!series.values[i]) return;
                const fill = make('div', 'spot-fill');
                fill.style.setProperty('--size', `${Math.min(series.values[i], limit) / highest * 100}%`);
                const isLater = chart.soon && series.values[i] >= chart.soon;
                const color = isSplit ? getFill(series, s) : isLater ? 'var(--spot-quiet)' : chart.soon ? null : getFill(label, i, true);
                if (color) fill.style.setProperty('--fill', color);
                if (!isSplit && !chart.soon && label.is_clear) fill.classList.add('spot-clear');
                if (isSplit) fill.dataset.spotTip = `${label.full}, ${series.name}: ${series.texts[i]}`;
                track.append(fill);
            });
            bars.append(make('div', 'spot-bar', makeName(label), track, value));
        });
        return bars;
    }

    /** Write the total of a split bar, like the server writes the parts. */
    function sumText(chart, i) {
        return formatTick(chart.series.reduce((sum, series) => sum + (series.values[i] || 0), 0), chart.unit, true);
    }

    function drawRing(chart) {
        const values = chart.series[0].values;
        const total = values.reduce((sum, value) => sum + value, 0) || 1;
        const ns = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(ns, 'svg');
        svg.setAttribute('viewBox', '0 0 100 100');
        svg.setAttribute('aria-hidden', 'true');
        const list = make('ul');
        const getPoint = share => [Math.cos(share / 50 * Math.PI), Math.sin(share / 50 * Math.PI)].map(part => 50 + 40 * part).join(' ');
        const addArc = (className, share, start, fill) => {
            const arc = document.createElementNS(ns, 'path');
            const end = start + Math.min(share, 99.99); // a full circle would end where it starts, and not show
            arc.setAttribute('d', `M${getPoint(start)}A40 40 0 ${share > 50 ? 1 : 0} 1 ${getPoint(end)}`);
            arc.setAttribute('class', className);
            arc.style.setProperty('--fill', fill);
            svg.append(arc);
            return arc;
        };
        let start = 0;
        chart.labels.forEach((label, i) => {
            const share = values[i] / total * 100;
            const fill = getFill(label, i);
            const shown = Math.max(share - (values.length > 1 ? 0.8 : 0), 0.3); // a gap between the slices
            if (label.hex) addArc('spot-edge', shown, start, 'none');
            addArc('spot-slice', shown, start, fill).dataset.spotTip = `${label.full}: ${chart.series[0].texts[i]}`;
            start += share;
            const name = make('span', 'spot-name', makeDot(label, fill), make('span', '', label.name));
            name.title = label.full;
            list.append(make('li', '', name, make('span', 'spot-later', chart.series[0].texts[i]), make('span', 'spot-value', `${Math.round(share)}%`)));
        });
        return make('div', 'spot-ring', svg, list);
    }

    function drawPodium(chart) {
        const podium = make('div', 'spot-podium');
        chart.labels.slice(0, 3).forEach((label, i) => {
            const place = make('div', 'spot-place', make('small', '', `#${i + 1}`), make('strong', '', label.name), make('b', '', chart.series[0].texts[i]));
            if (label.hex) place.style.setProperty('--fill', label.hex);
            podium.append(place);
        });
        const box = make('div', '', podium);
        if (chart.labels.length > 3) box.append(drawBars(chart, 3));
        return box;
    }

    function drawHeatmap(chart) {
        const highest = Math.max(...chart.series.flatMap(series => series.values.map(value => value || 0)), 0) || 1;
        const isWide = chart.labels.length > 12;
        const heat = make('div', 'spot-heat');
        heat.style.setProperty('--columns', chart.labels.length);
        heat.append(make('span'));
        chart.labels.forEach((label, i) => {
            const head = make('span', isWide ? 'spot-heat-hour' : 'spot-heat-head', !isWide || i % 3 === 0 ? label.name : '');
            head.title = label.full;
            heat.append(head);
        });
        chart.series.forEach(series => {
            heat.append(makeName(series));
            series.values.forEach((value, i) => {
                const cell = make('span', 'spot-cell', isWide || !value ? '' : series.texts[i]);
                cell.style.setProperty('--size', `${value ? 12 + 88 * value / highest : 0}%`);
                if (value / highest > 0.55) cell.style.color = 'var(--spot-stage)';
                cell.dataset.spotTip = `${series.full}, ${chart.labels[i].full}: ${series.texts[i]}`;
                heat.append(cell);
            });
        });
        return heat;
    }

    // ---------- charts on a canvas ----------

    function formatTick(value, unit, isExact) {
        if (unit === 'g') return value >= 1000 ? `${+(value / 1000).toFixed(1)} kg` : `${Math.round(value)} g`;
        const text = value.toLocaleString('en-US', { maximumFractionDigits: isExact && unit === 'h' && value < 10 ? 1 : 0 });
        return unit === '%' ? `${text}%` : unit ? `${text} ${unit}` : text;
    }

    /** Move a filament color away from the background if it is nearly the same: a black line on black shows nothing. */
    function keepVisible(hex, isDark) {
        const parts = [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16));
        const light = (0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]) / 255;
        if (isDark ? light > 0.25 : light < 0.85) return hex;
        const towards = isDark ? 255 : 0;
        return `#${parts.map(part => Math.round(part + (towards - part) * 0.35).toString(16).padStart(2, '0')).join('')}`;
    }

    /** Break a name into short lines, so it fits under its column. */
    function wrap(name) {
        const lines = [''];
        name.split(' ').forEach(word => {
            const line = `${lines[lines.length - 1]} ${word}`.trim();
            if (line.length <= 10 || !lines[lines.length - 1]) lines[lines.length - 1] = line;
            else lines.push(word);
        });
        return lines.slice(0, 3).map(line => line.length > 12 ? `${line.slice(0, 11)}…` : line);
    }

    /** Write the value on every column. */
    const valueLabels = {
        id: 'spotValues',
        afterDatasetsDraw(chart, _, options) {
            if (!options.texts) return;
            const { ctx } = chart;
            ctx.save();
            ctx.font = '700 12px ' + getComputedStyle(document.body).fontFamily;
            ctx.textAlign = 'center';
            ctx.fillStyle = options.color;
            chart.getDatasetMeta(0).data.forEach((bar, i) => {
                if (chart.data.datasets[0].data[i]) ctx.fillText(options.texts[i], bar.x, bar.y - 7);
            });
            ctx.restore();
        },
    };

    function drawCanvas(panel, chart, box) {
        const isColumns = chart.type === 'columns';
        const isSplit = chart.series.length > 1;
        const ink = css(box, '--spot-ink'), faint = css(box, '--spot-faint'), line = css(box, '--spot-track'), quiet = css(box, '--spot-quiet');
        const accent = css(box, '--accent'), accent2 = css(box, '--accent2'), stage = css(box, '--spot-stage');
        const isDark = document.documentElement.getAttribute('data-coreui-theme') === 'dark';
        const resolve = color => color && color.startsWith('var(') ? css(box, color.slice(4, -1)) : color;
        const hasLabels = isColumns && !isSplit && chart.labels.length <= MAX_VALUE_LABELS && box.clientWidth > 480;

        const isNames = NAMES.includes(panel.options.group_by);
        const canvas = make('canvas', '', makeTable(chart));
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', panel.kicker);
        box.append(canvas);
        const fade = (from, to) => ({ chart: { ctx, chartArea: area } }) => {
            if (!area) return from;
            const gradient = ctx.createLinearGradient(0, area.top, 0, area.bottom);
            gradient.addColorStop(0, from);
            gradient.addColorStop(1, to);
            return gradient;
        };

        const datasets = chart.series.map((series, s) => {
            const color = resolve(getFill(series, s, !isSplit)) || accent;
            const stroke = series.hex ? keepVisible(series.hex, isDark) : color;
            const common = { label: series.name, data: series.values, spotTexts: series.texts };
            if (isColumns) {
                // Only the column the heading talks about is lit
                const lit = isSplit ? color : ({ chart: c, dataIndex }) =>
                    chart.labels[dataIndex]?.is_rest ? quiet : chart.labels[dataIndex]?.hex || (dataIndex === chart.best || chart.best === null ? fade(accent2, accent)({ chart: c }) : `${accent}5c`);
                return { ...common, backgroundColor: lit, borderRadius: 7, maxBarThickness: 54, borderWidth: isSplit ? { top: 2 } : chart.labels.some(l => l.hex) ? 1 : 0, borderColor: isSplit ? stage : quiet, borderSkipped: false, minBarLength: 0 };
            }
            return {
                ...common, borderColor: stroke, borderWidth: isSplit && chart.type === 'area' ? 1.5 : 3, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: stroke, pointHitRadius: 12,
                spanGaps: true, borderCapStyle: 'round', borderJoinStyle: 'round',
                fill: chart.type === 'area' ? (s ? '-1' : 'origin') : false,
                backgroundColor: isSplit ? (series.is_rest ? color : `${stroke}b3`) : fade(`${accent}73`, `${accent}00`),
            };
        });

        const highest = Math.max(...chart.labels.map((_, i) => chart.series.reduce((sum, series) => sum + (series.values[i] || 0), 0)), 0);
        return new Chart(canvas, {
            type: isColumns ? 'bar' : 'line',
            data: { labels: chart.labels.map(label => isNames ? wrap(label.name) : label.name), datasets },
            plugins: [valueLabels],
            options: {
                maintainAspectRatio: false,
                animation: isStill ? false : { duration: 900, easing: 'easeOutQuart' },
                layout: { padding: { top: hasLabels ? 22 : 6 } },
                interaction: { mode: 'index', intersect: false },
                scales: {
                    x: { stacked: isColumns, grid: { display: false }, border: { color: quiet }, ticks: { color: faint, font: { weight: 600 }, maxRotation: 0, autoSkip: !isNames, autoSkipPadding: 14 } },
                    y: {
                        display: !hasLabels, stacked: isColumns || chart.type === 'area', beginAtZero: true, border: { display: false }, grid: { color: line },
                        ticks: { color: faint, maxTicksLimit: 5, precision: 0, callback: value => highest >= 1000 && chart.unit === 'g' && value ? `${value / 1000} kg` : formatTick(value, chart.unit) },
                    },
                },
                plugins: {
                    legend: { display: false },
                    spotValues: { texts: hasLabels ? chart.series[0].texts : null, color: ink },
                    tooltip: {
                        displayColors: isSplit, padding: 10, cornerRadius: 8, backgroundColor: 'rgba(20, 20, 26, .95)',
                        filter: item => !isSplit || item.raw > 0,
                        callbacks: {
                            title: items => items.length ? chart.labels[items[0].dataIndex].full : '',
                            label: item => `${item.dataset.label ? `${item.dataset.label}: ` : ''}${item.dataset.spotTexts[item.dataIndex]}`,
                        },
                    },
                },
            },
        });
    }

    /** The numbers behind a canvas, for screen readers. */
    function makeTable(chart) {
        const table = make('table');
        table.append(make('tr', '', make('th'), ...chart.series.map(series => make('th', '', series.name))));
        chart.labels.forEach((label, i) => table.append(make('tr', '', make('th', '', label.full), ...chart.series.map(series => make('td', '', series.texts[i])))));
        return table;
    }

    function makeLegend(chart) {
        if (chart.series.length < 2 || chart.type === 'heatmap') return null;
        const legend = make('div', 'spot-legend');
        chart.series.forEach((series, i) => {
            const total = series.values.reduce((sum, value) => sum + (value || 0), 0);
            // A percentage or a number of weeks can't be added up
            const isSum = !['%', 'weeks'].includes(chart.unit);
            legend.append(make('span', '', makeDot(series, getFill(series, i)), series.name, isSum ? make('b', '', formatTick(total, chart.unit, true)) : null));
        });
        return legend;
    }

    // ---------- one panel ----------

    /** Draw the chart itself. Only done once it is on the screen, so it is seen growing. */
    function drawChart(section, panel) {
        const stage = section.querySelector('.spot-chart');
        (section.spotCharts || []).forEach(chart => chart.destroy());
        section.spotCharts = [];
        stage.replaceChildren();
        if (panel.is_empty || !panel.chart.labels.length) {
            stage.append(make('p', 'spot-nothing', panel.chart.unit === 'weeks' ? 'This fills up after your first prints in this period.' : 'Nothing recorded for this yet.'));
            return;
        }
        [panel.chart, panel.also].filter(Boolean).forEach(chart => {
            const legend = makeLegend(chart);
            if (legend) stage.append(legend);
            if (!CANVAS_CHARTS.includes(chart.type)) {
                stage.append({ bars: drawBars, ring: drawRing, podium: drawPodium, heatmap: drawHeatmap }[chart.type](chart));
                return;
            }
            if (panel.also) {
                const title = make('div', 'spot-canvas-title', chart.title || panel.kicker.split(' by ')[0]);
                title.dataset.accent = chart.accent || panel.accent;
                stage.append(title);
            }
            const box = make('div', 'spot-canvas');
            box.dataset.accent = chart.accent || panel.accent;
            stage.append(box);
            section.spotCharts.push(drawCanvas(panel, chart, box));
        });
        requestAnimationFrame(() => requestAnimationFrame(() => stage.classList.add('spot-drawn')));
    }

    function drawPanel(section, panel, number) {
        section.dataset.accent = panel.accent;
        section.spotPanel = panel;
        const { hero } = panel;
        const kicker = make('div', 'spot-kicker', number ? make('b', '', String(number).padStart(2, '0')) : null, make('span', '', panel.kicker));
        const value = make('span', 'spot-number', formatNumber(hero.value, hero.decimals));
        const dates = hero.dates ? make('small', '', hero.dates) : null;
        const words = make('div', 'spot-words', kicker,
            make('h2', '', panel.title[0], make('span', 'spot-mark', panel.title[1]), panel.title[2]),
            panel.is_empty ? null : make('div', 'spot-hero', value, make('div', 'spot-unit', hero.unit, dates)),
            panel.pills.length ? make('div', 'spot-pills', ...panel.pills.map(([strong, text]) => make('span', '', make('b', '', strong), ` ${text}`))) : null,
            make('p', 'spot-note', panel.note));
        section.querySelector('[data-spot-body]').replaceChildren(make('div', 'spot-grid', words, make('div', 'spot-chart')));
    }

    const formatNumber = (value, decimals) => value.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

    function countUp(section) {
        const { value, decimals } = section.spotPanel.hero;
        const number = section.querySelector('.spot-number');
        if (!number || isStill || !value) return;
        const begin = performance.now();
        const step = now => {
            const part = Math.min(Math.max(now - begin, 0) / COUNT_UP_MS, 1);
            number.textContent = formatNumber(value * (1 - (1 - part) ** 3), decimals);
            if (part < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    }

    const panels = JSON.parse(document.getElementById('spot-panels').textContent);
    const sections = [...document.querySelectorAll('[data-spot]')];
    const watcher = new IntersectionObserver(entries => entries.forEach(({ target, isIntersecting }) => {
        if (!isIntersecting) return;
        watcher.unobserve(target);
        drawChart(target, target.spotPanel);
        countUp(target);
    }), { threshold: 0.2 });
    sections.forEach(section => {
        const place = Number(section.dataset.spot);
        drawPanel(section, panels[place], place + 1);
        watcher.observe(section);
    });

    // A canvas doesn't follow the theme by itself
    new MutationObserver(() => document.querySelectorAll('.spot').forEach(section => {
        if (section.spotCharts?.length) drawChart(section, section.spotPanel);
    })).observe(document.documentElement, { attributes: true, attributeFilter: ['data-coreui-theme'] });

    // ---------- tips ----------

    const tip = make('div', 'spot-tip');
    tip.hidden = true;
    document.body.append(tip);
    document.addEventListener('pointerover', event => {
        const mark = event.target.closest?.('[data-spot-tip]');
        tip.hidden = !mark;
        if (!mark) return;
        tip.textContent = mark.dataset.spotTip;
        const { left, top, width } = mark.getBoundingClientRect();
        const isRing = mark.tagName === 'path';
        tip.style.left = `${Math.min(Math.max(isRing ? event.clientX : left + width / 2, 90), innerWidth - 90)}px`;
        tip.style.top = `${isRing ? event.clientY : top}px`;
    });
    addEventListener('scroll', () => { tip.hidden = true; }, { passive: true });

    // ---------- the dialog ----------

    const dialog = document.getElementById('spot-dialog');
    if (!dialog) return;
    const form = document.getElementById('spot-form');
    const preview = document.getElementById('spot-preview');
    const error = document.getElementById('spot-error');
    const save = document.getElementById('spot-save');
    const starters = JSON.parse(document.getElementById('spot-starter-options').textContent);
    let request = 0;
    let timer = 0;

    function showError(message) {
        error.textContent = message;
        error.hidden = !message;
    }

    /** Ask the server for this chart, and for what can be chosen next to it. */
    async function update(options) {
        const current = ++request;
        clearTimeout(timer);
        preview.classList.add('spot-waiting');
        try {
            const response = await fetch(`${form.dataset.preview}?${new URLSearchParams(options)}`);
            if (!response.ok || response.redirected) throw new Error(response.status);
            const data = await response.json();
            if (current !== request) return; // a newer choice is on its way
            showError('');
            fillFields(data);
            drawPanel(preview, data.panel);
            drawChart(preview, data.panel);
            save.disabled = false;
        } catch {
            if (current === request) showError('Could not load the chart. Check your connection, or log in again.');
        } finally {
            if (current === request) preview.classList.remove('spot-waiting');
        }
    }

    function fillFields({ options, choices, panel }) {
        for (const [name, possible] of Object.entries(choices)) {
            const select = form.elements[name];
            select.replaceChildren(...Object.entries(possible).map(([value, label]) => new Option(label, value, false, value === options[name])));
            select.closest('label').hidden = select.options.length < 2;
        }
        if (!form.elements.title.value) form.elements.title.placeholder = panel.title.join('');
    }

    const readFields = () => Object.fromEntries([...new FormData(form)].filter(([name]) => name !== 'csrfmiddlewaretoken'));

    function open(options, title, action, isNew) {
        form.action = action;
        form.elements.title.value = title;
        document.getElementById('spot-dialog-title').textContent = isNew ? 'Add Chart' : 'Edit Chart';
        document.getElementById('spot-starters').hidden = !isNew;
        save.textContent = isNew ? 'Add to page' : 'Save';
        save.disabled = true;
        preview.querySelector('[data-spot-body]').replaceChildren();
        showError('');
        // Chart.js needs to know how wide it can be, so wait until the dialog is there
        dialog.addEventListener('shown.coreui.modal', () => update({ ...options, title }), { once: true });
        coreui.Modal.getOrCreateInstance(dialog).show();
    }

    document.addEventListener('click', event => {
        const edit = event.target.closest('[data-spot-edit]');
        if (edit) {
            const section = edit.closest('[data-spot]');
            open(section.spotPanel.options, section.dataset.spotTitle, edit.dataset.spotEdit, false);
        } else if (event.target.closest('[data-spot-new]')) {
            open({}, '', form.dataset.add, true);
        }
    });
    document.querySelectorAll('#spot-starters button').forEach((button, i) => button.addEventListener('click', () => {
        form.elements.title.value = '';
        update(starters[i]);
    }));
    form.addEventListener('change', event => {
        if (event.target.name !== 'title') update(readFields());
    });
    form.elements.title.addEventListener('input', () => {
        clearTimeout(timer);
        timer = setTimeout(() => update(readFields()), PREVIEW_DELAY_MS);
    });
})();
