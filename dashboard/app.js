/**
 * Store Intelligence Dashboard — App Logic
 * 
 * Fetches data from API endpoints every 5 seconds and updates the dashboard.
 * Handles store selection, health monitoring, and animated transitions.
 */

// ============================================
// Configuration
// ============================================

const API_BASE = window.location.origin;
const REFRESH_INTERVAL_MS = 5000;

let currentStoreId = null;
let previousMetrics = {};
let refreshTimer = null;

// ============================================
// Initialization
// ============================================

document.addEventListener('DOMContentLoaded', () => {
    initStoreSelector();
    checkHealth();
    startAutoRefresh();
});

async function initStoreSelector() {
    const select = document.getElementById('store-select');

    try {
        // Try to get store list from health endpoint
        const resp = await fetch(`${API_BASE}/health`);
        const health = await resp.json();

        const storeIds = (health.stores || []).map(s => s.store_id);

        if (storeIds.length > 0) {
            select.innerHTML = storeIds.map(id =>
                `<option value="${id}">${id}</option>`
            ).join('');
            currentStoreId = storeIds[0];
        } else {
            // Default stores if none found
            const defaultStores = [
                'STORE_BLR_001', 'STORE_BLR_002', 'STORE_MUM_001',
                'STORE_MUM_002', 'STORE_DEL_001'
            ];
            select.innerHTML = defaultStores.map(id =>
                `<option value="${id}">${id}</option>`
            ).join('');
            currentStoreId = defaultStores[0];
        }

        select.addEventListener('change', (e) => {
            currentStoreId = e.target.value;
            refreshAll();
        });

        // Initial data load
        refreshAll();
    } catch (err) {
        console.error('Failed to initialize store selector:', err);
        select.innerHTML = '<option value="STORE_BLR_002">STORE_BLR_002</option>';
        currentStoreId = 'STORE_BLR_002';
        refreshAll();
    }
}

// ============================================
// Auto-Refresh
// ============================================

function startAutoRefresh() {
    if (refreshTimer) clearInterval(refreshTimer);
    refreshTimer = setInterval(refreshAll, REFRESH_INTERVAL_MS);
}

async function refreshAll() {
    if (!currentStoreId) return;

    try {
        await Promise.all([
            refreshMetrics(),
            refreshFunnel(),
            refreshHeatmap(),
            refreshAnomalies(),
            checkHealth(),
        ]);

        document.getElementById('last-updated').textContent =
            `Last updated: ${new Date().toLocaleTimeString()}`;

        // Show live status
        const badge = document.getElementById('status-badge');
        badge.textContent = '● LIVE';
        badge.classList.remove('disconnected');
    } catch (err) {
        console.error('Refresh failed:', err);
        const badge = document.getElementById('status-badge');
        badge.textContent = '● DISCONNECTED';
        badge.classList.add('disconnected');
    }
}

// ============================================
// Metrics
// ============================================

async function refreshMetrics() {
    try {
        const resp = await fetch(`${API_BASE}/stores/${currentStoreId}/metrics`);
        const data = await resp.json();

        updateMetricValue('metric-visitors', data.unique_visitors, formatNumber);
        updateMetricValue('metric-conversion', data.conversion_rate, formatPercent);
        updateMetricValue('metric-queue', data.current_queue_depth, formatNumber);
        updateMetricValue('metric-abandonment', data.abandonment_rate, formatPercent);
        updateMetricValue('metric-basket', data.avg_basket_value, v => `₹${formatNumber(v)}`);

        // Update dwell times
        renderDwellTimes(data.avg_dwell_per_zone || []);

        previousMetrics = data;
    } catch (err) {
        console.error('Metrics fetch failed:', err);
    }
}

function updateMetricValue(elementId, value, formatter) {
    const el = document.getElementById(elementId);
    const newText = formatter(value);

    if (el.textContent !== newText) {
        el.textContent = newText;
        el.classList.add('updated');
        setTimeout(() => el.classList.remove('updated'), 600);
    }
}

