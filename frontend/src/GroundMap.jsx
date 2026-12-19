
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

// AWS API Gateway URL
const BACKEND_URL =
  "https://0uz351rj4m.execute-api.ap-south-1.amazonaws.com";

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

  // Fetch nearby grounds from Python AWS Lambda backend
  async function findGrounds() {
    setLoading(true);
    setError("");
    setGrounds([]);

    try {
      const params = new URLSearchParams({
        latitude: String(latitude),
        longitude: String(longitude),
        radius_km: "8"
      });

      const response = await fetch(
        `${BACKEND_URL}/grounds/nearby?${params}`
      );

      if (!response.ok) {
        throw new Error(
          `Backend returned ${response.status}`
        );
      }

      const data = await response.json();

      // Convert backend response into map-friendly objects
      const results = (data.grounds || [])
        .map((place) => ({
          id: place.ground_id,

          name:
            place.name ||
            "Unnamed Sports Ground",

          type:
            place.facility_type ||
            "Sports facility",

          sports:
            place.sports || [],

          lat: place.latitude,

          lon: place.longitude,

          distance: place.distance_km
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
                  <br />

                  Distance: {ground.distance.toFixed(2)} km
                  <br />

                  Sports: {ground.sports.length > 0
                    ? ground.sports.join(", ")
                    : "Not specified"}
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

              <span>
                {ground.sports.length > 0
                  ? ground.sports.join(", ")
                  : ground.type}
              </span>

              <span>
                {ground.distance.toFixed(2)} km away
              </span>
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
