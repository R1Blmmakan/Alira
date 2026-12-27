"use client";

import { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import type { GeoJSONSource, Map as MapLibreMap } from "maplibre-gl";
import { Crosshair, Maximize2, Shield, X } from "lucide-react";
import type {
  AgentRunResponse,
  CustomCoordinates,
  FleetResponse,
  GeoJsonLineString,
  HandoffPointResponse,
  RescueOption,
  ShipmentResponse,
} from "@/lib/types";
import {
  formatTempC,
  formatWeightKg,
  toNumber,
} from "@/lib/workspace";

interface CorridorMapProps {
  fleets: FleetResponse[];
  handoffPoints: HandoffPointResponse[];
  shipments: ShipmentResponse[];
  activeRun: AgentRunResponse | null;
  previewOptionId: string | null;
  focusedFleetCode: string | null;
  customCoords: CustomCoordinates | null;
  isPickingMapPoint: boolean;
  onMapClick: (coords: CustomCoordinates) => void;
  onCancelPickMapPoint: () => void;
}

const DEFAULT_CENTER: [number, number] = [106.90, -6.31];
const DEFAULT_ZOOM = 9.7;

const DARK_BASEMAP_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    "esri-dark-base": {
      type: "raster",
      tiles: [
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      maxzoom: 16,
      attribution:
        '&copy; <a href="https://www.esri.com/" target="_blank" rel="noopener noreferrer">Esri</a>, HERE, Garmin, &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OSM</a>',
    },
    "esri-dark-labels": {
      type: "raster",
      tiles: [
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
      ],
      tileSize: 256,
      maxzoom: 16,
    },
  },
  layers: [
    {
      id: "esri-dark-base-layer",
      type: "raster",
      source: "esri-dark-base",
      minzoom: 0,
      maxzoom: 20,
    },
    {
      id: "esri-dark-labels-layer",
      type: "raster",
      source: "esri-dark-labels",
      minzoom: 0,
      maxzoom: 20,
      paint: {
        "raster-opacity": 0.9,
      },
    },
  ],
};

function isValidLineString(
  geom: unknown
): geom is GeoJsonLineString {
  if (!geom || typeof geom !== "object") return false;
  const g = geom as { type?: unknown; coordinates?: unknown };
  return (
    g.type === "LineString" &&
    Array.isArray(g.coordinates) &&
    g.coordinates.length >= 2
  );
}

function emptyFeatureCollection(): GeoJSON.FeatureCollection {
  return { type: "FeatureCollection", features: [] };
}

function buildPopupRow(label: string, value: string, valueColor?: string): HTMLDivElement {
  const row = document.createElement("div");
  row.style.display = "flex";
  row.style.justifyContent = "space-between";
  row.style.gap = "12px";
  row.style.fontSize = "11px";
  row.style.marginTop = "3px";

  const lbl = document.createElement("span");
  lbl.textContent = label;
  lbl.style.color = "#94A3B8";

  const val = document.createElement("span");
  val.textContent = value;
  val.style.color = valueColor ?? "#F1F5F9";
  val.style.fontFamily = "var(--font-jetbrains-mono), monospace";
  val.style.fontVariantNumeric = "tabular-nums";
  val.style.textAlign = "right";

  row.appendChild(lbl);
  row.appendChild(val);
  return row;
}

function buildFleetPopupNode(
  fleet: FleetResponse,
  isDisrupted: boolean,
  isRescue: boolean
): HTMLDivElement {
  const container = document.createElement("div");
  const title = document.createElement("div");
  title.style.display = "flex";
  title.style.alignItems = "center";
  title.style.justifyContent = "space-between";
  title.style.gap = "8px";
  title.style.marginBottom = "4px";

  const codeEl = document.createElement("strong");
  codeEl.textContent = fleet.code;
  codeEl.style.fontSize = "13px";
  codeEl.style.fontFamily = "var(--font-jetbrains-mono), monospace";
  codeEl.style.color = "#F8FAFC";

  const statusEl = document.createElement("span");
  statusEl.textContent = isDisrupted
    ? "GANGGUAN"
    : isRescue
      ? "PENYELAMATAN"
      : "AKTIF";
  statusEl.style.fontSize = "9px";
  statusEl.style.fontWeight = "700";
  statusEl.style.padding = "2px 6px";
  statusEl.style.borderRadius = "9999px";
  statusEl.style.background = isDisrupted
    ? "rgba(239,68,68,0.2)"
    : isRescue
      ? "rgba(16,185,129,0.2)"
      : "rgba(51,65,85,0.6)";
  statusEl.style.color = isDisrupted
    ? "#FCA5A5"
    : isRescue
      ? "#6EE7B7"
      : "#CBD5E1";

  title.appendChild(codeEl);
  title.appendChild(statusEl);
  container.appendChild(title);

  container.appendChild(buildPopupRow("Pengemudi", fleet.driver_name));
  container.appendChild(buildPopupRow("Plat", fleet.plate_number));
  container.appendChild(buildPopupRow("Zona", fleet.temp_zone.replace("_", " ")));
  if (fleet.frozen_temp_c !== null) {
    container.appendChild(
      buildPopupRow(
        "Suhu Beku",
        formatTempC(fleet.frozen_temp_c),
        isDisrupted || toNumber(fleet.frozen_temp_c) > -14.5 ? "#FCA5A5" : "#7DD3FC"
      )
    );
  }
  if (fleet.chilled_temp_c !== null) {
    container.appendChild(
      buildPopupRow(
        "Suhu Dingin",
        formatTempC(fleet.chilled_temp_c),
        toNumber(fleet.chilled_temp_c) > 3.5 ? "#FCD34D" : "#67E8F9"
      )
    );
  }
  container.appendChild(
    buildPopupRow(
      "Beban",
      `${formatWeightKg(fleet.used_load_kg)} / ${formatWeightKg(fleet.capacity_kg)}`
    )
  );
  return container;
}