// ============================================
// Funnel
// ============================================

async function refreshFunnel() {
    try {
        const resp = await fetch(`${API_BASE}/stores/${currentStoreId}/funnel`);
        const data = await resp.json();

        const container = document.getElementById('funnel-container');
        const stages = data.stages || [];
        const maxCount = Math.max(...stages.map(s => s.count), 1);

        const rateEl = document.getElementById('funnel-rate');
        rateEl.textContent = formatPercent(data.overall_conversion_rate);

        if (stages.length === 0) {
            container.innerHTML = '<div class="funnel-placeholder">No funnel data available</div>';
            return;
        }

        container.innerHTML = stages.map((stage, i) => {
            const pct = (stage.count / maxCount) * 100;
            return `
                <div class="funnel-stage">
                    <span class="funnel-label">${stage.stage}</span>
                    <div class="funnel-bar-wrapper">
                        <div class="funnel-bar-bg">
                            <div class="funnel-bar stage-${i}" style="width: ${Math.max(pct, 2)}%">
                                ${pct > 15 ? `<span class="funnel-bar-value">${stage.count}</span>` : ''}
                            </div>
                        </div>
                    </div>
                    <div class="funnel-stats">
                        <span class="funnel-count">${formatNumber(stage.count)}</span>
                        ${i > 0 ? `<span class="funnel-dropoff">-${stage.drop_off_percent.toFixed(1)}%</span>` : ''}
                    </div>
                </div>
            `;
        }).join('');
    } catch (err) {
        console.error('Funnel fetch failed:', err);
    }
}

// ============================================
// Heatmap
// ============================================

async function refreshHeatmap() {
    try {
        const resp = await fetch(`${API_BASE}/stores/${currentStoreId}/heatmap`);
        const data = await resp.json();

        const container = document.getElementById('heatmap-container');
        const zones = data.zones || [];

        if (zones.length === 0) {
            container.innerHTML = '<div class="heatmap-placeholder">No zone data available</div>';
            return;
        }

        container.innerHTML = zones.map(zone => {
            const hue = getHeatmapHue(zone.normalized_score);
            const bg = `hsla(${hue}, 70%, 50%, 0.15)`;
            const color = `hsl(${hue}, 70%, 65%)`;

            return `
                <div class="heatmap-cell" style="background: ${bg}; border: 1px solid ${bg};">
                    ${zone.low_confidence ? '<span class="heatmap-low-confidence">LOW DATA</span>' : ''}
                    <div class="heatmap-zone-name">${zone.zone_name || zone.zone_id}</div>
                    <div class="heatmap-score" style="color: ${color}">${zone.normalized_score.toFixed(0)}</div>
                    <div class="heatmap-details">
                        ${formatNumber(zone.visit_count)} visits<br>
                        ${formatDuration(zone.avg_dwell_ms)} avg
                    </div>
                </div>
            `;
        }).join('');
    } catch (err) {
        console.error('Heatmap fetch failed:', err);
    }
}

function getHeatmapHue(score) {
    // 0 = blue (cold), 50 = yellow, 100 = red (hot)
    if (score <= 50) {
        return 240 - (score / 50) * (240 - 60); // blue → yellow
    } else {
        return 60 - ((score - 50) / 50) * 60; // yellow → red
    }
}

// ============================================
// Anomalies
// ============================================

