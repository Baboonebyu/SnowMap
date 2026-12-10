let observationDate = '2026-10-31';
let latestAvailableDate = null;
const dateSelect = document.querySelector('#date-select');
const calendarPopover = document.querySelector('#date-calendar');
const calendarDays = document.querySelector('#calendar-days');
const calendarMonthPicker = document.querySelector('#calendar-month-picker');
const calendarYearSelect = document.querySelector('#calendar-year');
const calendarMonthOptions = document.querySelector('#calendar-month-options');
let availableDates = [];
let timelinePlaying = false;
let timelineRunId = 0;
let timelineStartDate = '';
let timelineEndDate = '';
let calendarTarget = 'observation';
let calendarMonth = null;
let calendarReturnFocus = dateSelect;
const refreshButton = document.querySelector('#refresh-data');
const tooltip = document.querySelector('#map-tooltip');
const mapCanvas = document.querySelector('#map-canvas');
const mapElement = document.querySelector('#google-map');
const stationToggle = document.querySelector('#station-toggle');
const snowToggle = document.querySelector('#snow-toggle');
const paletteSelect = document.querySelector('#color-palette-select');
const timelineSlider = document.querySelector('#timeline-slider');
const timelinePlayButton = document.querySelector('#timeline-play');
const timelineStatus = document.querySelector('#timeline-status');
const timelineDateLabel = document.querySelector('#timeline-date');
const timelineStartSelect = document.querySelector('#timeline-start');
const timelineEndSelect = document.querySelector('#timeline-end');
const sharedParams = new URLSearchParams(window.location.search);
const sharedMetric = ['depth', 'swe'].includes(sharedParams.get('metric')) ? sharedParams.get('metric') : 'depth';
const sharedUnit = ['in', 'mm'].includes(sharedParams.get('unit')) ? sharedParams.get('unit') : 'in';
const sharedLat = Number(sharedParams.get('lat'));
const sharedLng = Number(sharedParams.get('lng'));
const sharedZoom = Number(sharedParams.get('zoom'));
const sharedPalette = sharedParams.get('palette');
const initialMapView = {
  center: Number.isFinite(sharedLat) && Number.isFinite(sharedLng) && sharedParams.has('lat') && sharedParams.has('lng')
    ? { lat: sharedLat, lng: sharedLng } : { lat: 39.4, lng: -111.6 },
  zoom: Number.isFinite(sharedZoom) && sharedParams.has('zoom') ? Math.min(15, Math.max(4, sharedZoom)) : 5.8
};
const colorSchemes = {
  classic: ['#f4f9fd', '#e3f1f9', '#cee5f3', '#b4d7eb', '#95c5e2', '#73aed2', '#5497c0', '#3c7faa', '#2d6891', '#24527a', '#193e60'],
  arctic: ['#f4fcff', '#dcf5fb', '#bceaf3', '#92d7e8', '#65bfdc', '#3ca3cc', '#2887b5', '#246a99', '#22527d', '#1c3e62', '#132b49'],
  spectrum: ['#f7fbff', '#e0eff8', '#c4e0ef', '#9ccbe1', '#70b2cf', '#4d98b3', '#438b82', '#73a65b', '#b5b547', '#e2a83b', '#c9692f'],
  warm: ['#fffdf5', '#fff4c2', '#ffe38a', '#ffca61', '#ffab48', '#f8873c', '#e96736', '#ce4838', '#ad303d', '#84243e', '#581d3b']
};
const metricRangesMm = { depth: 2400, swe: 950 };
let metric = sharedMetric;
let unit = sharedUnit;
let colorScheme = Object.hasOwn(colorSchemes, sharedPalette) ? sharedPalette : 'classic';
let stations = [];
let dailySummary = { cellCount: 0, sweCount: 0, depthCount: 0, medianSwe: 0, medianDepth: 0 };
let rasterImage = null;
let rasterBounds = null;
let rasterObjectUrl = null;
let rasterRequestId = 0;
let cellRequestId = 0;
let dataRequestId = 0;
let googleMap = null;
let snowOverlay = null;

function humanDate(iso) {
  return new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', {
    month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC'
  });
}