function buildHandoffPopupNode(hp: HandoffPointResponse): HTMLDivElement {
  const container = document.createElement("div");
  const title = document.createElement("div");
  title.style.marginBottom = "4px";

  const codeEl = document.createElement("div");
  codeEl.textContent = `${hp.code} — ${hp.point_type === "COLD_HUB" ? "Cold-Hub" : hp.point_type === "TOLL_EXIT" ? "Exit Tol" : "Rest Area"}`;
  codeEl.style.fontSize = "10px";
  codeEl.style.fontWeight = "700";
  codeEl.style.color = hp.point_type === "COLD_HUB" ? "#38BDF8" : "#FBBF24";
  codeEl.style.fontFamily = "var(--font-jetbrains-mono), monospace";

  const nameEl = document.createElement("strong");
  nameEl.textContent = hp.name;
  nameEl.style.fontSize = "12px";
  nameEl.style.color = "#F8FAFC";

  title.appendChild(codeEl);
  title.appendChild(nameEl);
  container.appendChild(title);

  container.appendChild(
    buildPopupRow("Zona", hp.supported_zones.join(", "))
  );
  if (toNumber(hp.cold_storage_capacity_kg) > 0) {
    container.appendChild(
      buildPopupRow("Cold Storage", formatWeightKg(hp.cold_storage_capacity_kg), "#7DD3FC")
    );
  }
  container.appendChild(
    buildPopupRow("Durasi Transfer", `${hp.handoff_duration_min} mnt`)
  );
  return container;
}

function createHandoffMarkerEl(hp: HandoffPointResponse): HTMLDivElement {
  const isHub = hp.point_type === "COLD_HUB";
  const el = document.createElement("div");
  el.style.cursor = "pointer";
  el.style.display = "flex";
  el.style.flexDirection = "column";
  el.style.alignItems = "center";
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `${hp.code} ${hp.name}`);

  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("width", isHub ? "28" : "22");
  svg.setAttribute("height", isHub ? "28" : "22");
  svg.setAttribute("viewBox", "0 0 28 28");

  const hex = document.createElementNS(svgNS, "polygon");
  hex.setAttribute("points", "14,2 25,8 25,20 14,26 3,20 3,8");
  hex.setAttribute("fill", isHub ? "rgba(14,165,233,0.22)" : "rgba(15,23,42,0.92)");
  hex.setAttribute("stroke", isHub ? "#38BDF8" : "#F59E0B");
  hex.setAttribute("stroke-width", isHub ? "2" : "1.6");
  svg.appendChild(hex);

  const inner = document.createElementNS(svgNS, "path");
  if (isHub) {
    inner.setAttribute("d", "M14 7v14M8.5 10.5l11 7M19.5 10.5l-11 7");
    inner.setAttribute("stroke", "#BAE6FD");
    inner.setAttribute("stroke-width", "1.6");
    inner.setAttribute("stroke-linecap", "round");
  } else {
    inner.setAttribute("d", "M14 8.5l4.5 2v3.5c0 2.7-1.9 5-4.5 5.5-2.6-.5-4.5-2.8-4.5-5.5v-3.5l4.5-2Z");
    inner.setAttribute("fill", "none");
    inner.setAttribute("stroke", "#FCD34D");
    inner.setAttribute("stroke-width", "1.5");
  }
  svg.appendChild(inner);
  el.appendChild(svg);

  const label = document.createElement("span");
  label.textContent = hp.code;
  label.style.marginTop = "1px";
  label.style.fontSize = "9px";
  label.style.fontFamily = "var(--font-jetbrains-mono), monospace";
  label.style.fontWeight = "600";
  label.style.padding = "0 4px";
  label.style.borderRadius = "3px";
  label.style.background = "rgba(11,17,32,0.88)";
  label.style.border = isHub
    ? "1px solid rgba(56,189,248,0.4)"
    : "1px solid rgba(245,158,11,0.35)";
  label.style.color = isHub ? "#BAE6FD" : "#FDE68A";
  label.style.whiteSpace = "nowrap";
  el.appendChild(label);

  return el;
}

