
import { useEffect, useMemo, useState } from 'react';
import {
  Wind,
  LayoutDashboard,
  MapPin,
  Clock3,
  GitCompareArrows,
  Settings,
  Search,
  ChevronDown,
  Sun,
  Droplets,
  Activity,
  Thermometer,
  Cloud,
  CloudRain,
  CloudSun,
  RefreshCw,
  AlertCircle,
  CheckCircle2,
  CloudFog,
  Leaf,
  Gauge,
  LoaderCircle,
  ArrowUpRight,
  LocateFixed
} from 'lucide-react';

import GroundMap from './GroundMap';

const DEFAULT_LOCATION = {
  name: 'Kanpur',
  admin1: 'Uttar Pradesh',
  country: 'India',
  latitude: 26.4499,
  longitude: 80.3319
};

const AIR_URL = 'https://air-quality-api.open-meteo.com/v1/air-quality';
const WEATHER_URL = 'https://api.open-meteo.com/v1/forecast';
const GEO_URL = 'https://geocoding-api.open-meteo.com/v1/search';

const pollutantInfo = [
  { key: 'pm2_5', label: 'PM2.5', unit: 'µg/m³', description: 'Fine particles', icon: Activity },
  { key: 'pm10', label: 'PM10', unit: 'µg/m³', description: 'Coarse particles', icon: Wind },
  { key: 'carbon_monoxide', label: 'CO', unit: 'µg/m³', description: 'Carbon monoxide', icon: Cloud },
  { key: 'nitrogen_dioxide', label: 'NO₂', unit: 'µg/m³', description: 'Nitrogen dioxide', icon: Gauge },
  { key: 'sulphur_dioxide', label: 'SO₂', unit: 'µg/m³', description: 'Sulphur dioxide', icon: CloudFog },
  { key: 'ozone', label: 'O₃', unit: 'µg/m³', description: 'Ground-level ozone', icon: Sun }
];

function getAqiCategory(value) {
  if (value == null || !Number.isFinite(Number(value))) {
    return {
      label: 'Unavailable',
      advice: 'AQI data is not currently available.',
      color: '#8b8175'
    };
  }

  const aqi = Number(value);

  if (aqi <= 50) {
    return {
      label: 'Good',
      advice: 'Air quality is satisfactory. Outdoor activities are generally suitable.',
      color: '#5c865b'
    };
  }

  if (aqi <= 100) {
    return {
      label: 'Moderate',
      advice: 'Air quality is acceptable. Unusually sensitive people should consider reducing prolonged outdoor exertion.',
      color: '#b18b43'
    };
  }

  if (aqi <= 150) {
    return {
      label: 'Unhealthy for sensitive groups',
      advice: 'Sensitive groups should reduce prolonged or intense outdoor activity.',
      color: '#c17b43'
    };
  }

  if (aqi <= 200) {
    return {
      label: 'Unhealthy',
      advice: 'Consider reducing outdoor exertion, especially for long or intense activities.',
      color: '#b85e4d'
    };
  }

  if (aqi <= 300) {
    return {
      label: 'Very unhealthy',
      advice: 'Avoid prolonged outdoor exertion where possible.',
      color: '#8c5c86'
    };
  }

  return {
    label: 'Hazardous',
    advice: 'Avoid outdoor physical activity and follow local health guidance.',
    color: '#784d4d'
  };
}

function getWeatherDescription(code) {
  if (code === 0) return 'Clear sky';
  if ([1, 2].includes(code)) return 'Mainly clear';
  if (code === 3) return 'Overcast';
  if ([45, 48].includes(code)) return 'Foggy';
  if ([51, 53, 55, 56, 57].includes(code)) return 'Drizzle';
  if ([61, 63, 65, 66, 67].includes(code)) return 'Rain';
  if ([71, 73, 75, 77].includes(code)) return 'Snow';
  if ([80, 81, 82].includes(code)) return 'Rain showers';
  if ([85, 86].includes(code)) return 'Snow showers';
  if ([95, 96, 99].includes(code)) return 'Thunderstorm';

  return 'Weather unavailable';
}

function getWeatherIcon(code) {
  if (code === 0 || code === 1) return Sun;
  if ([2, 3].includes(code)) return CloudSun;
  if ([45, 48].includes(code)) return CloudFog;
  if (code >= 51) return CloudRain;

  return Cloud;
}

