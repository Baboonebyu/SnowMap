const observationDate = '2026-10-31';
const dateSelect = document.querySelector('#date-select');
const tooltip = document.querySelector('#map-tooltip');
const mapCanvas = document.querySelector('#map-canvas');
const mapElement = document.querySelector('#google-map');
const stationToggle = document.querySelector('#station-toggle');
const snowToggle = document.querySelector('#snow-toggle');
const paletteSelect = document.querySelector('#color-palette-select');
const colorSchemes = {
  classic: ['#f4f9fd', '#e3f1f9', '#cee5f3', '#b4d7eb', '#95c5e2', '#73aed2', '#5497c0', '#3c7faa', '#2d6891', '#24527a', '#193e60'],
  arctic: ['#f4fcff', '#dcf5fb', '#bceaf3', '#92d7e8', '#65bfdc', '#3ca3cc', '#2887b5', '#246a99', '#22527d', '#1c3e62', '#132b49'],
  spectrum: ['#f7fbff', '#e0eff8', '#c4e0ef', '#9ccbe1', '#70b2cf', '#4d98b3', '#438b82', '#73a65b', '#b5b547', '#e2a83b', '#c9692f'],
  warm: ['#fffdf5', '#fff4c2', '#ffe38a', '#ffca61', '#ffab48', '#f8873c', '#e96736', '#ce4838', '#ad303d', '#84243e', '#581d3b']
};
let metric = 'depth';
let colorScheme = 'classic';
let cells = [];
let stations = [];
let googleMap = null;
let snowOverlay = null;

function humanDate(iso) {
  return new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', {
    month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC'
  });
}

function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  const parseLine = line => {
    const fields = [];
    let field = '', quoted = false;
    for (let i = 0; i < line.length; i++) {
      if (line[i] === '"' && line[i + 1] === '"' && quoted) { field += '"'; i++; }
      else if (line[i] === '"') quoted = !quoted;
      else if (line[i] === ',' && !quoted) { fields.push(field); field = ''; }
      else field += line[i];
    }
    fields.push(field);
    return fields;
  };
  const headers = parseLine(lines[0]);
  return lines.slice(1).filter(Boolean).map(line => Object.fromEntries(
    parseLine(line).map((value, i) => [headers[i], value])
  ));
}

function project(lon, lat) {
  // Same linear projection used to generate the Census boundary paths.
  return {
    x: 120 + (lon + 117.2) * 58,
    y: 20 + (42.8 - lat) * 75
  };
}

function svgEl(name, attrs = {}) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', name);
  Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, value));
  return el;
}