interface FleetMarkerEntry {
  marker: maplibregl.Marker;
  dotWrap: HTMLDivElement;
  core: HTMLSpanElement;
  badge: HTMLSpanElement;
  isDisrupted: boolean;
  isRescue: boolean;
}

function applyFleetMarkerVisual(
  entry: FleetMarkerEntry,
  isDisrupted: boolean,
  isRescue: boolean
): void {
  if (entry.isDisrupted === isDisrupted && entry.isRescue === isRescue) {
    return;
  }
  entry.isDisrupted = isDisrupted;
  entry.isRescue = isRescue;

  const existingRing = entry.dotWrap.querySelector<HTMLSpanElement>("[data-ring]");
  if (isDisrupted) {
    if (!existingRing || existingRing.dataset.ring !== "pulse") {
      existingRing?.remove();
      const ring = document.createElement("span");
      ring.dataset.ring = "pulse";
      ring.className = "alira-pulse-ring";
      ring.style.position = "absolute";
      ring.style.inset = "-4px";
      ring.style.borderRadius = "9999px";
      ring.style.border = "2px solid #EF4444";
      ring.style.background = "rgba(239,68,68,0.22)";
      entry.dotWrap.insertBefore(ring, entry.core);
    }
  } else if (isRescue) {
    if (!existingRing || existingRing.dataset.ring !== "glow") {
      existingRing?.remove();
      const glow = document.createElement("span");
      glow.dataset.ring = "glow";
      glow.className = "alira-glow-ring";
      glow.style.position = "absolute";
      glow.style.inset = "-4px";
      glow.style.borderRadius = "9999px";
      glow.style.background = "rgba(16,185,129,0.35)";
      entry.dotWrap.insertBefore(glow, entry.core);
    }
  } else {
    existingRing?.remove();
  }

  entry.dotWrap.style.width = isDisrupted || isRescue ? "20px" : "15px";
  entry.dotWrap.style.height = isDisrupted || isRescue ? "20px" : "15px";

  entry.core.style.width = isDisrupted || isRescue ? "16px" : "13px";
  entry.core.style.height = isDisrupted || isRescue ? "16px" : "13px";
  entry.core.style.background = isDisrupted
    ? "#EF4444"
    : isRescue
      ? "#10B981"
      : "#64748B";
  entry.core.style.boxShadow = isDisrupted
    ? "0 0 14px rgba(239,68,68,0.85)"
    : isRescue
      ? "0 0 14px rgba(16,185,129,0.85)"
      : "0 2px 6px rgba(0,0,0,0.6)";

  entry.badge.style.background = isDisrupted
    ? "#7F1D1D"
    : isRescue
      ? "#064E3B"
      : "rgba(15,23,42,0.94)";
  entry.badge.style.color = isDisrupted
    ? "#FEE2E2"
    : isRescue
      ? "#D1FAE5"
      : "#E2E8F0";
  entry.badge.style.border = isDisrupted
    ? "1px solid #EF4444"
    : isRescue
      ? "1px solid #10B981"
      : "1px solid #475569";
}