function formatHour(value) {
  if (!value) return '--';

  return new Date(value).toLocaleTimeString('en-IN', {
    hour: 'numeric',
    hour12: true
  });
}

function formatDate(value) {
  return new Date(value).toLocaleDateString('en-IN', {
    weekday: 'long',
    day: 'numeric',
    month: 'long'
  });
}

function getBestWindow(hourly) {
  if (!hourly?.time?.length || !hourly.us_aqi?.length) {
    return null;
  }

  const now = Date.now();

  const candidates = hourly.time
    .map((time, index) => ({
      time,
      aqi: hourly.us_aqi[index],
      temperature: hourly.temperature_2m?.[index],
      precipitation: hourly.precipitation_probability?.[index] ?? 0,
      wind: hourly.wind_speed_10m?.[index] ?? 0
    }))
    .filter(item => {
      const timestamp = new Date(item.time).getTime();

      return timestamp >= now && item.aqi != null;
    });

  if (!candidates.length) return null;

  const scored = candidates.map(item => {
    let score = Math.max(0, 100 - item.aqi * 0.5);

    if (item.precipitation > 60) score -= 25;
    if (item.temperature > 35) score -= 20;
    if (item.temperature < 8) score -= 10;
    if (item.wind > 35) score -= 10;

    return { ...item, score };
  });

  scored.sort((a, b) => b.score - a.score);

  const best = scored[0];

  return {
    ...best,
    category: getAqiCategory(best.aqi)
  };
}