function initializeGoogleMap() {
  const apiKey = window.GOOGLE_MAPS_API_KEY;
  if (!apiKey) throw new Error('Configure the Google Maps browser key for this site.');
  window.initSnowMap = () => {
    googleMap = new google.maps.Map(document.querySelector('#google-map'), {
      center: initialMapView.center, zoom: initialMapView.zoom,
      mapTypeControl: true, streetViewControl: false, fullscreenControl: false,
      zoomControl: false, clickableIcons: false, gestureHandling: 'greedy',
      restriction: {
        // Utah's bounding box plus roughly 100 miles on each side.
        latLngBounds: { north: 43.5, south: 35.5, west: -116, east: -107.1 },
        // Let the viewport zoom out far enough to show Utah while keeping panning near the region.
        strictBounds: false
      }
    });
    snowOverlay = new google.maps.OverlayView();
    snowOverlay.onAdd = function () {
      this.canvas = document.createElement('canvas');
      this.canvas.style.cssText = 'position:absolute;pointer-events:none';
      this.getPanes().overlayLayer.appendChild(this.canvas);
    };
    snowOverlay.draw = function () { drawSnowOverlay(this); };
    snowOverlay.onRemove = function () { this.canvas.remove(); };
    snowOverlay.setMap(googleMap);
    const redrawOverlay = () => requestAnimationFrame(() => {
      if (snowOverlay) drawSnowOverlay(snowOverlay);
    });
    const resizeMapAndRedraw = () => {
      const center = googleMap.getCenter();
      google.maps.event.trigger(googleMap, 'resize');
      if (center) googleMap.setCenter(center);
      redrawOverlay();
    };
    new ResizeObserver(resizeMapAndRedraw).observe(mapElement);
    document.addEventListener('fullscreenchange', () => {
      requestAnimationFrame(() => {
        resizeMapAndRedraw();
        setTimeout(resizeMapAndRedraw, 150);
        setTimeout(resizeMapAndRedraw, 400);
      });
    });
    window.addEventListener('resize', redrawOverlay);
    googleMap.addListener('click', event => {
      const projection = snowOverlay.getProjection();
      if (!projection) return;
      const clicked = projection.fromLatLngToContainerPixel(event.latLng);
      const station = stationToggle.checked && stations.find(item => {
        const point = projection.fromLatLngToContainerPixel({ lat: item.lat, lng: item.lon });
        return Math.hypot(point.x - clicked.x, point.y - clicked.y) < 10;
      });
      const box = mapElement.getBoundingClientRect();
      const position = { clientX: box.left + clicked.x, clientY: box.top + clicked.y };
      if (!station) {
        if (!snowToggle.checked) return hideTooltip();
        const lat = event.latLng.lat(), lon = event.latLng.lng();
        const selectedDate = observationDate;
        const selectedMetric = metric;
        const selectedUnit = unit;
        const requestId = ++cellRequestId;
        fetch(`/api/cell?date=${encodeURIComponent(selectedDate)}&metric=${selectedMetric}&lat=${lat}&lng=${lon}`)
          .then(async response => {
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Cell value could not be loaded.');
            if (requestId !== cellRequestId) return;
            const displayedValue = selectedUnit === 'in' ? data.value / 25.4 : data.value;
            const metricName = selectedMetric === 'swe' ? 'SWE' : 'Snow depth';
            showTooltip(position, `SNODAS ${data.lon.toFixed(3)} lon, ${data.lat.toFixed(3)} lat`,
              `${metricName}: ${Number(displayedValue.toFixed(1)).toLocaleString()} ${selectedUnit}`);
          })
          .catch(error => {
            if (requestId === cellRequestId) {
              showTooltip(position, 'SNODAS', error.message);
            }
          });
        return;
      }
      const stationValueMm = metric === 'swe' ? station.sweMm : station.depthMm;
      const stationValue = stationValueMm == null ? null : (unit === 'in' ? stationValueMm / 25.4 : stationValueMm);
      const formattedValue = Number.isFinite(stationValue) ? stationValue.toFixed(1) : 'No data';
      const metricName = metric === 'swe' ? 'SWE' : 'Snow depth';
      const elevation = Number.isFinite(station.elevationFt)
        ? `${Math.round(station.elevationFt).toLocaleString()} ft`
        : 'Unknown';
      showTooltip({ clientX: box.left + clicked.x, clientY: box.top + clicked.y }, station.name,
        `Elevation: ${elevation}<br>${formattedValue}${formattedValue === 'No data' ? '' : ` ${unit}`} ${metricName} · SNOTEL observation`);
    });
    googleMap.addListener('idle', () => {
      hideTooltip();
      redrawOverlay();
    });
    document.querySelector('#summary-copy').textContent = 'Click a snow cell or station for details; drag to pan.';
  };
  const script = document.createElement('script');
  script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(apiKey)}&callback=initSnowMap&v=weekly`;
  script.async = true; script.defer = true;
  script.onerror = () => { document.querySelector('#summary-copy').textContent = 'Google Maps could not load. Check the demo key and internet connection.'; };
  document.head.appendChild(script);
}

function drawSnowOverlay(overlay) {
  const canvas = overlay.canvas;
  const mapRect = mapElement.getBoundingClientRect();
  const width = Math.max(1, Math.round(mapRect.width));
  const height = Math.max(1, Math.round(mapRect.height));
  const ratio = window.devicePixelRatio || 1;
  if (canvas.width !== width * ratio || canvas.height !== height * ratio) {
    canvas.width = width * ratio; canvas.height = height * ratio;
    canvas.style.width = `${width}px`; canvas.style.height = `${height}px`;
  }
  const context = canvas.getContext('2d');
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  const projection = overlay.getProjection();
  if (!projection) return;
  const topLeft = projection.fromContainerPixelToLatLng(new google.maps.Point(0, 0));
  const paneOrigin = projection.fromLatLngToDivPixel(topLeft);
  canvas.style.left = `${paneOrigin.x}px`;
  canvas.style.top = `${paneOrigin.y}px`;
  const pixel = (lon, lat) => projection.fromLatLngToContainerPixel({ lat, lng: lon });

  const inverse = (x, y) => ({ lng: (x - 120) / 58 - 117.2, lat: 42.8 - (y - 20) / 75 });

  // Keep the SNODAS raster cells inside Utah even when the map is panned or zoomed.
  context.save();
  context.beginPath();
  const utah = (window.stateMapPaths || []).find(state => state.code === '49');
  if (utah) utah.paths.forEach(ring => {
    ring.forEach(([x, y], i) => {
      const point = pixel(inverse(x, y).lng, inverse(x, y).lat);
      if (i === 0) context.moveTo(point.x, point.y); else context.lineTo(point.x, point.y);
    });
    context.closePath();
  });
  if (utah) context.clip('evenodd');

  if (snowToggle.checked && rasterImage && rasterBounds) {
    const northwest = pixel(rasterBounds.west, rasterBounds.north);
    const southeast = pixel(rasterBounds.east, rasterBounds.south);
    context.save();
    context.globalAlpha = .65;
    context.imageSmoothingEnabled = false;
    context.filter = 'blur(0.5px)';
    context.drawImage(rasterImage, northwest.x, northwest.y,
      southeast.x - northwest.x, southeast.y - northwest.y);
    context.restore();
  }
  context.restore();
  if (stationToggle.checked) stations.forEach(station => {
    const point = pixel(station.lon, station.lat);
    context.beginPath(); context.arc(point.x, point.y, 4, 0, Math.PI * 2);
    context.fillStyle = '#fff'; context.fill(); context.lineWidth = 2;
    context.strokeStyle = '#315f6b'; context.stroke();
  });

}

function updateLegendRamp() {
  const colors = colorSchemes[colorScheme];
  const stops = colors.map((color, index) => `${color} ${index / (colors.length - 1) * 100}%`).join(',');
  document.querySelector('.legend-ramp').style.background = `linear-gradient(90deg,${stops})`;
}

function showTooltip(event, title, detail) {
  tooltip.innerHTML = `<strong>${title}</strong><span>${detail}</span>`;
  tooltip.classList.add('visible');
  const box = mapCanvas.getBoundingClientRect();
  const pointerX = event.clientX ? event.clientX - box.left : box.width * 0.58;
  const pointerY = event.clientY ? event.clientY - box.top : box.height * 0.3;
  const x = Math.min(Math.max(8, pointerX + 10), box.width - tooltip.offsetWidth - 8);
  let y = pointerY + 8;
  if (y + tooltip.offsetHeight > box.height - 8) y = pointerY - tooltip.offsetHeight - 8;
  y = Math.min(Math.max(8, y), box.height - tooltip.offsetHeight - 8);
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${y}px`;
}
function hideTooltip() { tooltip.classList.remove('visible'); }