function createFleetMarkerEl(
  fleet: FleetResponse,
  isDisrupted: boolean,
  isRescue: boolean
): {
  element: HTMLDivElement;
  dotWrap: HTMLDivElement;
  core: HTMLSpanElement;
  badge: HTMLSpanElement;
} {
  const wrapper = document.createElement("div");
  wrapper.style.position = "relative";
  wrapper.style.cursor = "pointer";
  wrapper.style.display = "flex";
  wrapper.style.flexDirection = "column";
  wrapper.style.alignItems = "center";
  wrapper.setAttribute("role", "button");
  wrapper.setAttribute("aria-label", `Armada ${fleet.code}`);

  const dotWrap = document.createElement("div");
  dotWrap.style.position = "relative";
  dotWrap.style.width = isDisrupted || isRescue ? "20px" : "15px";
  dotWrap.style.height = isDisrupted || isRescue ? "20px" : "15px";
  dotWrap.style.display = "flex";
  dotWrap.style.alignItems = "center";
  dotWrap.style.justifyContent = "center";

  if (isDisrupted) {
    const ring = document.createElement("span");
    ring.dataset.ring = "pulse";
    ring.className = "alira-pulse-ring";
    ring.style.position = "absolute";
    ring.style.inset = "-4px";
    ring.style.borderRadius = "9999px";
    ring.style.border = "2px solid #EF4444";
    ring.style.background = "rgba(239,68,68,0.22)";
    dotWrap.appendChild(ring);
  } else if (isRescue) {
    const glow = document.createElement("span");
    glow.dataset.ring = "glow";
    glow.className = "alira-glow-ring";
    glow.style.position = "absolute";
    glow.style.inset = "-4px";
    glow.style.borderRadius = "9999px";
    glow.style.background = "rgba(16,185,129,0.35)";
    dotWrap.appendChild(glow);
  }

  const core = document.createElement("span");
  core.style.position = "relative";
  core.style.width = isDisrupted || isRescue ? "16px" : "13px";
  core.style.height = isDisrupted || isRescue ? "16px" : "13px";
  core.style.borderRadius = "9999px";
  core.style.background = isDisrupted
    ? "#EF4444"
    : isRescue
      ? "#10B981"
      : "#64748B";
  core.style.border = "2.5px solid #0B1120";
  core.style.boxShadow = isDisrupted
    ? "0 0 14px rgba(239,68,68,0.85)"
    : isRescue
      ? "0 0 14px rgba(16,185,129,0.85)"
      : "0 2px 6px rgba(0,0,0,0.6)";
  dotWrap.appendChild(core);
  wrapper.appendChild(dotWrap);

  const badge = document.createElement("span");
  badge.textContent = fleet.code;
  badge.style.marginTop = "2px";
  badge.style.padding = "1px 5px";
  badge.style.borderRadius = "4px";
  badge.style.fontSize = "10px";
  badge.style.fontWeight = "700";
  badge.style.fontFamily = "var(--font-jetbrains-mono), monospace";
  badge.style.whiteSpace = "nowrap";
  badge.style.background = isDisrupted
    ? "#7F1D1D"
    : isRescue
      ? "#064E3B"
      : "rgba(15,23,42,0.94)";
  badge.style.color = isDisrupted
    ? "#FEE2E2"
    : isRescue
      ? "#D1FAE5"
      : "#E2E8F0";
  badge.style.border = isDisrupted
    ? "1px solid #EF4444"
    : isRescue
      ? "1px solid #10B981"
      : "1px solid #475569";
  wrapper.appendChild(badge);

  return { element: wrapper, dotWrap, core, badge };
}

function createPinMarkerEl(color: string, labelText: string, pulse = false): HTMLDivElement {
  const wrapper = document.createElement("div");
  wrapper.style.position = "relative";
  wrapper.style.display = "flex";
  wrapper.style.flexDirection = "column";
  wrapper.style.alignItems = "center";
  wrapper.style.pointerEvents = "none";

  const ringWrap = document.createElement("div");
  ringWrap.style.position = "relative";
  ringWrap.style.width = "18px";
  ringWrap.style.height = "18px";
  ringWrap.style.display = "flex";
  ringWrap.style.alignItems = "center";
  ringWrap.style.justifyContent = "center";

  if (pulse) {
    const pulseEl = document.createElement("span");
    pulseEl.className = "alira-pulse-ring";
    pulseEl.style.position = "absolute";
    pulseEl.style.inset = "-5px";
    pulseEl.style.borderRadius = "9999px";
    pulseEl.style.border = `2px solid ${color}`;
    ringWrap.appendChild(pulseEl);
  }

  const dot = document.createElement("span");
  dot.style.width = "12px";
  dot.style.height = "12px";
  dot.style.borderRadius = "9999px";
  dot.style.background = color;
  dot.style.border = "2px solid #0B1120";
  dot.style.boxShadow = `0 0 12px ${color}`;
  ringWrap.appendChild(dot);
  wrapper.appendChild(ringWrap);

  const label = document.createElement("span");
  label.textContent = labelText;
  label.style.marginTop = "2px";
  label.style.fontSize = "9px";
  label.style.fontFamily = "var(--font-jetbrains-mono), monospace";
  label.style.fontWeight = "700";
  label.style.color = "#FEF3C7";
  label.style.background = "rgba(11,17,32,0.92)";
  label.style.border = `1px solid ${color}`;
  label.style.padding = "0 4px";
  label.style.borderRadius = "3px";
  label.style.whiteSpace = "nowrap";
  wrapper.appendChild(label);

  return wrapper;
}

function getOptionColor(option: RescueOption, index: number): string {
  const id = option.option_id.toUpperCase();
  if (id === "PLAN_A" || index === 0) return "#10B981";
  return "#38BDF8";
}

function extendBoundsFromGeometry(
  bounds: maplibregl.LngLatBounds,
  coords: unknown
): void {
  if (!Array.isArray(coords)) return;
  if (
    coords.length === 2 &&
    typeof coords[0] === "number" &&
    typeof coords[1] === "number"
  ) {
    bounds.extend([coords[0], coords[1]]);
    return;
  }
  for (const item of coords) {
    extendBoundsFromGeometry(bounds, item);
  }
}

