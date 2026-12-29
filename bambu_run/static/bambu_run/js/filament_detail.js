// Filament Detail Chart — Usage History
// Depends on: chart.js, chartjs-plugin-annotation
// Config injected by template: FILAMENT_USAGE_API_URL

let usageChart = null;

// Register annotation plugin once it's available
if (typeof ChartAnnotation !== 'undefined') {
    Chart.register(ChartAnnotation);
}

// ── Time-select population ──────────────────────────────────────────────────

const startTimeSelect = document.getElementById('filamentStartTime');
const endTimeSelect   = document.getElementById('filamentEndTime');
if (startTimeSelect && endTimeSelect) {
    for (let h = 0; h < 24; h++) {
        for (let m = 0; m < 60; m += 30) {
            const t = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
            startTimeSelect.add(new Option(t, t));
            endTimeSelect.add(new Option(t, t));
        }
    }
    // End-time gets one extra option so the last minute of the day is reachable
    endTimeSelect.add(new Option('23:59', '23:59'));
    startTimeSelect.value = '00:00';
    endTimeSelect.value   = '23:59';
}

// ── Default date inputs (last 24 h) ────────────────────────────────────────

(function setDefaultDates() {
    const now       = new Date();
    const yesterday = new Date(now.getTime() - 24 * 60 * 60 * 1000);
    const sd = document.getElementById('filamentStartDate');
    const ed = document.getElementById('filamentEndDate');
    if (sd) sd.value = yesterday.toISOString().split('T')[0];
    if (ed) ed.value = now.toISOString().split('T')[0];
}());

// ── Full-day checkbox ───────────────────────────────────────────────────────

const fullDayCheckbox = document.getElementById('filamentFullDayCheckbox');
if (fullDayCheckbox) {
    fullDayCheckbox.addEventListener('change', function () {
        const isFullDay = this.checked;
        if (startTimeSelect) startTimeSelect.disabled = isFullDay;
        if (endTimeSelect)   endTimeSelect.disabled   = isFullDay;
    });
}

// ── Helpers ─────────────────────────────────────────────────────────────────

const HOUR = 60 * 60 * 1000, DAY = 24 * HOUR;
const TICK_STEPS = [HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 3 * DAY, 7 * DAY, 14 * DAY, 30 * DAY, 90 * DAY];
const MAX_TICKS = 12;
const MAX_SEPARATOR_DAYS = 7;

/**
 * The server sends "YYYY-MM-DD HH:MM" in the time zone of the printer. Read and write it as if it were UTC, so the
 * chart shows exactly that, whatever the time zone of the browser.
 */
const toTime = text => Date.parse(text.replace(' ', 'T') + 'Z');

function formatTime(time, options) {
    return new Date(time).toLocaleString('en-US', {timeZone: 'UTC', ...options});
}
const formatDay   = time => formatTime(time, {month: 'short', day: 'numeric'});
const formatClock = time => formatTime(time, {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});

/** A dotted line with the date at each midnight. Longer periods have dates on the axis instead. */
function buildFilamentDateSeparators(first, last) {
    const annotations = {};
    if (last - first > MAX_SEPARATOR_DAYS * DAY) return annotations;
    for (let day = Math.floor(first / DAY) * DAY + DAY; day <= last; day += DAY) {
        annotations['dateSep_' + day] = {
            type:        'line',
            scaleID:     'x',
            value:       day,
            borderColor: 'rgba(128, 128, 128, 0.45)',
            borderWidth: 1,
            borderDash:  [4, 4],
            drawTime:    'beforeDatasetsDraw',
            label: {
                display:         true,
                content:         formatDay(day),
                position:        'end',
                backgroundColor: 'rgba(100, 100, 100, 0.65)',
                color:           '#fff',
                font:            { size: 9 },
                padding:         { x: 4, y: 2 }
            }
        };
    }
    return annotations;
}

/** An x axis that is to scale: the points are only the moments when the percentage changed. */
function filamentXAxis(first, last, tickColor, gridColor) {
    const step = TICK_STEPS.find(size => (last - first) / size <= MAX_TICKS) || 365 * DAY;
    return {
        type: 'linear',
        min:  first,
        max:  last,
        // Ticks on whole hours or days, not counted from the first reading
        afterBuildTicks: axis => {
            axis.ticks = [];
            for (let time = Math.ceil(first / step) * step; time <= last; time += step) axis.ticks.push({value: time});
        },
        ticks: {
            color:       tickColor,
            maxRotation: 45,
            callback:    time => {
                if (step >= DAY) return formatDay(time);
                return last - first <= DAY ? formatClock(time) : `${formatDay(time)} ${formatClock(time)}`;
            }
        },
        grid: { color: gridColor }
    };
}

// ── Chart fetch / render ────────────────────────────────────────────────────

/**
 * Fetch and render the usage chart.
 *
 * @param {boolean} sendDates  When false (initial load / reset), no date params
 *                             are sent so the backend can apply its default
 *                             "last 24h or fallback to last available" logic.
 *                             When true (explicit Refresh), the current input
 *                             values are sent as-is.
 */
let latestRequest = 0;