function renderCells() { if (snowOverlay) drawSnowOverlay(snowOverlay); }

function renderStations() { if (snowOverlay) drawSnowOverlay(snowOverlay); }

function updateView() {
  const date = humanDate(observationDate);
  document.querySelector('#map-date').textContent = date;
  document.querySelector('#updated-date').textContent = latestAvailableDate
    ? humanDate(latestAvailableDate) : 'Loading…';
  const isSwe = metric === 'swe';
  document.querySelectorAll('[data-metric]').forEach(button => {
    const selected = button.dataset.metric === metric;
    button.classList.toggle('selected', selected);
    button.setAttribute('aria-pressed', String(selected));
  });
  document.querySelectorAll('[data-unit]').forEach(button => {
    const selected = button.dataset.unit === unit;
    button.classList.toggle('selected', selected);
    button.setAttribute('aria-pressed', String(selected));
  });
  document.querySelector('#legend-name').textContent = isSwe ? 'Snow water equivalent' : 'Snow depth';
  document.querySelector('#legend-unit').textContent = unit;
  const range = metricRangesMm[metric];
  const ticks = [range / 4, range / 2, range];
  document.querySelectorAll('.legend-ticks [data-tick-mm]').forEach(tick => {
    const index = Number(tick.dataset.tickIndex);
    const value = ticks[index];
    const displayed = unit === 'in' ? value / 25.4 : value;
    tick.dataset.tickMm = value;
    tick.textContent = `${Number(displayed.toFixed(1))}${index === 2 ? '+' : ''}`;
  });
  document.querySelector('#summary-copy').textContent = `${dailySummary.cellCount.toLocaleString()} Utah SNODAS grid cells; sampled snow-covered cells shown.`;
  document.querySelector('#snow-cell-count').textContent = (isSwe ? dailySummary.sweCount : dailySummary.depthCount).toLocaleString();
  document.querySelector('#snow-cell-description').textContent = `Cells with nonzero ${isSwe ? 'SWE' : 'snow depth'}`;
  const medianMm = isSwe ? dailySummary.medianSwe : dailySummary.medianDepth;
  const medianValue = unit === 'in' ? medianMm / 25.4 : medianMm;
  document.querySelector('#median-value').textContent = Number(medianValue.toFixed(1)).toLocaleString();
  document.querySelector('#median-unit').textContent = unit;
  updateLegendRamp();
  renderCells();
}