async function refreshAnomalies() {
    try {
        const resp = await fetch(`${API_BASE}/stores/${currentStoreId}/anomalies`);
        const data = await resp.json();

        const list = document.getElementById('anomalies-list');
        const countEl = document.getElementById('anomaly-count');
        const anomalies = data.anomalies || [];

        countEl.textContent = anomalies.length;
        countEl.className = `anomaly-count${anomalies.length === 0 ? ' zero' : ''}`;

        if (anomalies.length === 0) {
            list.innerHTML = `
                <div class="no-anomalies">
                    <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" opacity="0.4">
                        <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/>
                        <polyline points="22 4 12 14.01 9 11.01"/>
                    </svg>
                    <p>No anomalies detected</p>
                </div>
            `;
            return;
        }

        list.innerHTML = anomalies.map(a => {
            const sev = a.severity.toLowerCase();
            return `
                <div class="anomaly-item ${sev}">
                    <span class="anomaly-severity ${sev}">${a.severity}</span>
                    <div class="anomaly-body">
                        <div class="anomaly-description">${a.description}</div>
                        <div class="anomaly-action">→ ${a.suggested_action}</div>
                    </div>
                </div>
            `;
        }).join('');
    } catch (err) {
        console.error('Anomalies fetch failed:', err);
    }
}

// ============================================
// Dwell Times
// ============================================

function renderDwellTimes(zones) {
    const container = document.getElementById('dwell-container');

    if (!zones || zones.length === 0) {
        container.innerHTML = '<div class="dwell-placeholder">No dwell data available</div>';
        return;
    }

    const maxDwell = Math.max(...zones.map(z => z.avg_dwell_ms), 1);

    container.innerHTML = zones.map((zone, i) => {
        const pct = (zone.avg_dwell_ms / maxDwell) * 100;
        return `
            <div class="dwell-row" style="animation-delay: ${i * 0.05}s">
                <span class="dwell-zone">${zone.zone_id}</span>
                <div class="dwell-bar-wrapper">
                    <div class="dwell-bar" style="width: ${Math.max(pct, 2)}%"></div>
                </div>
                <span class="dwell-value">${formatDuration(zone.avg_dwell_ms)}</span>
            </div>
        `;
    }).join('');
}

// ============================================
// Health Check
// ============================================

async function checkHealth() {
    try {
        const resp = await fetch(`${API_BASE}/health`);
        const data = await resp.json();

        const dot = document.querySelector('.health-dot');
        const text = document.getElementById('health-text');

        dot.className = 'health-dot';
        if (data.status === 'degraded') {
            dot.classList.add('degraded');
            text.textContent = 'Degraded';
        } else if (data.status === 'unhealthy') {
            dot.classList.add('unhealthy');
            text.textContent = 'Unhealthy';
        } else {
            text.textContent = 'Healthy';
        }

        // Update store selector if we got new stores
        if (data.stores && data.stores.length > 0) {
            const select = document.getElementById('store-select');
            const currentOptions = Array.from(select.options).map(o => o.value);
            const newStores = data.stores.map(s => s.store_id);

            const hasNew = newStores.some(s => !currentOptions.includes(s));
            if (hasNew) {
                const currentVal = select.value;
                select.innerHTML = newStores.map(id =>
                    `<option value="${id}"${id === currentVal ? ' selected' : ''}>${id}</option>`
                ).join('');
            }
        }
    } catch (err) {
        const dot = document.querySelector('.health-dot');
        const text = document.getElementById('health-text');
        dot.className = 'health-dot unhealthy';
        text.textContent = 'Unreachable';
    }
}

// ============================================
// Formatters
// ============================================

function formatNumber(n) {
    if (n === null || n === undefined || isNaN(n)) return '0';
    if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M';
    if (n >= 1000) return (n / 1000).toFixed(1) + 'K';
    return Math.round(n).toLocaleString();
}

function formatPercent(n) {
    if (n === null || n === undefined || isNaN(n)) return '0%';
    return (n * 100).toFixed(1) + '%';
}

function formatDuration(ms) {
    if (!ms || ms <= 0) return '0s';
    if (ms < 1000) return ms + 'ms';
    const seconds = ms / 1000;
    if (seconds < 60) return seconds.toFixed(0) + 's';
    const minutes = Math.floor(seconds / 60);
    const secs = Math.round(seconds % 60);
    return `${minutes}m ${secs}s`;
}