function App() {
  const [location, setLocation] = useState(DEFAULT_LOCATION);

  const [searchText, setSearchText] = useState('Kanpur');
  const [suggestions, setSuggestions] = useState([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [searching, setSearching] = useState(false);

  const [air, setAir] = useState(null);
  const [weather, setWeather] = useState(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [lastUpdated, setLastUpdated] = useState(null);

  // CITY SEARCH
  useEffect(() => {
    const query = searchText.trim();

    if (
      query.length < 2 ||
      query.toLowerCase() === location.name.toLowerCase()
    ) {
      setSuggestions([]);
      setSearching(false);
      return;
    }

    const controller = new AbortController();

    const timer = setTimeout(async () => {
      try {
        setSearching(true);

        const url = `${GEO_URL}?name=${encodeURIComponent(query)}&count=7&language=en&format=json`;

        const response = await fetch(url, {
          signal: controller.signal
        });

        if (!response.ok) {
          throw new Error('Could not search for this city.');
        }

        const result = await response.json();

        setSuggestions(result.results || []);
        setShowSuggestions(true);
      } catch (err) {
        if (err.name !== 'AbortError') {
          setSuggestions([]);
        }
      } finally {
        if (!controller.signal.aborted) {
          setSearching(false);
        }
      }
    }, 350);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [searchText, location.name]);

  // FETCH AIR QUALITY AND WEATHER
  useEffect(() => {
    const controller = new AbortController();

    async function loadData() {
      setLoading(true);
      setError('');

      try {
        const params = new URLSearchParams({
          latitude: location.latitude,
          longitude: location.longitude,

          current: [
            'us_aqi',
            'pm2_5',
            'pm10',
            'carbon_monoxide',
            'nitrogen_dioxide',
            'sulphur_dioxide',
            'ozone'
          ].join(','),

          hourly: [
            'us_aqi',
            'pm2_5',
            'pm10'
          ].join(','),

          forecast_days: '1',
          timezone: 'auto'
        });

        const weatherParams = new URLSearchParams({
          latitude: location.latitude,
          longitude: location.longitude,

          current: [
            'temperature_2m',
            'relative_humidity_2m',
            'apparent_temperature',
            'precipitation',
            'weather_code',
            'wind_speed_10m',
            'uv_index'
          ].join(','),

          hourly: [
            'temperature_2m',
            'relative_humidity_2m',
            'wind_speed_10m',
            'uv_index',
            'precipitation_probability'
          ].join(','),

          forecast_days: '1',
          timezone: 'auto'
        });

        const [airResponse, weatherResponse] = await Promise.all([
          fetch(`${AIR_URL}?${params}`, {
            signal: controller.signal
          }),

          fetch(`${WEATHER_URL}?${weatherParams}`, {
            signal: controller.signal
          })
        ]);

        if (!airResponse.ok || !weatherResponse.ok) {
          throw new Error(
            'The weather service could not return data. Please try again.'
          );
        }

        const [airData, weatherData] = await Promise.all([
          airResponse.json(),
          weatherResponse.json()
        ]);

        if (!airData.current || !weatherData.current) {
          throw new Error(
            'Data is currently unavailable for this location.'
          );
        }

        setAir(airData);
        setWeather(weatherData);
        setLastUpdated(new Date());

      } catch (err) {
        if (err.name !== 'AbortError') {
          setError(
            err.message || 'Something went wrong while fetching data.'
          );

          setAir(null);
          setWeather(null);
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    }

    loadData();

    return () => controller.abort();
  }, [location]);

  // CHANGE SELECTED CITY
  function chooseLocation(city) {
    setLocation({
      name: city.name,
      admin1: city.admin1 || '',
      country: city.country || '',
      latitude: city.latitude,
      longitude: city.longitude
    });

    setSearchText(city.name);
    setSuggestions([]);
    setShowSuggestions(false);
  }

  const currentAqi = air?.current?.us_aqi;

  const category = getAqiCategory(currentAqi);

  const currentWeather = weather?.current;

  const hourly = air?.hourly;

  // BEST TIME CALCULATION
  const bestWindow = useMemo(
    () => getBestWindow(
      weather?.hourly && air?.hourly
        ? {
            ...air.hourly,
            temperature_2m: weather.hourly.temperature_2m,
            precipitation_probability:
              weather.hourly.precipitation_probability,
            wind_speed_10m: weather.hourly.wind_speed_10m
          }
        : null
    ),
    [air, weather]
  );

  // HOURLY CHART DATA
  const chartData = useMemo(() => {
    if (!hourly?.time || !hourly?.us_aqi) {
      return [];
    }

    const now = Date.now();

    return hourly.time
      .map((time, index) => ({
        time,
        value: hourly.us_aqi[index]
      }))
      .filter(item => new Date(item.time).getTime() >= now)
      .slice(0, 12);
  }, [hourly]);

  const maxAqi = Math.max(
    100,
    ...chartData.map(item => item.value || 0)
  );

  const WeatherIcon = getWeatherIcon(
    currentWeather?.weather_code
  );

  return (
    <div className="app">

      {/* SIDEBAR */}
      <aside className="sidebar">

        <div className="brand">
          <div className="brand-icon">
            <Wind size={23} />
          </div>

          <div>
            <h2>Clear Air</h2>
            <span>WINDOW</span>
          </div>
        </div>

        <p className="menu-label">WORKSPACE</p>

        <nav className="navigation">

          <a className="nav-item active" href="#dashboard">
            <LayoutDashboard size={18} />
            Dashboard
          </a>

          <a className="nav-item" href="#grounds">
            <MapPin size={18} />
            Explore Grounds
          </a>

          <a className="nav-item" href="#best-time">
            <Clock3 size={18} />
            Best Time
          </a>

          <a className="nav-item" href="#compare">
            <GitCompareArrows size={18} />
            Compare Grounds
          </a>

        </nav>

        <div className="sidebar-bottom">

          <a className="nav-item" href="#data-source">
            <Settings size={18} />
            Data & Sources
          </a>

          <div className="help-card">
            <Leaf size={24} />
            <strong>Breathe better.</strong>
            <span>
              Make informed decisions before stepping outdoors.
            </span>
          </div>

        </div>
      </aside>

      {/* MAIN CONTENT */}
      <main className="main-content" id="dashboard">

        {/* TOP BAR */}
        <header className="topbar">

          <div>
            <p className="breadcrumb">Workspace / Overview</p>
            <h2>Air Quality Dashboard</h2>
          </div>

          <div className="top-actions">

            <div className="location-search">

              <div className="search-box">
                <Search size={17} />

                <input
                  value={searchText}
                  onChange={event => {
                    setSearchText(event.target.value);
                    setShowSuggestions(true);
                  }}
                  onFocus={() => setShowSuggestions(true)}
                  placeholder="Search any city..."
                  aria-label="Search for a city"
                />

                {searching && (
                  <LoaderCircle className="spin" size={16} />
                )}

                <ChevronDown size={15} />
              </div>

              {showSuggestions && suggestions.length > 0 && (
                <div className="suggestions">

                  {suggestions.map(city => (
                    <button
                      className="suggestion"
                      key={city.id}
                      onClick={() => chooseLocation(city)}
                    >
                      <MapPin size={16} />

                      <span>
                        <strong>{city.name}</strong>

                        <small>
                          {[city.admin1, city.country]
                            .filter(Boolean)
                            .join(', ')}
                        </small>
                      </span>
                    </button>
                  ))}

                </div>
              )}

              {showSuggestions &&
                searchText.length >= 2 &&
                !searching &&
                suggestions.length === 0 &&
                searchText.toLowerCase() !==
                  location.name.toLowerCase() && (

                  <div className="suggestions empty-suggestions">
                    No matching cities found.
                  </div>
                )}

            </div>

            <button
              className="icon-button"
              title="Refresh data"
              onClick={() => setLocation(current => ({ ...current }))}
            >
              <RefreshCw size={17} />
            </button>

          </div>
        </header>

        <section className="dashboard">

          {/* WELCOME */}
          <div className="welcome">

            <div>
              <p className="eyebrow">
                YOUR ENVIRONMENT, AT A GLANCE
              </p>

              <h1>Know your air. Plan your day.</h1>

              <p className="welcome-description">
                Real-time model estimates and forecasts to help you
                make smarter outdoor decisions.
              </p>
            </div>

            <div className="date-card">
              <Sun size={19} />

              <div>
                <strong>{formatDate(new Date())}</strong>
                <span>Local date</span>
              </div>
            </div>

          </div>

          {/* SELECTED LOCATION */}
          <div className="selected-location">

            <div className="selected-location-icon">
              <MapPin size={18} />
            </div>

            <div>
              <span>SELECTED LOCATION</span>

              <strong>
                {location.name}, {location.country}
              </strong>

              <small>
                {location.admin1 ? `${location.admin1} · ` : ''}
                {location.latitude.toFixed(3)}°,
                {' '}
                {location.longitude.toFixed(3)}°
              </small>
            </div>

            <div className="location-status">
              <span className="status-dot"></span>
              Forecast location
            </div>

          </div>

          {/* ERROR STATE */}
          {error && (
            <div className="error-banner">

              <AlertCircle size={19} />

              <div>
                <strong>
                  Unable to load environmental data
                </strong>
                <p>{error}</p>
              </div>

              <button
                onClick={() => setLocation(current => ({ ...current }))}
              >
                Try again
              </button>

            </div>
          )}

          {/* AQI OVERVIEW */}
          <section className="section-block">

            <div className="section-heading">

              <div>
                <p className="eyebrow">
                  AIR QUALITY MONITORING
                </p>

                <h3>Current air quality</h3>

                <p>
                  Understand the air around your selected location.
                </p>
              </div>

              <span className="source-label">
                <span className="status-dot"></span>
                {loading ? 'Updating data' : 'Model data'}
              </span>

            </div>

            <div className="overview-grid">

              <div className="aqi-card">

                <div className="aqi-card-top">

                  <div>
                    <span className="card-overline">
                      US AIR QUALITY INDEX
                    </span>

                    <h2>
                      {loading ? '--' : currentAqi ?? '--'}
                    </h2>

                    <span
                      className="aqi-status"
                      style={{ backgroundColor: category.color }}
                    >
                      {loading ? 'Loading...' : category.label}
                    </span>
                  </div>

                  <div className="aqi-visual">
                    <Wind size={52} strokeWidth={1.2} />
                  </div>

                </div>

                <div className="aqi-scale">

                  <div className="scale-track">
                    <span className="scale-good"></span>
                    <span className="scale-moderate"></span>
                    <span className="scale-sensitive"></span>
                    <span className="scale-unhealthy"></span>
                    <span className="scale-very"></span>
                    <span className="scale-hazard"></span>
                  </div>

                  <div className="scale-labels">
                    <span>Good</span>
                    <span>Moderate</span>
                    <span>Unhealthy</span>
                  </div>

                </div>

                <p className="aqi-advice">
                  {loading
                    ? 'Fetching air quality information...'
                    : category.advice}
                </p>

              </div>

              <div className="weather-card">

                <div className="weather-card-heading">

                  <div>
                    <span className="card-overline">
                      CURRENT CONDITIONS
                    </span>

                    <h3>Local weather</h3>
                  </div>

                  <WeatherIcon size={32} />

                </div>

                <div className="temperature">
                  {loading
                    ? '--'
                    : currentWeather?.temperature_2m ?? '--'}

                  <sup>°C</sup>
                </div>

                <p className="weather-description">
                  {loading
                    ? 'Loading weather...'
                    : getWeatherDescription(currentWeather?.weather_code)}
                </p>

                <div className="weather-details">

                  <div>
                    <Droplets size={17} />
                    <span>Humidity</span>

                    <strong>
                      {loading
                        ? '--'
                        : `${currentWeather?.relative_humidity_2m ?? '--'}%`}
                    </strong>
                  </div>

                  <div>
                    <Wind size={17} />
                    <span>Wind</span>

                    <strong>
                      {loading
                        ? '--'
                        : `${currentWeather?.wind_speed_10m ?? '--'} km/h`}
                    </strong>
                  </div>

                  <div>
                    <Thermometer size={17} />
                    <span>Feels like</span>

                    <strong>
                      {loading
                        ? '--'
                        : `${currentWeather?.apparent_temperature ?? '--'}°C`}
                    </strong>
                  </div>

                  <div>
                    <Sun size={17} />
                    <span>UV index</span>

                    <strong>
                      {loading
                        ? '--'
                        : currentWeather?.uv_index ?? '--'}
                    </strong>
                  </div>

                </div>

              </div>

            </div>
          </section>

          {/* POLLUTANTS */}
          <section className="section-block">

            <div className="section-heading">

              <div>
                <p className="eyebrow">
                  POLLUTANT BREAKDOWN
                </p>

                <h3>What's in the air?</h3>

                <p>
                  Current concentrations of key atmospheric pollutants.
                </p>
              </div>

            </div>

            <div className="pollutant-grid">

              {pollutantInfo.map(item => {
                const Icon = item.icon;
                const value = air?.current?.[item.key];

                return (
                  <div className="pollutant-card" key={item.key}>

                    <div className="pollutant-card-top">
                      <div className="pollutant-icon">
                        <Icon size={19} />
                      </div>

                      <span>{item.label}</span>
                    </div>

                    <h3>
                      {loading
                        ? '--'
                        : value == null
                          ? '--'
                          : Number(value).toFixed(1)}
                    </h3>

                    <span className="pollutant-unit">
                      {item.unit}
                    </span>

                    <p>{item.description}</p>

                  </div>
                );
              })}

            </div>
          </section>

          {/* FORECAST AND BEST TIME */}
          <section className="content-grid">

            <div className="panel forecast-panel">

              <div className="panel-heading">

                <div>
                  <p className="eyebrow">NEXT FEW HOURS</p>
                  <h3>Hourly AQI forecast</h3>

                  <p>
                    Forecasted US AQI for {location.name}.
                  </p>
                </div>

                <span className="mini-tag">Today</span>

              </div>

              {loading ? (
                <div className="loading-state">
                  <LoaderCircle className="spin" />
                  Loading forecast...
                </div>
              ) : chartData.length ? (

                <>
                  <div className="chart">

                    {chartData.map((item) => (
                      <div className="chart-column" key={item.time}>

                        <span className="chart-value">
                          {item.value ?? '--'}
                        </span>

                        <div className="bar-background">
                          <div
                            className="bar"
                            style={{
                              height: `${Math.max(
                                3,
                                (item.value / maxAqi) * 100
                              )}%`,
                              backgroundColor:
                                getAqiCategory(item.value).color
                            }}
                          />
                        </div>

                        <span className="chart-time">
                          {formatHour(item.time)}
                        </span>

                      </div>
                    ))}

                  </div>

                  <p className="chart-note">
                    Lower AQI generally indicates better air quality.
                    Forecast values are estimates.
                  </p>
                </>

              ) : (
                <div className="loading-state">
                  Hourly forecast is unavailable.
                </div>
              )}

            </div>

            <div
              className="panel recommendation-panel"
              id="best-time"
            >

              <div className="recommendation-heading">
                <div className="recommendation-icon">
                  <Clock3 size={20} />
                </div>

                <span>SMART OUTDOOR INSIGHT</span>
              </div>

              <h3>Find your clear window.</h3>

              <p>
                We look at upcoming air quality and weather conditions
                to suggest a potentially better outdoor time.
              </p>

              {loading ? (

                <div className="recommended-time">
                  <span>Finding a suitable window...</span>
                  <LoaderCircle className="spin" />
                </div>

              ) : bestWindow ? (

                <div className="recommended-time">

                  <span>Lowest-scoring-hour AQI candidate</span>

                  <h2>{formatHour(bestWindow.time)}</h2>

                  <div className="recommendation-facts">
                    <span>AQI: {bestWindow.aqi}</span>
                    <span>{bestWindow.temperature ?? '--'}°C</span>
                  </div>

                  <small>{bestWindow.category.label}</small>

                </div>

              ) : (

                <div className="recommended-time">
                  <span>
                    Forecast data is not available to calculate a time.
                  </span>
                </div>

              )}

              <p className="recommendation-disclaimer">
                This is a forecast-based suggestion, not a medical
                or safety guarantee. Check local advisories before exercising.
              </p>

            </div>
          </section>

          {/* ENVIRONMENTAL SNAPSHOT */}
          <section className="section-block insight-section">

            <div className="section-heading">

              <div>
                <p className="eyebrow">
                  ENVIRONMENTAL SNAPSHOT
                </p>

                <h3>What should you know?</h3>

                <p>
                  A quick guide to interpreting today's conditions.
                </p>
              </div>

            </div>

            <div className="insight-grid">

              <div className="insight-card">
                <div className="insight-icon">
                  <Activity size={20} />
                </div>

                <h4>Air quality</h4>

                <p>
                  {loading ? 'Loading...' : category.advice}
                </p>
              </div>

              <div className="insight-card">
                <div className="insight-icon">
                  <Droplets size={20} />
                </div>

                <h4>Humidity</h4>

                <p>
                  {loading
                    ? 'Loading...'
                    : currentWeather?.relative_humidity_2m >= 70
                      ? 'Humidity is relatively high. Stay hydrated during outdoor activity.'
                      : 'Check how humidity and temperature together affect your comfort outdoors.'}
                </p>
              </div>

              <div className="insight-card">
                <div className="insight-icon">
                  <Sun size={20} />
                </div>

                <h4>UV exposure</h4>

                <p>
                  {loading
                    ? 'Loading...'
                    : currentWeather?.uv_index >= 6
                      ? 'UV levels may be high. Consider sun protection when outdoors.'
                      : 'Check the UV index before spending extended time in direct sunlight.'}
                </p>
              </div>

            </div>
          </section>

          {/* GROUND EXPLORER */}
          <section
            className="section-block future-section"
            id="grounds"
          >

            <GroundMap
              latitude={location.latitude}
              longitude={location.longitude}
              cityName={location.name}
            />

          </section>

          {/* COMPARE GROUNDS */}
          <section
            className="section-block future-section"
            id="compare"
          >

            <div className="section-heading">

              <div>
                <p className="eyebrow">
                  MAKE A BETTER CHOICE
                </p>

                <h3>Compare grounds</h3>

                <p>
                  Compare air quality and weather across different
                  outdoor locations.
                </p>
              </div>

            </div>

            <div className="feature-placeholder">

              <div className="placeholder-icon">
                <GitCompareArrows size={25} />
              </div>

              <div>
                <h4>Location comparison is coming next</h4>

                <p>
                  We'll add side-by-side AQI, pollutant and weather
                  comparisons after ground discovery is connected.
                </p>
              </div>

            </div>

          </section>

          {/* DATA SOURCE */}
          <section className="source-panel" id="data-source">

            <div className="source-icon">
              <CheckCircle2 size={20} />
            </div>

            <div>

              <h4>About this data</h4>

              <p>
                Air-quality information is supplied by Open-Meteo's
                air-quality forecast API. Weather information is
                supplied by Open-Meteo's forecast API. US AQI is a
                model-derived estimate, not an official CPCB station
                measurement.
              </p>

              <a
                href="https://open-meteo.com/"
                target="_blank"
                rel="noreferrer"
              >
                Open-Meteo data and documentation
                <ArrowUpRight size={13} />
              </a>

              {lastUpdated && (
                <small>
                  Last successfully updated: {lastUpdated.toLocaleTimeString()}
                </small>
              )}

            </div>

          </section>

          {/* FOOTER */}
          <footer>
            <span>Clear Air Window</span>
            <span>Know your air. Plan your day.</span>
          </footer>

        </section>
      </main>
    </div>
  );
}

export default App;