async function loadRaster(date) {
  const requestId = ++rasterRequestId;
  const params = new URLSearchParams({ date, metric, palette: colorScheme, projection: 'mercator-v1' });
  const response = await fetch(`/api/raster?${params}`);
  if (!response.ok && response.status !== 204) {
    const error = await response.json();
    throw new Error(error.error || 'Snow raster could not be loaded.');
  }
  if (requestId !== rasterRequestId) return;
  if (response.status === 204) {
    if (rasterObjectUrl) URL.revokeObjectURL(rasterObjectUrl);
    rasterObjectUrl = null;
    rasterImage = null;
    rasterBounds = null;
    renderCells();
    return;
  }
  const bounds = {
    west: Number(response.headers.get('X-Grid-West')),
    south: Number(response.headers.get('X-Grid-South')),
    east: Number(response.headers.get('X-Grid-East')),
    north: Number(response.headers.get('X-Grid-North'))
  };
  const objectUrl = URL.createObjectURL(await response.blob());
  const image = new Image();
  image.src = objectUrl;
  try {
    await image.decode();
  } catch (error) {
    URL.revokeObjectURL(objectUrl);
    throw error;
  }
  if (requestId !== rasterRequestId) {
    URL.revokeObjectURL(objectUrl);
    return;
  }
  if (rasterObjectUrl) URL.revokeObjectURL(rasterObjectUrl);
  rasterObjectUrl = objectUrl;
  rasterImage = image;
  rasterBounds = bounds;
  renderCells();
}

async function fetchData(date) {
  const requestId = ++dataRequestId;
  cellRequestId++;
  document.querySelector('#summary-copy').textContent = `Loading snow observations for ${humanDate(date)}…`;
  const params = new URLSearchParams({ date });
  const [response] = await Promise.all([
    fetch(`/api/data?${params}`),
    loadRaster(date)
  ]);
  if (requestId !== dataRequestId) return;
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Could not load observations from BigQuery.');
  observationDate = data.date;
  document.querySelector('#selected-date-label').textContent = humanDate(observationDate);
  syncTimelineToDate(observationDate);
  dailySummary = data;
  stations = data.stations.map(([name, lon, lat, sweMm, depthMm, elevationFt]) => ({
    lon, lat, name, sweMm, depthMm, elevationFt
  }));
  document.querySelector('#station-count').textContent = stations.length;
  updateView(); renderStations();
}

async function loadData() {
  loadStatus();
  const response = await fetch('/api/dates');
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Could not load available dates from BigQuery.');
  const dates = result.dates;
  if (!dates.length) throw new Error('BigQuery has no SNODAS observation dates yet.');
  availableDates = dates;
  initializeTimelineRange();
  latestAvailableDate = dates[0];
  document.querySelector('#updated-date').textContent = humanDate(latestAvailableDate);
  observationDate = dates.includes(sharedParams.get('date'))
    ? sharedParams.get('date') : dates[0];
  document.querySelector('#selected-date-label').textContent = humanDate(observationDate);
  calendarMonth = new Date(`${observationDate}T12:00:00`);
  renderCalendar();
  if (sharedParams.has('stations')) stationToggle.checked = sharedParams.get('stations') === '1';
  if (sharedParams.has('snow')) snowToggle.checked = sharedParams.get('snow') === '1';
  paletteSelect.value = colorScheme;
  await fetchData(observationDate);
}

function chronologicalDates() {
  const dates = [...availableDates].reverse();
  return dates.filter(date => date >= timelineStartDate && date <= timelineEndDate);
}

function initializeTimelineRange() {
  const dates = [...availableDates].reverse();
  const now = new Date();
  const seasonYear = now.getMonth() >= 9 ? now.getFullYear() : now.getFullYear() - 1;
  const seasonStart = `${seasonYear}-10-01`;
  timelineStartDate = dates.find(date => date >= seasonStart) || dates[0];
  timelineEndDate = dates[dates.length - 1];
  timelineStartSelect.textContent = humanDate(timelineStartDate);
  timelineEndSelect.textContent = humanDate(timelineEndDate);
  timelineStartSelect.disabled = dates.length < 2;
  timelineEndSelect.disabled = dates.length < 2;
  updateTimelineRangeControls();
}

