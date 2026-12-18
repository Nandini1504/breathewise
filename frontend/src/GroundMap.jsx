
import { useEffect, useState } from "react";

import {
  MapContainer,
  TileLayer,
  Marker,
  Popup,
  useMap
} from "react-leaflet";

import L from "leaflet";
import "leaflet/dist/leaflet.css";

// Fix Leaflet marker icons
delete L.Icon.Default.prototype._getIconUrl;

L.Icon.Default.mergeOptions({
  iconRetinaUrl:
    "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon-2x.png",

  iconUrl:
    "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon.png",

  shadowUrl:
    "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-shadow.png"
});

// Update map position when city changes
function MapCenter({ latitude, longitude }) {
  const map = useMap();

  useEffect(() => {
    map.setView([latitude, longitude], 12);
  }, [latitude, longitude, map]);

  return null;
}

export default function GroundMap({
  latitude,
  longitude,
  cityName
}) {
  const [grounds, setGrounds] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const position = [latitude, longitude];

  // Fetch nearby sports grounds
  async function findGrounds() {
    setLoading(true);
    setError("");
    setGrounds([]);

    const query = `
      [out:json][timeout:40];
      (
        node["leisure"~"pitch|sports_centre|stadium"](around:8000,${latitude},${longitude});
        way["leisure"~"pitch|sports_centre|stadium"](around:8000,${latitude},${longitude});
        relation["leisure"~"pitch|sports_centre|stadium"](around:8000,${latitude},${longitude});

        node["sport"](around:8000,${latitude},${longitude});
        way["sport"](around:8000,${latitude},${longitude});
      );
      out center tags;
    `;

    const servers = [
      "https://overpass-api.de/api/interpreter",
      "https://overpass.kumi.systems/api/interpreter",
      "https://overpass.private.coffee/api/interpreter"
    ];

    let data = null;
    let lastError = "";

    try {
      // Try backup servers one by one
      for (const server of servers) {
        try {
          const response = await fetch(server, {
            method: "POST",
            headers: {
              "Content-Type":
                "application/x-www-form-urlencoded"
            },
            body: new URLSearchParams({
              data: query
            }),
            signal: AbortSignal.timeout(45000)
          });

          if (!response.ok) {
            lastError = `Server returned ${response.status}`;
            continue;
          }

          data = await response.json();
          break;

        } catch (err) {
          lastError = err.message;
        }
      }

      if (!data) {
        throw new Error(
          lastError || "All map servers are unavailable."
        );
      }

      // Convert API results into ground objects
      const results = data.elements
        .map((place) => ({
          id: `${place.type}-${place.id}`,

          name:
            place.tags?.name ||
            "Unnamed Sports Ground",

          type:
            place.tags?.sport ||
            place.tags?.leisure ||
            "Sports facility",

          lat: place.lat ?? place.center?.lat,

          lon: place.lon ?? place.center?.lon
        }))
        .filter(
          (place) =>
            Number.isFinite(place.lat) &&
            Number.isFinite(place.lon)
        );

      setGrounds(results);

      if (results.length === 0) {
        setError(
          `No mapped sports facilities found within 8 km of ${cityName}.`
        );
      }

    } catch (err) {
      console.error("Ground fetching error:", err);

      setError(
        `Unable to fetch grounds: ${err.message}`
      );

    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="ground-explorer">

      {/* Section heading */}

      <div className="section-heading">

        <div>
          <p className="eyebrow">
            DISCOVER OUTDOOR SPACES
          </p>

          <h3>Ground Explorer</h3>

          <p>
            Discover sports grounds and outdoor
            facilities near {cityName}.
          </p>
        </div>

        <button
          onClick={findGrounds}
          disabled={loading}
        >
          {loading
            ? "Searching..."
            : "Find Nearby Grounds"}
        </button>

      </div>

      {/* Map and grounds list */}

      <div className="ground-map-layout">

        {/* Interactive map */}

        <div className="ground-map">

          <MapContainer
            center={position}
            zoom={12}
            scrollWheelZoom={true}
            style={{
              height: "100%",
              width: "100%"
            }}
          >

            <MapCenter
              latitude={latitude}
              longitude={longitude}
            />

            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />

            {/* Ground markers */}

            {grounds.map((ground) => (
              <Marker
                key={ground.id}
                position={[
                  ground.lat,
                  ground.lon
                ]}
              >
                <Popup>
                  <strong>{ground.name}</strong>
                  <br />
                  {ground.type}
                </Popup>
              </Marker>
            ))}

          </MapContainer>

        </div>

        {/* Nearby grounds panel */}

        <div className="ground-list">

          <h3>Nearby Grounds</h3>

          {loading && (
            <p>
              Searching for sports grounds...
            </p>
          )}

          {error && (
            <p className="ground-error">
              {error}
            </p>
          )}

          {!loading &&
            !error &&
            grounds.length === 0 && (
              <p>
                Click "Find Nearby Grounds" to
                discover sports facilities.
              </p>
            )}

          {grounds.map((ground) => (
            <div
              className="ground-item"
              key={ground.id}
            >
              <strong>{ground.name}</strong>

              <span>{ground.type}</span>
            </div>
          ))}

          {grounds.length > 0 && !loading && (
            <p className="ground-count">
              Found {grounds.length} sports
              facilities near {cityName}.
            </p>
          )}

        </div>

      </div>

    </div>
  );
}