function initializeGoogleMap() {
  const apiKey = window.GOOGLE_MAPS_API_KEY;
  if (!apiKey) throw new Error('Add your Google Maps Demo Key to web/config/map-config.local.js.');
  window.initSnowMap = () => {
    googleMap = new google.maps.Map(document.querySelector('#google-map'), {
      center: { lat: 39.5, lng: -111.5 }, zoom: 6,
      mapTypeControl: true, streetViewControl: false, fullscreenControl: true,
      zoomControl: false, clickableIcons: false, gestureHandling: 'greedy',
      restriction: {
        latLngBounds: { north: 49.5, south: 31, west: -125, east: -101 },
        strictBounds: true
      }
    });
    snowOverlay = new google.maps.OverlayView();
    snowOverlay.onAdd = function () {
      this.canvas = document.createElement('canvas');
      this.canvas.style.cssText = 'position:absolute;left:0;top:0;z-index:1;pointer-events:none';
      mapElement.appendChild(this.canvas);
    };
    snowOverlay.draw = function () { drawSnowOverlay(this); };
    snowOverlay.onRemove = function () { this.canvas.remove(); };
    snowOverlay.setMap(googleMap);
    const redrawOverlay = () => requestAnimationFrame(() => {
      if (snowOverlay) drawSnowOverlay(snowOverlay);
    });
    new ResizeObserver(redrawOverlay).observe(mapElement);
    document.addEventListener('fullscreenchange', () => {
      const fullscreenElement = document.fullscreenElement;
      const mapIsFullscreen = fullscreenElement &&
        (fullscreenElement === mapElement || mapElement.contains(fullscreenElement) || fullscreenElement.contains(mapElement));
      const overlayHost = mapIsFullscreen ? fullscreenElement : mapElement;
      if (snowOverlay?.canvas && snowOverlay.canvas.parentElement !== overlayHost) {
        overlayHost.appendChild(snowOverlay.canvas);
      }
      redrawOverlay();
      setTimeout(redrawOverlay, 250);
    });
    window.addEventListener('resize', redrawOverlay);
    googleMap.addListener('click', event => {
      const projection = snowOverlay.getProjection();
      if (!projection) return;
      const clicked = projection.fromLatLngToContainerPixel(event.latLng);
      const station = stations.find(item => {
        const point = projection.fromLatLngToContainerPixel({ lat: item.lat, lng: item.lon });
        return Math.hypot(point.x - clicked.x, point.y - clicked.y) < 10;
      });
      if (!station) return hideTooltip();
      const box = mapElement.getBoundingClientRect();
      showTooltip({ clientX: box.left + clicked.x, clientY: box.top + clicked.y }, station.name, `${station.swe} in SWE · SNOTEL observation`);
    });
    googleMap.addListener('idle', hideTooltip);
    document.querySelector('#summary-copy').textContent = 'Drag to pan; use the map controls to zoom.';
  };
  const script = document.createElement('script');
  script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(apiKey)}&callback=initSnowMap&v=weekly`;
  script.async = true; script.defer = true;
  script.onerror = () => { document.querySelector('#summary-copy').textContent = 'Google Maps could not load. Check the demo key and internet connection.'; };
  document.head.appendChild(script);
}

function drawSnowOverlay(overlay) {
  const canvas = overlay.canvas;
  const size = (overlay.canvas.parentElement || mapElement).getBoundingClientRect();
  const width = Math.max(1, Math.round(size.width));
  const height = Math.max(1, Math.round(size.height));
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
  const visibleBounds = googleMap && googleMap.getBounds();
  const visibleSouthWest = visibleBounds && visibleBounds.getSouthWest();
  const visibleNorthEast = visibleBounds && visibleBounds.getNorthEast();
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

  const cellLon = .52 / 58, cellLat = .64 / 75;
  const bands = new Map();
  cells.forEach(cell => {
    if (!snowToggle.checked) return;
    if (cell[metric] <= 0) return;
    if (visibleSouthWest && visibleNorthEast &&
        (cell.lon < visibleSouthWest.lng() - cellLon || cell.lon > visibleNorthEast.lng() + cellLon ||
         cell.lat < visibleSouthWest.lat() - cellLat || cell.lat > visibleNorthEast.lat() + cellLat)) return;
    const northwest = pixel(cell.lon - cellLon / 2, cell.lat + cellLat / 2);
    const southeast = pixel(cell.lon + cellLon / 2, cell.lat - cellLat / 2);
    const fill = colorFor(cell[metric]);
    if (!bands.has(fill)) bands.set(fill, new Path2D());
    bands.get(fill).rect(northwest.x, northwest.y, southeast.x - northwest.x + 1, southeast.y - northwest.y + 1);
  });
  context.globalAlpha = .65;
  context.filter = 'blur(2px)';
  bands.forEach((path, fill) => { context.fillStyle = fill; context.fill(path); });
  context.filter = 'none';
  context.globalAlpha = 1;
  context.restore();
  if (stationToggle.checked) stations.forEach(station => {
    const point = pixel(station.lon, station.lat);
    context.beginPath(); context.arc(point.x, point.y, 4, 0, Math.PI * 2);
    context.fillStyle = '#fff'; context.fill(); context.lineWidth = 2;
    context.strokeStyle = '#315f6b'; context.stroke();
  });
}

function colorFor(value) {
  const colors = colorSchemes[colorScheme];
  const limits = [1, 5, 10, 20, 30, 50, 75, 100, 150, 200];
  return colors[limits.filter(limit => value > limit).length];
}

function updateLegendRamp() {
  const colors = colorSchemes[colorScheme];
  const stops = colors.map((color, index) => `${color} ${index / (colors.length - 1) * 100}%`).join(',');
  document.querySelector('.legend-ramp').style.background = `linear-gradient(90deg,${stops})`;
}

function showTooltip(event, title, detail) {
  tooltip.innerHTML = `<strong>${title}</strong><span>${detail}</span>`;
  const box = mapCanvas.getBoundingClientRect();
  const x = event.clientX ? event.clientX - box.left + 10 : box.width * 0.58;
  const y = event.clientY ? event.clientY - box.top + 8 : box.height * 0.3;
  tooltip.style.left = `${Math.min(Math.max(8, x), box.width - 155)}px`;
  tooltip.style.top = `${Math.min(Math.max(8, y), box.height - 54)}px`;
  tooltip.classList.add('visible');
}
function hideTooltip() { tooltip.classList.remove('visible'); }

function renderCells() { if (snowOverlay) drawSnowOverlay(snowOverlay); }

function renderStations() { if (snowOverlay) drawSnowOverlay(snowOverlay); }

function updateView() {
  const date = humanDate(observationDate);
  document.querySelector('#map-date').textContent = date;
  document.querySelector('#updated-date').textContent = date;
  const isSwe = metric === 'swe';
  document.querySelector('#legend-name').textContent = isSwe ? 'Snow water equivalent' : 'Snow depth';
  document.querySelector('#legend-unit').textContent = 'mm';
  document.querySelector('#summary-copy').textContent = `${cells.length.toLocaleString()} Utah SNODAS grid cells; sampled snow-covered cells shown.`;
  document.querySelector('#median-value').textContent = '0';
  document.querySelector('#median-unit').textContent = 'mm';
  updateLegendRamp();
  renderCells();
}

function loadData() {
  const data = window.snowMapData;
  if (!data) throw new Error('Processed snow data could not be loaded.');
  dateSelect.replaceChildren(new Option(humanDate(data.date), data.date));
  dateSelect.value = observationDate;
  cells = data.cells.map(([lon, lat, swe, depth]) => ({ lon, lat, swe, depth }));
  stations = data.stations.map(([name, lon, lat, swe]) => ({ lon, lat, name, swe: swe.toFixed(1) }));
  document.querySelector('#station-count').textContent = stations.length;
  document.querySelector('#snow-cell-count').textContent = data.snowCellCount.toLocaleString();
  updateView(); renderStations();
}

try { loadData(); initializeGoogleMap(); } catch (error) {
  document.querySelector('#summary-copy').textContent = `${error.message} Start the server from the project root and open /web/.`;
}

dateSelect.addEventListener('change', updateView);
document.querySelectorAll('.segment').forEach(button => button.addEventListener('click', () => {
  metric = button.dataset.metric;
  document.querySelectorAll('.segment').forEach(item => {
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
  renderCells();
});
document.querySelector('#zoom-in').addEventListener('click', () => { if (googleMap) googleMap.setZoom(googleMap.getZoom() + 1); });
document.querySelector('#zoom-out').addEventListener('click', () => { if (googleMap) googleMap.setZoom(googleMap.getZoom() - 1); });
document.querySelector('#reset-map').addEventListener('click', () => {
  if (googleMap) { googleMap.setCenter({ lat: 39.5, lng: -111.5 }); googleMap.setZoom(6); }
});
document.querySelector('#share-button').addEventListener('click', async event => {
  const button = event.currentTarget;
  try { await navigator.clipboard.writeText(window.location.href); button.innerHTML = '✓ <span>Link copied</span>'; }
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