function updateTimelineRangeControls() {
  const dates = chronologicalDates();
  timelineSlider.max = String(Math.max(0, dates.length - 1));
  timelineSlider.disabled = dates.length < 2 || timelinePlaying;
  timelinePlayButton.disabled = dates.length < 2;
}

function handleTimelineRangeChange(target, date) {
  stopTimeline();
  timelineStatus.textContent = '';
  if (target === 'start') {
    timelineStartDate = date;
    if (timelineStartDate > timelineEndDate) {
      timelineEndDate = timelineStartDate;
      timelineEndSelect.textContent = humanDate(timelineEndDate);
    }
    timelineStartSelect.textContent = humanDate(timelineStartDate);
  } else {
    timelineEndDate = date;
    if (timelineEndDate < timelineStartDate) {
      timelineStartDate = timelineEndDate;
      timelineStartSelect.textContent = humanDate(timelineStartDate);
    }
    timelineEndSelect.textContent = humanDate(timelineEndDate);
  }
  updateTimelineRangeControls();
  syncTimelineToDate(observationDate);
  const dates = chronologicalDates();
  if (!dates.includes(observationDate)) {
    const nearestDate = observationDate < dates[0] ? dates[0] : dates[dates.length - 1];
    timelineDateLabel.textContent = humanDate(nearestDate);
    timelineStatus.textContent = 'Loading…';
    fetchData(nearestDate).then(() => { timelineStatus.textContent = ''; }).catch(error => {
      timelineStatus.textContent = error.message;
      document.querySelector('#summary-copy').textContent = error.message;
    });
  }
}

function openCalendarFor(target, trigger) {
  if (!calendarPopover.hidden && calendarTarget === target) {
    closeCalendar(true);
    return;
  }
  calendarTarget = target;
  calendarReturnFocus = trigger;
  const selectedDate = target === 'start' ? timelineStartDate
    : target === 'end' ? timelineEndDate : observationDate;
  calendarMonth = new Date(`${selectedDate}T12:00:00`);
  calendarMonthPicker.hidden = true;
  calendarDays.hidden = false;
  document.querySelector('.calendar-weekdays').hidden = false;
  calendarPopover.hidden = false;
  dateSelect.setAttribute('aria-expanded', String(target === 'observation'));
  timelineStartSelect.setAttribute('aria-expanded', String(target === 'start'));
  timelineEndSelect.setAttribute('aria-expanded', String(target === 'end'));
  renderCalendar();
  const selectedDay = calendarDays.querySelector('.calendar-day.selected:not(:disabled)');
  (selectedDay || calendarDays.querySelector('.calendar-day:not(:disabled)') || document.querySelector('#calendar-month')).focus();
}

function closeCalendar(restoreFocus = false) {
  calendarPopover.hidden = true;
  dateSelect.setAttribute('aria-expanded', 'false');
  timelineStartSelect.setAttribute('aria-expanded', 'false');
  timelineEndSelect.setAttribute('aria-expanded', 'false');
  if (restoreFocus) calendarReturnFocus.focus();
}

function availableCalendarMonths() {
  return [...new Set(availableDates.map(day => day.slice(0, 7)))].sort();
}

function moveCalendarToAvailableMonth(direction) {
  const months = availableCalendarMonths();
  const current = `${calendarMonth.getFullYear()}-${String(calendarMonth.getMonth() + 1).padStart(2, '0')}`;
  let index = months.indexOf(current);
  if (index < 0) index = months.findIndex(month => month >= current);
  if (index < 0) index = months.length - 1;
  const nextMonth = months[index + direction];
  if (!nextMonth) return null;
  calendarMonth = new Date(`${nextMonth}-01T12:00:00`);
  renderCalendar();
  return calendarDays.querySelector('.calendar-day.selected:not(:disabled)') || calendarDays.querySelector('.calendar-day:not(:disabled)');
}

function syncTimelineToDate(date) {
  const dates = chronologicalDates();
  if (!dates.length) return;
  let index = dates.indexOf(date);
  if (index < 0) index = date < dates[0] ? 0 : dates.length - 1;
  timelineSlider.value = String(index);
  const progress = dates.length > 1 ? (index / (dates.length - 1)) * 100 : 100;
  timelineSlider.style.setProperty('--timeline-progress', `${progress}%`);
  timelineDateLabel.textContent = humanDate(date);
}

function stopTimeline() {
  timelinePlaying = false;
  timelineRunId++;
  timelinePlayButton.textContent = '▶ Play';
  timelinePlayButton.setAttribute('aria-pressed', 'false');
  timelineSlider.disabled = chronologicalDates().length < 2;
}

function pauseForTimelineDelay(runId) {
  return new Promise(resolve => window.setTimeout(
    () => resolve(runId === timelineRunId && timelinePlaying), 500
  ));
}