async function fetchFilamentUsageData(sendDates = true) {
    const request = ++latestRequest;
    const dateRangeSpan = document.getElementById('filamentDateRange');
    if (dateRangeSpan) dateRangeSpan.textContent = '(Loading…)';
    const startDate = document.getElementById('filamentStartDate').value;
    const endDate   = document.getElementById('filamentEndDate').value;
    const isFullDay = fullDayCheckbox ? fullDayCheckbox.checked : true;
    const startTime = isFullDay ? '00:00' : (startTimeSelect ? startTimeSelect.value : '00:00');
    const endTime   = isFullDay ? '23:59' : (endTimeSelect   ? endTimeSelect.value   : '23:59');

    const params = new URLSearchParams();
    if (sendDates) {
        if (startDate) params.append('start_date', startDate);
        if (endDate)   params.append('end_date',   endDate);
        if (startTime) params.append('start_time', startTime);
        if (endTime)   params.append('end_time',   endTime);
    }

    try {
        const response = await fetch(FILAMENT_USAGE_API_URL + '?' + params.toString());
        const data     = await response.json();
        if (request !== latestRequest) return;  // a newer one is on its way
        if (!response.ok) throw new Error(data.error);

        // If the backend used the fallback window, sync the date inputs so the
        // user can see and extend the range from that starting point.
        if (data.fallback_used && data.timestamps && data.timestamps.length > 0) {
            const firstDate = data.timestamps[0].split(' ')[0];
            const lastDate  = data.timestamps[data.timestamps.length - 1].split(' ')[0];
            const sd = document.getElementById('filamentStartDate');
            const ed = document.getElementById('filamentEndDate');
            if (sd) sd.value = firstDate;
            if (ed) ed.value = lastDate;
        }

        // Update date-range label
        if (dateRangeSpan) {
            if (data.fallback_used) {
                dateRangeSpan.textContent = '(Last available data — 24h window)';
            } else if (startDate && endDate && sendDates) {
                dateRangeSpan.textContent = `(${startDate} to ${endDate})`;
            } else {
                dateRangeSpan.textContent = '(Last 24 Hours)';
            }
        }

        const isDarkMode  = document.documentElement.getAttribute('data-coreui-theme') === 'dark';
        const tickColor   = isDarkMode ? 'rgba(255,255,255,0.8)' : 'rgba(0,0,0,0.8)';
        const gridColor   = isDarkMode ? 'rgba(255,255,255,0.1)' : 'rgba(0,0,0,0.1)';
        const points = data.timestamps.map((text, i) => ({x: toTime(text), y: data.remaining[i]}));
        const now    = Date.now();
        const first  = points.length ? points[0].x : now - DAY;
        const last   = points.length ? Math.max(points[points.length - 1].x, first + HOUR) : now;
        const sepAnnotations = buildFilamentDateSeparators(first, last);
        const xAxis  = filamentXAxis(first, last, tickColor, gridColor);

        if (usageChart) {
            usageChart.data.datasets[0].data                  = points;
            usageChart.options.plugins.annotation.annotations = sepAnnotations;
            usageChart.options.scales.x                       = xAxis;
            usageChart.update();
        } else {
            const ctx = document.getElementById('usageChart').getContext('2d');
            usageChart = new Chart(ctx, {
                type: 'line',
                data: {
                    datasets: [{
                        label:           'Remaining %',
                        data:            points,
                        borderColor:     'rgb(75, 192, 192)',
                        backgroundColor: 'rgba(75, 192, 192, 0.1)',
                        stepped:         true,
                        fill:            true,
                        pointRadius:     0,
                        pointHoverRadius: 3,
                        borderWidth:     2
                    }]
                },
                options: {
                    responsive:          true,
                    maintainAspectRatio: false,
                    interaction:         { mode: 'index', intersect: false },
                    plugins: {
                        annotation: { annotations: sepAnnotations },
                        legend: {
                            position: 'top',
                            labels:   { color: tickColor }
                        },
                        tooltip: {
                            callbacks: {
                                title: items => items.length ? `${formatDay(items[0].parsed.x)} ${formatClock(items[0].parsed.x)}` : '',
                                label: function (ctx) {
                                    return 'Remaining: ' + ctx.parsed.y + '%';
                                }
                            }
                        }
                    },
                    scales: {
                        x: xAxis,
                        y: {
                            beginAtZero: true,
                            max: 100,
                            ticks: {
                                color:    tickColor,
                                callback: function (v) { return v + '%'; }
                            },
                            grid: { color: gridColor }
                        }
                    }
                }
            });
        }
    } catch (error) {
        console.error('Error fetching filament usage data:', error);
        if (dateRangeSpan && request === latestRequest) dateRangeSpan.textContent = '(Could not load, try Refresh)';
    }
}

// ── Event listeners ─────────────────────────────────────────────────────────

const refreshBtn = document.getElementById('refreshFilamentChart');
const resetBtn   = document.getElementById('resetFilamentChart');

if (refreshBtn) {
    // Refresh: honour whatever the user has typed in the date inputs
    refreshBtn.addEventListener('click', function () { fetchFilamentUsageData(true); });
}

if (resetBtn) {
    resetBtn.addEventListener('click', function () {
        // Reset inputs to "last 24 hours" defaults, then let the backend
        // decide (fallback if no recent data).
        const now       = new Date();
        const yesterday = new Date(now.getTime() - 24 * 60 * 60 * 1000);
        const sd = document.getElementById('filamentStartDate');
        const ed = document.getElementById('filamentEndDate');
        if (sd) sd.value = yesterday.toISOString().split('T')[0];
        if (ed) ed.value = now.toISOString().split('T')[0];
        if (fullDayCheckbox) fullDayCheckbox.checked = true;
        if (startTimeSelect) startTimeSelect.disabled = true;
        if (endTimeSelect)   endTimeSelect.disabled   = true;
        fetchFilamentUsageData(false);
    });
}

// ── Initial load — no dates so backend fallback can fire ───────────────────

fetchFilamentUsageData(false);