export function CorridorMap({
  fleets,
  handoffPoints,
  shipments,
  activeRun,
  previewOptionId,
  focusedFleetCode,
  customCoords,
  isPickingMapPoint,
  onMapClick,
  onCancelPickMapPoint,
}: CorridorMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const fleetMarkerEntriesRef = useRef<Map<string, FleetMarkerEntry>>(new Map());
  const handoffMarkersRef = useRef<maplibregl.Marker[]>([]);
  const destMarkersRef = useRef<maplibregl.Marker[]>([]);
  const customMarkerRef = useRef<maplibregl.Marker | null>(null);
  const onMapClickRef = useRef(onMapClick);
  const lastFittedRunIdRef = useRef<string | null>(null);

  const [mapReady, setMapReady] = useState(false);

  useEffect(() => {
    onMapClickRef.current = onMapClick;
  }, [onMapClick]);

  // Initialize MapLibre once on mount and tear down cleanly on unmount.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const map = new maplibregl.Map({
      container,
      style: DARK_BASEMAP_STYLE,
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      attributionControl: { compact: true },
    });
    mapRef.current = map;

    map.addControl(
      new maplibregl.NavigationControl({ showCompass: false }),
      "top-right"
    );

    const handleLoad = () => {
      map.addSource("hazard-polygon", {
        type: "geojson",
        data: emptyFeatureCollection(),
      });
      map.addLayer({
        id: "hazard-polygon-fill",
        type: "fill",
        source: "hazard-polygon",
        paint: {
          "fill-color": "#F59E0B",
          "fill-opacity": 0.2,
        },
      });
      map.addLayer({
        id: "hazard-polygon-outline",
        type: "line",
        source: "hazard-polygon",
        paint: {
          "line-color": "#F59E0B",
          "line-width": 2.5,
          "line-dasharray": [3, 2],
          "line-opacity": 0.9,
        },
      });

      map.addSource("baseline-routes", {
        type: "geojson",
        data: emptyFeatureCollection(),
      });
      map.addLayer({
        id: "baseline-routes-line",
        type: "line",
        source: "baseline-routes",
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#64748B",
          "line-width": 1.6,
          "line-dasharray": [2, 3],
          "line-opacity": 0.45,
        },
      });

      map.addSource("disrupted-routes", {
        type: "geojson",
        data: emptyFeatureCollection(),
      });
      map.addLayer({
        id: "disrupted-routes-line",
        type: "line",
        source: "disrupted-routes",
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#EF4444",
          "line-width": 2.8,
          "line-dasharray": [2, 2],
          "line-opacity": 0.9,
        },
      });

      map.addSource("inactive-option-routes", {
        type: "geojson",
        data: emptyFeatureCollection(),
      });
      map.addLayer({
        id: "inactive-option-routes-line",
        type: "line",
        source: "inactive-option-routes",
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": ["coalesce", ["get", "color"], "#38BDF8"],
          "line-width": 2.5,
          "line-opacity": 0.28,
        },
      });

      map.addSource("active-option-routes", {
        type: "geojson",
        data: emptyFeatureCollection(),
      });
      map.addLayer({
        id: "active-option-routes-glow",
        type: "line",
        source: "active-option-routes",
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": ["coalesce", ["get", "color"], "#10B981"],
          "line-width": 11,
          "line-opacity": 0.22,
          "line-blur": 4,
        },
      });
      map.addLayer({
        id: "active-option-routes-core",
        type: "line",
        source: "active-option-routes",
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": ["coalesce", ["get", "color"], "#10B981"],
          "line-width": 4.2,
          "line-opacity": 0.98,
        },
      });

      setMapReady(true);
    };

    const handleClick = (event: maplibregl.MapMouseEvent) => {
      onMapClickRef.current({
        lat: Number(event.lngLat.lat.toFixed(5)),
        lng: Number(event.lngLat.lng.toFixed(5)),
      });
    };

    map.on("load", handleLoad);
    map.on("click", handleClick);

    const resizeObserver = new ResizeObserver(() => {
      map.resize();
    });
    resizeObserver.observe(container);

    return () => {
      resizeObserver.disconnect();
      map.off("load", handleLoad);
      map.off("click", handleClick);
      for (const entry of fleetMarkerEntriesRef.current.values()) {
        entry.marker.remove();
      }
      fleetMarkerEntriesRef.current.clear();
      for (const m of handoffMarkersRef.current) m.remove();
      for (const m of destMarkersRef.current) m.remove();
      customMarkerRef.current?.remove();
      handoffMarkersRef.current = [];
      destMarkersRef.current = [];
      customMarkerRef.current = null;
      map.remove();
      mapRef.current = null;
      setMapReady(false);
    };
  }, []);

  // Toggle crosshair cursor when picking a custom coordinate on the map.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.getCanvas().style.cursor = isPickingMapPoint ? "crosshair" : "";
  }, [isPickingMapPoint, mapReady]);

  // Smoothly pan to a fleet clicked in the left sidebar.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !focusedFleetCode) return;
    const fleet = fleets.find((f) => f.code === focusedFleetCode);
    if (!fleet) return;
    map.easeTo({
      center: [fleet.lng, fleet.lat],
      zoom: Math.max(map.getZoom(), 11.4),
      duration: 600,
    });
  }, [focusedFleetCode, fleets, mapReady]);

  const activeRunId = activeRun?.id ?? null;
  const activeRunStatus = activeRun?.status ?? null;
  const activeRunIncident = activeRun?.incident ?? null;

  // Effect A: Rebuild DOM markers ONLY when underlying entity/run lifecycle changes (never on Plan A/B hover).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    const incident =
      activeRunStatus &&
      activeRunStatus !== "FAILED" &&
      activeRunStatus !== "REJECTED_ESCALATED"
        ? activeRunIncident
        : null;
    const disruptedFleetId = incident?.disrupted_fleet_id ?? null;

    // 1. Rebuild Handoff Markers
    for (const m of handoffMarkersRef.current) m.remove();
    handoffMarkersRef.current = handoffPoints.map((hp) => {
      const popup = new maplibregl.Popup({
        className: "alira-map-popup",
        offset: 16,
        maxWidth: "260px",
      }).setDOMContent(buildHandoffPopupNode(hp));

      return new maplibregl.Marker({
        element: createHandoffMarkerEl(hp),
        anchor: "center",
      })
        .setLngLat([hp.lng, hp.lat])
        .setPopup(popup)
        .addTo(map);
    });

    // 2. Rebuild Fleet Markers
    for (const entry of fleetMarkerEntriesRef.current.values()) {
      entry.marker.remove();
    }
    fleetMarkerEntriesRef.current.clear();

    for (const fleet of fleets) {
      const isDisrupted =
        fleet.status === "DISRUPTED" || disruptedFleetId === fleet.id;
      const isRescue = !isDisrupted && fleet.status === "RESCUE_ASSIGNED";
      const popup = new maplibregl.Popup({
        className: "alira-map-popup",
        offset: 16,
        maxWidth: "260px",
      }).setDOMContent(buildFleetPopupNode(fleet, isDisrupted, isRescue));

      const built = createFleetMarkerEl(fleet, isDisrupted, isRescue);
      const marker = new maplibregl.Marker({
        element: built.element,
        anchor: "center",
      })
        .setLngLat([fleet.lng, fleet.lat])
        .setPopup(popup)
        .addTo(map);

      fleetMarkerEntriesRef.current.set(fleet.code, {
        marker,
        dotWrap: built.dotWrap,
        core: built.core,
        badge: built.badge,
        isDisrupted,
        isRescue,
      });
    }

    // 3. Highlight active surge destination marker
    for (const m of destMarkersRef.current) m.remove();
    destMarkersRef.current = [];
    if (incident?.surge_shipment_id) {
      const surge = shipments.find((s) => s.id === incident.surge_shipment_id);
      if (surge) {
        destMarkersRef.current.push(
          new maplibregl.Marker({
            element: createPinMarkerEl("#38BDF8", surge.dest_name, true),
            anchor: "center",
          })
            .setLngLat([surge.dest_lng, surge.dest_lat])
            .addTo(map)
        );
      }
    }
  }, [
    fleets,
    handoffPoints,
    shipments,
    activeRunId,
    activeRunStatus,
    activeRunIncident,
    mapReady,
  ]);

  // Effect B: Fast GeoJSON source updates + in-place rescue highlight toggling (safe on Plan A/B hover).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    if (!activeRun) {
      lastFittedRunIdRef.current = null;
    }

    const incident =
      activeRun &&
      activeRun.status !== "FAILED" &&
      activeRun.status !== "REJECTED_ESCALATED"
        ? activeRun.incident
        : null;
    const disruptedFleetId = incident?.disrupted_fleet_id ?? null;

    const options = activeRun?.rescue_options_json ?? [];
    const effectiveOptionId =
      activeRun?.status === "APPROVED_DISPATCHED"
        ? activeRun.selected_option_id
        : activeRun?.status === "PAUSED_AWAITING_HITL"
          ? previewOptionId ?? activeRun.recommended_option_id ?? options[0]?.option_id ?? null
          : null;

    const activeOption =
      options.find((opt) => opt.option_id === effectiveOptionId) ?? null;

    const activeRescueFleetCodes = new Set<string>();
    if (activeOption) {
      for (const code of activeOption.assigned_fleets ?? []) {
        activeRescueFleetCodes.add(code);
      }
      for (const r of activeOption.routes ?? []) {
        if (r.fleet_code) activeRescueFleetCodes.add(r.fleet_code);
      }
    }

    // 1. Toggle rescue highlight classes in place on existing fleet markers (zero DOM teardown)
    for (const fleet of fleets) {
      const entry = fleetMarkerEntriesRef.current.get(fleet.code);
      if (!entry) continue;
      const isDisrupted =
        fleet.status === "DISRUPTED" || disruptedFleetId === fleet.id;
      const isRescue =
        !isDisrupted &&
        (fleet.status === "RESCUE_ASSIGNED" ||
          activeRescueFleetCodes.has(fleet.code));
      applyFleetMarkerVisual(entry, isDisrupted, isRescue);
    }

    // 2. Flood / Hazard Polygon
    const hazardFeatures: GeoJSON.Feature[] = [];
    if (incident?.hazard_polygon_geojson) {
      const geom = incident.hazard_polygon_geojson;
      if (geom.type === "Polygon" || geom.type === "MultiPolygon") {
        hazardFeatures.push({
          type: "Feature",
          properties: {},
          geometry: geom as unknown as GeoJSON.Geometry,
        });
      }
    }
    (map.getSource("hazard-polygon") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: hazardFeatures,
    });

    // 3. Baseline vs Disrupted fleet lines
    const baselineFeatures: GeoJSON.Feature[] = [];
    const disruptedFeatures: GeoJSON.Feature[] = [];

    const shipmentsByFleet = new Map<string, ShipmentResponse[]>();
    for (const shp of shipments) {
      if (!shp.fleet_id) continue;
      const list = shipmentsByFleet.get(shp.fleet_id) ?? [];
      list.push(shp);
      shipmentsByFleet.set(shp.fleet_id, list);
    }

    for (const fleet of fleets) {
      const isDisrupted =
        fleet.status === "DISRUPTED" || disruptedFleetId === fleet.id;
      const targetList = isDisrupted ? disruptedFeatures : baselineFeatures;

      if (isValidLineString(fleet.active_route_geojson)) {
        targetList.push({
          type: "Feature",
          properties: { fleet_code: fleet.code },
          geometry: fleet.active_route_geojson,
        });
      } else {
        const stops = (shipmentsByFleet.get(fleet.id) ?? []).sort(
          (a, b) => a.stop_sequence - b.stop_sequence
        );
        if (stops.length > 0) {
          const coords: [number, number][] = [
            [fleet.lng, fleet.lat],
            ...stops.map((s): [number, number] => [s.dest_lng, s.dest_lat]),
          ];
          targetList.push({
            type: "Feature",
            properties: { fleet_code: fleet.code },
            geometry: { type: "LineString", coordinates: coords },
          });
        }
      }
    }

    (map.getSource("baseline-routes") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: baselineFeatures,
    });
    (map.getSource("disrupted-routes") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: disruptedFeatures,
    });

    // 4. Rescue Option Routes (live hover-swap Plan A vs Plan B!)
    const activeFeatures: GeoJSON.Feature[] = [];
    const inactiveFeatures: GeoJSON.Feature[] = [];

    if (
      activeRun &&
      (activeRun.status === "PAUSED_AWAITING_HITL" ||
        activeRun.status === "APPROVED_DISPATCHED")
    ) {
      options.forEach((opt, idx) => {
        const color =
          activeRun.status === "APPROVED_DISPATCHED"
            ? "#10B981"
            : getOptionColor(opt, idx);
        const isSelected = opt.option_id === effectiveOptionId;
        if (activeRun.status === "APPROVED_DISPATCHED" && !isSelected) {
          return;
        }
        const bucket = isSelected ? activeFeatures : inactiveFeatures;
        for (const route of opt.routes ?? []) {
          if (isValidLineString(route.geometry)) {
            bucket.push({
              type: "Feature",
              properties: {
                option_id: opt.option_id,
                fleet_code: route.fleet_code,
                color,
              },
              geometry: route.geometry,
            });
          }
        }
      });
    }

    (map.getSource("inactive-option-routes") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: inactiveFeatures,
    });
    (map.getSource("active-option-routes") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: activeFeatures,
    });

    // 5. Auto-fit bounds smoothly when a new run reaches PAUSED/APPROVED
    if (
      activeRun &&
      (activeRun.status === "PAUSED_AWAITING_HITL" ||
        activeRun.status === "APPROVED_DISPATCHED") &&
      lastFittedRunIdRef.current !== `${activeRun.id}:${activeRun.status}`
    ) {
      lastFittedRunIdRef.current = `${activeRun.id}:${activeRun.status}`;
      const bounds = new maplibregl.LngLatBounds();
      let hasCoords = false;

      if (incident) {
        bounds.extend([incident.lng, incident.lat]);
        hasCoords = true;
      }
      for (const f of activeFeatures) {
        if (f.geometry.type === "LineString") {
          extendBoundsFromGeometry(bounds, f.geometry.coordinates);
          hasCoords = true;
        }
      }
      for (const f of hazardFeatures) {
        if (f.geometry.type === "Polygon") {
          extendBoundsFromGeometry(bounds, f.geometry.coordinates);
          hasCoords = true;
        }
      }
      if (hasCoords && !bounds.isEmpty()) {
        map.fitBounds(bounds, { padding: 64, maxZoom: 12.6, duration: 750 });
      }
    }
  }, [activeRun, fleets, mapReady, previewOptionId, shipments]);

  // Update custom click pin marker independently so hovering Plan A/B doesn't flicker it.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    customMarkerRef.current?.remove();
    customMarkerRef.current = null;
    if (customCoords) {
      customMarkerRef.current = new maplibregl.Marker({
        element: createPinMarkerEl("#F59E0B", "Titik Insiden", true),
        anchor: "center",
      })
        .setLngLat([customCoords.lng, customCoords.lat])
        .addTo(map);
    }
  }, [customCoords, mapReady]);

  const handleResetView = () => {
    const map = mapRef.current;
    if (!map) return;
    map.easeTo({
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      duration: 500,
    });
  };

  const activePreviewLabel = (() => {
    if (!activeRun || !activeRun.rescue_options_json?.length) return null;
    if (activeRun.status === "APPROVED_DISPATCHED") {
      const lbl = activeRun.selected_option_id === "PLAN_B" ? "Opsi B" : "Opsi A";
      return {
        label: `Rute Disetujui (${lbl})`,
        color: "border-emerald-500/45 bg-emerald-500/15 text-emerald-200",
        dot: "bg-emerald-400",
      };
    }
    if (activeRun.status === "PAUSED_AWAITING_HITL") {
      const targetId =
        previewOptionId ??
        activeRun.recommended_option_id ??
        activeRun.rescue_options_json[0]?.option_id;
      const isPlanB = targetId?.toUpperCase() === "PLAN_B";
      return {
        label: isPlanB ? "Pratinjau Rute Opsi B" : "Pratinjau Rute Opsi A",
        color: isPlanB
          ? "border-sky-500/45 bg-sky-500/15 text-sky-200"
          : "border-emerald-500/45 bg-emerald-500/15 text-emerald-200",
        dot: isPlanB ? "bg-sky-400" : "bg-emerald-400",
      };
    }
    return null;
  })();

  return (
    <div className="relative h-full w-full overflow-hidden bg-[#0B1120]">
      <div
        ref={containerRef}
        className="h-full w-full"
        aria-label="Peta interaktif koridor Jabodetabek"
      />

      {/* Picking Map Coordinate Hint Banner */}
      {isPickingMapPoint && (
        <div className="pointer-events-auto absolute top-3 left-1/2 z-20 flex -translate-x-1/2 items-center gap-2 rounded-full border border-amber-400/50 bg-[#111827]/95 px-3.5 py-1.5 text-xs font-medium text-amber-200 shadow-xl backdrop-blur-md">
          <Crosshair className="h-3.5 w-3.5 animate-pulse text-amber-400" />
          <span className="whitespace-nowrap">
            Klik titik di peta untuk lokasi custom
          </span>
          <button
            type="button"
            onClick={onCancelPickMapPoint}
            className="rounded-full p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            aria-label="Batal memilih titik"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Top-Left Status Overlay */}
      <div className="pointer-events-none absolute top-3 left-3 z-10 flex flex-wrap items-center gap-1.5">
        {activePreviewLabel && (
          <div
            className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold shadow-lg backdrop-blur-md ${activePreviewLabel.color}`}
          >
            <span className={`h-2 w-2 rounded-full ${activePreviewLabel.dot}`} />
            <span>{activePreviewLabel.label}</span>
          </div>
        )}
        {activeRun?.incident?.hazard_polygon_geojson &&
          activeRun.status !== "FAILED" &&
          activeRun.status !== "REJECTED_ESCALATED" && (
            <div className="flex items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 shadow-lg backdrop-blur-md">
              <span className="h-2 w-2 rounded-full bg-amber-400" />
              <span>Zona Bahaya Banjir</span>
            </div>
          )}
      </div>

      {/* Bottom-Right Fit Bounds Control */}
      <button
        type="button"
        onClick={handleResetView}
        className="absolute right-3 bottom-8 z-10 flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#111827]/90 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 shadow-lg backdrop-blur-md transition-colors hover:bg-slate-800"
        title="Pusatkan kembali ke koridor Jabodetabek"
      >
        <Maximize2 className="h-3 w-3" />
        <span className="hidden sm:inline">Reset Peta</span>
      </button>

      {/* Bottom-Left Compact Legend */}
      <div className="pointer-events-none absolute bottom-3 left-3 z-10 hidden flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-[#1F2937] bg-[#0B1120]/88 px-2.5 py-1.5 text-[10px] text-slate-300 backdrop-blur-md sm:flex">
        <span className="flex items-center gap-1">
          <span className="h-2 w-2 rounded-full bg-red-500" />
          Rute Batal
        </span>
        <span className="flex items-center gap-1">
          <span className="h-0.5 w-3.5 rounded bg-emerald-400" />
          Rute Opsi A
        </span>
        <span className="flex items-center gap-1">
          <span className="h-0.5 w-3.5 rounded bg-sky-400" />
          Rute Opsi B
        </span>
        <span className="flex items-center gap-1">
          <Shield className="h-2.5 w-2.5 text-amber-400" />
          Titik Aman
        </span>
        <span className="flex items-center gap-1">
          <span className="h-2 w-2 rounded-xs border border-amber-400 bg-amber-500/30" />
          Zona Banjir
        </span>
      </div>
    </div>
  );
}