async function playTimeline() {
  const dates = chronologicalDates();
  if (dates.length < 2) return;
  timelinePlaying = true;
  const runId = ++timelineRunId;
  timelinePlayButton.textContent = 'Ⅱ Pause';
  timelinePlayButton.setAttribute('aria-pressed', 'true');
  timelineSlider.disabled = true;
  timelineStatus.textContent = 'Loading…';
  try {
    let index = dates.indexOf(observationDate);
    if (index === dates.length - 1) index = -1;
    while (timelinePlaying && runId === timelineRunId && index < dates.length - 1) {
      index++;
      timelineSlider.value = String(index);
      timelineDateLabel.textContent = humanDate(dates[index]);
      await fetchData(dates[index]);
      if (!timelinePlaying || runId !== timelineRunId) return;
      timelineStatus.textContent = '';
      if (index < dates.length - 1 && !await pauseForTimelineDelay(runId)) return;
    }
  } catch (error) {
    if (runId === timelineRunId) {
      timelineStatus.textContent = error.message;
      document.querySelector('#summary-copy').textContent = error.message;
    }
  } finally {
    if (runId === timelineRunId) {
      stopTimeline();
      timelineSlider.disabled = chronologicalDates().length < 2;
    }
  }
}

async function loadStatus() {
  const label = document.querySelector('#freshness-label');
  const detail = document.querySelector('#freshness-detail');
  const dot = document.querySelector('.freshness-dot');
  try {
    const response = await fetch('/api/status');
    const status = await response.json();
    if (!response.ok) throw new Error(status.error || 'Could not check source dates.');
    const dates = [status.snodasDate, status.snotelDate];
    const today = new Date();
    today.setUTCHours(0, 0, 0, 0);
    const recent = value => value && (today - new Date(`${value}T00:00:00Z`)) <= 3 * 86400000;
    const anyDate = dates.some(Boolean);
    const allRecent = dates.every(recent);
    label.textContent = !anyDate ? 'Unavailable' : allRecent ? 'Up to date' : 'Updates delayed';
    detail.textContent = `SNODAS ${status.snodasDate ? humanDate(status.snodasDate) : 'no data'} · SNOTEL ${status.snotelDate ? humanDate(status.snotelDate) : 'no data'}`;
    dot.classList.toggle('is-stale', anyDate && !allRecent);
    dot.classList.toggle('is-unavailable', !anyDate);
  } catch (error) {
    label.textContent = 'Status unavailable';
    detail.textContent = 'Could not check latest source dates';
    dot.classList.add('is-unavailable');
  }
}

function renderCalendar() {
  if (!calendarMonth || !availableDates.length) return;
  const year = calendarMonth.getFullYear();
  const month = calendarMonth.getMonth();
  const monthKey = `${year}-${String(month + 1).padStart(2, '0')}`;
  const firstWeekday = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const localToday = new Date();
  const todayKey = `${localToday.getFullYear()}-${String(localToday.getMonth() + 1).padStart(2, '0')}-${String(localToday.getDate()).padStart(2, '0')}`;
  const monthDates = availableDates.filter(day => day.startsWith(monthKey));
  document.querySelector('#calendar-month').textContent = calendarMonth.toLocaleDateString('en-US', {
    month: 'long', year: 'numeric'
  }) + ' ▾';
  document.querySelector('#calendar-month').setAttribute('aria-expanded', String(!calendarMonthPicker.hidden));
  const months = availableCalendarMonths();
  const monthIndex = months.indexOf(monthKey);
  document.querySelector('#calendar-previous').disabled = monthIndex <= 0;
  document.querySelector('#calendar-next').disabled = monthIndex < 0 || monthIndex >= months.length - 1;
  calendarDays.replaceChildren();
  for (let blank = 0; blank < firstWeekday; blank++) {
    const spacer = document.createElement('span');
    spacer.className = 'calendar-spacer';
    spacer.setAttribute('aria-hidden', 'true');
    calendarDays.append(spacer);
  }
  for (let dayNumber = 1; dayNumber <= daysInMonth; dayNumber++) {
    const day = `${monthKey}-${String(dayNumber).padStart(2, '0')}`;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'calendar-day';
    button.textContent = String(dayNumber);
    button.disabled = !monthDates.includes(day);
    button.setAttribute('aria-label', humanDate(day));
    const selectedDate = calendarTarget === 'start' ? timelineStartDate
      : calendarTarget === 'end' ? timelineEndDate : observationDate;
    button.setAttribute('aria-pressed', String(day === selectedDate));
    if (day === selectedDate) button.classList.add('selected');
    if (day === todayKey) {
      button.classList.add('today');
      button.setAttribute('aria-current', 'date');
    }
    if (button.disabled) button.classList.add('unavailable');
    button.addEventListener('click', () => {
      const target = calendarTarget;
      closeCalendar(true);
      if (target === 'start' || target === 'end') handleTimelineRangeChange(target, day);
      else {
        stopTimeline();
        fetchData(day).catch(error => {
          document.querySelector('#summary-copy').textContent = error.message;
        });
      }
    });
    button.addEventListener('keydown', event => {
      const currentDay = Number(button.textContent);
      let offset = 0;
      if (event.key === 'ArrowLeft') offset = -1;
      else if (event.key === 'ArrowRight') offset = 1;
      else if (event.key === 'ArrowUp') offset = -7;
      else if (event.key === 'ArrowDown') offset = 7;
      else if (event.key === 'Home') offset = -((firstWeekday + currentDay - 1) % 7);
      else if (event.key === 'End') offset = 6 - ((firstWeekday + currentDay - 1) % 7);
      else if (event.key === 'PageUp' || event.key === 'PageDown') {
        event.preventDefault();
        const next = moveCalendarToAvailableMonth(event.key === 'PageUp' ? -1 : 1);
        next?.focus();
        return;
      } else return;
      event.preventDefault();
      const targetDay = new Date(year, month, currentDay + offset);
      const targetKey = `${targetDay.getFullYear()}-${String(targetDay.getMonth() + 1).padStart(2, '0')}-${String(targetDay.getDate()).padStart(2, '0')}`;
      const forward = offset >= 0;
      const candidate = availableDates
        .filter(day => forward ? day >= targetKey : day <= targetKey)
        .sort((a, b) => forward ? a.localeCompare(b) : b.localeCompare(a))[0];
      if (!candidate) return;
      if (candidate.slice(0, 7) !== monthKey) {
        calendarMonth = new Date(`${candidate.slice(0, 7)}-01T12:00:00`);
        renderCalendar();
      }
      calendarDays.querySelector(`[aria-label="${humanDate(candidate)}"]`)?.focus();
    });
    calendarDays.append(button);
  }
  const trailingCells = 42 - firstWeekday - daysInMonth;
  for (let blank = 0; blank < trailingCells; blank++) {
    const spacer = document.createElement('span');
    spacer.className = 'calendar-spacer';
    spacer.setAttribute('aria-hidden', 'true');
    calendarDays.append(spacer);
  }
  renderMonthYearPicker();
}

function renderMonthYearPicker() {
  const datesByMonth = new Set(availableDates.map(day => day.slice(0, 7)));
  const years = [...new Set(availableDates.map(day => day.slice(0, 4)))].sort();
  calendarYearSelect.replaceChildren(...years.map(year => {
    const option = document.createElement('option');
    option.value = year;
    option.textContent = year;
    option.selected = Number(year) === calendarMonth.getFullYear();
    return option;
  }));
  calendarMonthOptions.replaceChildren(...Array.from({ length: 12 }, (_, month) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = new Date(2000, month, 1).toLocaleDateString('en-US', { month: 'short' });
    const monthKey = `${calendarYearSelect.value}-${String(month + 1).padStart(2, '0')}`;
    button.disabled = !datesByMonth.has(monthKey);
    button.classList.toggle('selected', month === calendarMonth.getMonth());
    button.addEventListener('click', () => {
      calendarMonth = new Date(Number(calendarYearSelect.value), month, 1);
      calendarMonthPicker.hidden = true;
      calendarDays.hidden = false;
      document.querySelector('.calendar-weekdays').hidden = false;
      renderCalendar();
      calendarDays.querySelector('.calendar-day.selected:not(:disabled)')?.focus();
    });
    return button;
  }));
}

calendarYearSelect.addEventListener('change', () => {
  const yearMonths = availableCalendarMonths().filter(month => month.startsWith(`${calendarYearSelect.value}-`));
  const preferredMonth = Number(calendarMonth.getMonth() + 1);
  const chosenMonth = yearMonths.reduce((best, candidate) => {
    const candidateMonth = Number(candidate.slice(5));
    return Math.abs(candidateMonth - preferredMonth) < Math.abs(Number(best.slice(5)) - preferredMonth) ? candidate : best;
  }, yearMonths[0]);
  calendarMonth = new Date(`${chosenMonth}-01T12:00:00`);
  renderCalendar();
  calendarMonthOptions.querySelector('.selected:not(:disabled)')?.focus();
});
document.querySelector('#calendar-month').addEventListener('click', () => {
  calendarMonthPicker.hidden = !calendarMonthPicker.hidden;
  calendarDays.hidden = !calendarMonthPicker.hidden;
  document.querySelector('.calendar-weekdays').hidden = !calendarMonthPicker.hidden;
  renderCalendar();
  if (!calendarMonthPicker.hidden) calendarYearSelect.focus();
  else document.querySelector('#calendar-month').focus();
});
calendarPopover.addEventListener('click', event => event.stopPropagation());

loadData().then(initializeGoogleMap).catch(error => {
  document.querySelector('#summary-copy').textContent = `${error.message} Start the site with python scripts/serve_local.py.`;
});

dateSelect.addEventListener('click', () => {
  stopTimeline();
  openCalendarFor('observation', dateSelect);
});
timelinePlayButton.addEventListener('click', () => {
  if (timelinePlaying) {
    stopTimeline();
    timelineStatus.textContent = '';
    return;
  }
  playTimeline();
});
timelineStartSelect.addEventListener('click', () => {
  stopTimeline();
  openCalendarFor('start', timelineStartSelect);
});
timelineEndSelect.addEventListener('click', () => {
  stopTimeline();
  openCalendarFor('end', timelineEndSelect);
});
timelineSlider.addEventListener('input', () => {
  stopTimeline();
  timelineStatus.textContent = 'Loading…';
  const date = chronologicalDates()[Number(timelineSlider.value)];
  if (!date) return;
  timelineDateLabel.textContent = humanDate(date);
  fetchData(date).then(() => { timelineStatus.textContent = ''; }).catch(error => {
    timelineStatus.textContent = error.message;
    document.querySelector('#summary-copy').textContent = error.message;
  });
});
document.querySelector('#calendar-previous').addEventListener('click', () => {
  moveCalendarToAvailableMonth(-1);
});
document.querySelector('#calendar-next').addEventListener('click', () => {
  moveCalendarToAvailableMonth(1);
});
document.addEventListener('click', event => {
  if (!calendarPopover.contains(event.target) &&
      !event.target.closest('.date-picker') && !event.target.closest('.timeline-control')) {
    calendarPopover.hidden = true;
    dateSelect.setAttribute('aria-expanded', 'false');
    timelineStartSelect.setAttribute('aria-expanded', 'false');
    timelineEndSelect.setAttribute('aria-expanded', 'false');
  }
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !calendarPopover.hidden) {
    closeCalendar(true);
  }
});
refreshButton.addEventListener('click', () => window.location.reload());
document.querySelectorAll('.segment').forEach(button => button.addEventListener('click', () => {
  if (button.dataset.unit) return;
  metric = button.dataset.metric;
  document.querySelectorAll('[data-metric]').forEach(item => {
    const selected = item === button;
    item.classList.toggle('selected', selected); item.setAttribute('aria-pressed', String(selected));
  });
  updateView();
  loadRaster(observationDate).catch(error => {
    document.querySelector('#summary-copy').textContent = error.message;
  });
}));
document.querySelectorAll('[data-unit]').forEach(button => button.addEventListener('click', () => {
  unit = button.dataset.unit;
  document.querySelectorAll('[data-unit]').forEach(item => {
    const selected = item === button;
    item.classList.toggle('selected', selected); item.setAttribute('aria-pressed', String(selected));
  });
  updateView();
}));
stationToggle.addEventListener('change', renderStations);
snowToggle.addEventListener('change', renderCells);
paletteSelect.addEventListener('change', () => {
  colorScheme = paletteSelect.value;
  updateLegendRamp();
  loadRaster(observationDate).catch(error => {
    document.querySelector('#summary-copy').textContent = error.message;
  });
});
document.querySelector('#zoom-in').addEventListener('click', () => { if (googleMap) googleMap.setZoom(googleMap.getZoom() + 1); });
document.querySelector('#zoom-out').addEventListener('click', () => { if (googleMap) googleMap.setZoom(googleMap.getZoom() - 1); });
document.querySelector('#reset-map').addEventListener('click', () => {
  if (googleMap) { googleMap.setCenter({ lat: 39.4, lng: -111.6 }); googleMap.setZoom(5.8); }
});
document.querySelector('#share-button').addEventListener('click', async event => {
  const button = event.currentTarget;
  const shareUrl = new URL(window.location.href);
  const center = googleMap?.getCenter();
  if (center && googleMap) {
    shareUrl.searchParams.set('lat', center.lat().toFixed(5));
    shareUrl.searchParams.set('lng', center.lng().toFixed(5));
    shareUrl.searchParams.set('zoom', String(googleMap.getZoom()));
  }
  shareUrl.searchParams.set('metric', metric);
  shareUrl.searchParams.set('unit', unit);
  shareUrl.searchParams.set('stations', stationToggle.checked ? '1' : '0');
  shareUrl.searchParams.set('snow', snowToggle.checked ? '1' : '0');
  shareUrl.searchParams.set('palette', colorScheme);
  shareUrl.searchParams.set('date', observationDate);
  try { await navigator.clipboard.writeText(shareUrl.toString()); button.innerHTML = '✓ <span>Link copied</span>'; }
  catch { button.innerHTML = '↗ <span>Local view</span>'; }
  setTimeout(() => { button.innerHTML = '↗ <span>Share view</span>'; }, 1800);
});
const medianInfoButton = document.querySelector('#median-info');
const medianInfoCopy = document.querySelector('#median-info-copy');
medianInfoButton.addEventListener('click', () => {
  const expanded = medianInfoButton.getAttribute('aria-expanded') === 'true';
  medianInfoButton.setAttribute('aria-expanded', String(!expanded));
  medianInfoCopy.hidden = expanded;
});
