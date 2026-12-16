import os
import re
import sys
import ssl
import json
import time
import socket
import smtplib
import contextlib
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ==============================================================================
# 1. INLINE LOCATION CONFIGURATION (Update with your exact coordinates)
# ==============================================================================
LOCATION_NAME = "Coimbatore, Tamil Nadu, India"
LATITUDE = 11.0168
LONGITUDE = 76.9558

# ==============================================================================
# 2. API & SMTP ENDPOINTS
# ==============================================================================
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GMAIL_SMTP_HOST = "smtp.gmail.com"
ENV_FILE_PATH = ".env"
FALLBACK_EML_PATH = "weather_briefing_preview.eml"

PREFERRED_GROQ_MODELS = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
    "llama-3.1-8b-instant",
]

WMO_WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snowfall",
    73: "Moderate snowfall",
    75: "Heavy snowfall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


# ==============================================================================
# 3. ENVIRONMENT & UTILITY HELPERS
# ==============================================================================
def load_env_file(filepath: str = ENV_FILE_PATH) -> None:
    """Loads key-value pairs from a local .env file into os.environ."""
    if not os.path.exists(filepath):
        return
    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def save_env_file(config: dict, filepath: str = ENV_FILE_PATH) -> None:
    """Saves configuration keys cleanly to .env and updates os.environ."""
    existing = {}
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    existing[k.strip()] = v.strip()

    existing.update(config)
    with open(filepath, "w", encoding="utf-8") as f:
        for k, v in existing.items():
            f.write(f'{k}="{v}"\n')
            os.environ[k] = v


def strip_emojis(text: str) -> str:
    """Removes any emoji or pictograph characters."""
    if not isinstance(text, str):
        return str(text)
    emoji_pattern = re.compile(
        "["
        "\U0001F600-\U0001F64F"
        "\U0001F300-\U0001F5FF"
        "\U0001F680-\U0001F6FF"
        "\U0001F1E0-\U0001F1FF"
        "\U00002700-\U000027BF"
        "\U0001F900-\U0001F9FF"
        "\U0001FA70-\U0001FAFF"
        "\U00002600-\U000026FF"
        "]+",
        flags=re.UNICODE,
    )
    return emoji_pattern.sub("", text).strip()


def degrees_to_compass(deg) -> str:
    """Converts meteorological wind direction in degrees to compass label."""
    if deg is None:
        return ""
    dirs = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    idx = int((float(deg) + 11.25) // 22.5) % 16
    return dirs[idx]


def aqi_category(aqi) -> str:
    """Returns US AQI category text."""
    if aqi is None:
        return "Unknown"
    val = float(aqi)
    if val <= 50:
        return "Good"
    if val <= 100:
        return "Moderate"
    if val <= 150:
        return "Unhealthy for Sensitive Groups"
    if val <= 200:
        return "Unhealthy"
    if val <= 300:
        return "Very Unhealthy"
    return "Hazardous"


def http_json_request(url: str, headers: dict = None, payload: dict = None, timeout: int = 20) -> dict:
    """Performs an HTTP GET or POST request and returns parsed JSON."""
    req_headers = {
        "User-Agent": "WeatherTravelAgent/1.0",
        "Accept": "application/json",
    }
    if headers:
        req_headers.update(headers)

    data_bytes = None
    method = "GET"
    if payload is not None:
        method = "POST"
        req_headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} from {url}: {err_body}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Network error connecting to {url}: {e.reason}") from e


@contextlib.contextmanager
def prefer_ipv4():
    """Temporarily forces IPv4 DNS resolution."""
    orig_getaddrinfo = socket.getaddrinfo

    def ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = ipv4_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = orig_getaddrinfo


# ==============================================================================
# 4. OPEN-METEO WEATHER & AIR QUALITY FETCHER (NO API KEY REQUIRED)
# ==============================================================================
def fetch_air_quality(lat: float, lon: float) -> str:
    """Fetches current US AQI, PM2.5, and PM10 from Open-Meteo Air Quality API."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "us_aqi,pm2_5,pm10",
        "timezone": "auto",
    }
    try:
        data = http_json_request(f"{OPEN_METEO_AQ_URL}?{urllib.parse.urlencode(params)}", timeout=12)
        cur = data.get("current", {})
        aqi = cur.get("us_aqi")
        pm25 = cur.get("pm2_5")
        pm10 = cur.get("pm10")
        if aqi is not None:
            return f"US AQI {int(round(aqi))} ({aqi_category(aqi)}), PM2.5 {pm25}, PM10 {pm10}"
    except Exception:
        pass
    return "Unavailable"


def fetch_weather_data(lat: float, lon: float, location_name: str) -> dict:
    """Fetches current, daily, 12-hour forecast, and air quality metrics from Open-Meteo."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,"
            "precipitation,rain,weather_code,cloud_cover,surface_pressure,"
            "wind_speed_10m,wind_direction_10m,wind_gusts_10m"
        ),
        "hourly": (
            "temperature_2m,precipitation_probability,precipitation,"
            "weather_code,wind_speed_10m,visibility"
        ),
        "daily": (
            "weather_code,temperature_2m_max,temperature_2m_min,"
            "precipitation_sum,precipitation_probability_max,"
            "wind_speed_10m_max,uv_index_max,sunrise,sunset"
        ),
        "forecast_days": 2,
        "timezone": "auto",
    }
    query_url = f"{OPEN_METEO_URL}?{urllib.parse.urlencode(params)}"
    raw = http_json_request(query_url)
    air_quality_str = fetch_air_quality(lat, lon)

    current = raw.get("current", {})
    daily = raw.get("daily", {})
    hourly = raw.get("hourly", {})

    current_code = int(current.get("weather_code", 0))
    daily_code = int(daily.get("weather_code", [current_code])[0])

    current_time_str = current.get("time", "")
    hourly_times = hourly.get("time", [])
    start_idx = 0
    for idx, t_str in enumerate(hourly_times):
        if t_str >= current_time_str[:13]:
            start_idx = idx
            break

    next_12_hours = []
    for i in range(start_idx, min(start_idx + 12, len(hourly_times))):
        h_code = int(hourly.get("weather_code", [0])[i])
        vis_m = hourly.get("visibility", [None])[i]
        vis_km = f"{round(float(vis_m) / 1000.0, 1)} km" if vis_m is not None else "N/A"
        next_12_hours.append({
            "time": hourly_times[i].split("T")[-1],
            "condition": WMO_WEATHER_CODES.get(h_code, f"Code {h_code}"),
            "temp": f"{hourly.get('temperature_2m', [0])[i]} C",
            "rain_chance": f"{hourly.get('precipitation_probability', [0])[i]} %",
            "rain": f"{hourly.get('precipitation', [0])[i]} mm",
            "wind": f"{int(round(float(hourly.get('wind_speed_10m', [0])[i])))} km/h",
            "visibility": vis_km,
        })

    sunrise_raw = daily.get("sunrise", [""])[0]
    sunset_raw = daily.get("sunset", [""])[0]
    sunrise_str = sunrise_raw.split("T")[-1] if "T" in sunrise_raw else sunrise_raw
    sunset_str = sunset_raw.split("T")[-1] if "T" in sunset_raw else sunset_raw

    wind_speed = int(round(float(current.get("wind_speed_10m", 0))))
    wind_gusts = int(round(float(current.get("wind_gusts_10m", 0))))
    wind_dir = degrees_to_compass(current.get("wind_direction_10m"))
    pressure_hpa = int(round(float(current.get("surface_pressure", 0))))

    return {
        "location_name": location_name,
        "latitude": raw.get("latitude", lat),
        "longitude": raw.get("longitude", lon),
        "timezone": raw.get("timezone", "Local"),
        "observed_at": current_time_str.replace("T", " "),
        "current": {
            "condition": WMO_WEATHER_CODES.get(current_code, f"Code {current_code}"),
            "temperature_c": current.get("temperature_2m"),
            "feels_like_c": current.get("apparent_temperature"),
            "humidity_pct": current.get("relative_humidity_2m"),
            "rain_now_mm": current.get("precipitation"),
            "cloud_cover_pct": current.get("cloud_cover"),
            "wind_summary": f"{wind_speed} km/h {wind_dir}, gusts {wind_gusts} km/h".strip(),
            "pressure": f"{pressure_hpa} hPa",
            "air_quality": air_quality_str,
        },
        "today": {
            "outlook": WMO_WEATHER_CODES.get(daily_code, f"Code {daily_code}"),
            "temp_max_c": daily.get("temperature_2m_max", [None])[0],
            "temp_min_c": daily.get("temperature_2m_min", [None])[0],
            "precip_prob_max_pct": daily.get("precipitation_probability_max", [None])[0],
            "precip_sum_mm": daily.get("precipitation_sum", [None])[0],
            "uv_index_max": daily.get("uv_index_max", [None])[0],
            "max_wind_kmh": int(round(float(daily.get("wind_speed_10m_max", [0])[0]))),
            "sunrise_sunset": f"{sunrise_str} / {sunset_str}",
        },
        "next_12_hours": next_12_hours,
    }


# ==============================================================================
# 5. GROQ MODEL VERIFICATION & TRAVEL ADVISORY GENERATOR
# ==============================================================================
def get_available_groq_models(api_key: str) -> list:
    """Queries Groq API /models and returns active text-generation chat models."""
    headers = {"Authorization": f"Bearer {api_key}"}
    data = http_json_request(GROQ_MODELS_URL, headers=headers)
    models = data.get("data", [])

    excluded_keywords = ("whisper", "tts", "playai", "guard", "orpheus", "embed")
    active_chat_models = []
    for m in models:
        model_id = m.get("id", "")
        is_active = m.get("active", True)
        if not model_id or not is_active:
            continue
        if any(bad in model_id.lower() for bad in excluded_keywords):
            continue
        active_chat_models.append(model_id)

    ordered = [m for m in PREFERRED_GROQ_MODELS if m in active_chat_models]
    remaining = sorted([m for m in active_chat_models if m not in ordered])
    return ordered + remaining


def test_groq_model_live(api_key: str, model_id: str) -> tuple:
    """Performs a minimal live completion test to confirm a Groq model responds."""
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_tokens": 5,
        "temperature": 0,
    }
    try:
        res = http_json_request(GROQ_CHAT_URL, headers=headers, payload=payload, timeout=15)
        reply = res["choices"][0]["message"]["content"].strip()
        return True, reply
    except Exception as exc:
        return False, str(exc)


def generate_travel_advisory(api_key: str, weather: dict) -> tuple:
    """
    Checks available Groq models, selects the first working model, and generates
    the exact 8 travel guidance fields + 5 numbered precautions.
    """
    candidate_models = get_available_groq_models(api_key)
    if not candidate_models:
        raise RuntimeError("No active chat models returned by Groq API.")

    system_prompt = (
        "You are a concise, practical travel and weather briefing assistant. "
        "Analyze the supplied weather telemetry and return a JSON object with exact keys: "
        '"summary", "umbrella", "car", "bike", "recommended_mode", '
        '"clothing", "health", "best_time_to_go_out", "precautions". '
        "Rules: "
        "1. Do NOT use any emojis. Use standard ASCII characters where possible. "
        "2. Keep each text field concise (1 to 2 clear, practical sentences). "
        '3. "precautions" must be a JSON list of exactly 5 short actionable strings. '
        "4. Return valid JSON only."
    )

    user_prompt = f"Weather telemetry for travel planning:\n{json.dumps(weather, indent=2)}"
    headers = {"Authorization": f"Bearer {api_key}"}

    last_error = None
    for model_id in candidate_models:
        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 700,
            "response_format": {"type": "json_object"},
        }
        try:
            response = http_json_request(GROQ_CHAT_URL, headers=headers, payload=payload, timeout=25)
            raw_content = response["choices"][0]["message"]["content"]
            parsed = json.loads(raw_content)

            raw_precautions = parsed.get("precautions", [])
            if not isinstance(raw_precautions, list):
                raw_precautions = [str(raw_precautions)]
            precautions = [strip_emojis(str(p)) for p in raw_precautions[:5]]
            while len(precautions) < 5:
                precautions.append("Follow standard local road and weather safety.")

            advisory = {
                "summary": strip_emojis(parsed.get("summary", "Weather conditions reviewed.")),
                "umbrella": strip_emojis(parsed.get("umbrella", "Check rain probability before stepping out.")),
                "car": strip_emojis(parsed.get("car", "Suitable for local travel.")),
                "bike": strip_emojis(parsed.get("bike", "Ride with standard protective gear.")),
                "recommended_mode": strip_emojis(parsed.get("recommended_mode", "Choose based on comfort and distance.")),
                "clothing": strip_emojis(parsed.get("clothing", "Dress comfortably for current temperature.")),
                "health": strip_emojis(parsed.get("health", "Stay hydrated and protect against UV exposure.")),
                "best_time_to_go_out": strip_emojis(parsed.get("best_time_to_go_out", "Morning or late afternoon hours.")),
                "precautions": precautions,
            }
            return model_id, advisory
        except Exception as exc:
            last_error = f"[{model_id}] {exc}"
            continue

    raise RuntimeError(f"All Groq models failed. Last error: {last_error}")


# ==============================================================================
# 6. EXACT REFERENCE EMAIL TEMPLATE & GMAIL SMTP SENDER
# ==============================================================================
def build_email_templates(weather: dict, advisory: dict, model_used: str) -> tuple:
    """
    Generates the exact clean, low-contrast, emoji-free, table-based HTML and
    plain-text email matching the reference Weather Briefing format.
    """
    cur = weather["current"]
    day = weather["today"]
    loc = strip_emojis(weather["location_name"])
    coords = f"{weather['latitude']}, {weather['longitude']}"
    observed = weather["observed_at"]
    now_dt = datetime.now()
    generated_str = now_dt.strftime("%Y-%m-%d %H:%M:%S IST")
    subject_ts = now_dt.strftime("%d %b %Y, %H:%M")

    subject = strip_emojis(f"Weather Briefing | {loc} | {subject_ts}")

    # Plain-text version
    plain_lines = [
        f"WEATHER BRIEFING - {loc}",
        f"Coordinates: {coords}   Observed: {observed}   Generated: {generated_str}",
        "",
        "CURRENT CONDITIONS",
        "------------------",
        f"Condition: {cur['condition']}",
        f"Temperature: {cur['temperature_c']} C (feels like {cur['feels_like_c']} C)",
        f"Humidity: {cur['humidity_pct']} %",
        f"Rain now: {cur['rain_now_mm']} mm",
        f"Cloud cover: {cur['cloud_cover_pct']} %",
        f"Wind: {cur['wind_summary']}",
        f"Pressure: {cur['pressure']}",
        f"Air quality: {cur['air_quality']}",
        "",
        "TODAY",
        "-----",
        f"Outlook: {day['outlook']}",
        f"High / Low: {day['temp_max_c']} C / {day['temp_min_c']} C",
        f"Rain chance (max) / total: {day['precip_prob_max_pct']} % / {day['precip_sum_mm']} mm",
        f"UV index (max): {day['uv_index_max']}",
        f"Max wind: {day['max_wind_kmh']} km/h",
        f"Sunrise / Sunset: {day['sunrise_sunset']}",
        "",
        "NEXT 12 HOURS",
        "-------------",
        "Time | Condition | Temp | Rain chance | Rain | Wind | Visibility",
    ]
    for h in weather["next_12_hours"]:
        plain_lines.append(
            f"{h['time']} | {h['condition']} | {h['temp']} | {h['rain_chance']} | "
            f"{h['rain']} | {h['wind']} | {h['visibility']}"
        )

    plain_lines.extend([
        "",
        "TRAVEL GUIDANCE",
        "---------------",
        f"Summary: {advisory['summary']}",
        f"Umbrella: {advisory['umbrella']}",
        f"Car: {advisory['car']}",
        f"Bike: {advisory['bike']}",
        f"Recommended mode: {advisory['recommended_mode']}",
        f"Clothing: {advisory['clothing']}",
        f"Health: {advisory['health']}",
        f"Best time to go out: {advisory['best_time_to_go_out']}",
        "",
        "PRECAUTIONS",
        "-----------",
    ])
    for idx, item in enumerate(advisory["precautions"], start=1):
        plain_lines.append(f"{idx}: {item}")

    plain_lines.extend([
        "",
        f"Source: Open-Meteo. Guidance: {model_used}.",
    ])
    plain_body = "\n".join(plain_lines)

    # Helper to render alternating 2-column rows matching reference HTML
    def render_kv_rows(rows: list) -> str:
        out = []
        for idx, (label, val) in enumerate(rows):
            bg = "#ffffff" if idx % 2 == 0 else "#f8f9fb"
            out.append(
                f'<tr>'
                f'<td width="32%" valign="top" style="padding:8px 10px;border:1px solid #d9dde3;background:#eceff3;font-weight:bold;">{label}</td>'
                f'<td valign="top" style="padding:8px 10px;border:1px solid #d9dde3;background:{bg};">{val}</td>'
                f'</tr>'
            )
        return "".join(out)

    current_rows_html = render_kv_rows([
        ("Condition", cur["condition"]),
        ("Temperature", f"{cur['temperature_c']} C (feels like {cur['feels_like_c']} C)"),
        ("Humidity", f"{cur['humidity_pct']} %"),
        ("Rain now", f"{cur['rain_now_mm']} mm"),
        ("Cloud cover", f"{cur['cloud_cover_pct']} %"),
        ("Wind", cur["wind_summary"]),
        ("Pressure", cur["pressure"]),
        ("Air quality", cur["air_quality"]),
    ])

    today_rows_html = render_kv_rows([
        ("Outlook", day["outlook"]),
        ("High / Low", f"{day['temp_max_c']} C / {day['temp_min_c']} C"),
        ("Rain chance (max) / total", f"{day['precip_prob_max_pct']} % / {day['precip_sum_mm']} mm"),
        ("UV index (max)", day["uv_index_max"]),
        ("Max wind", f"{day['max_wind_kmh']} km/h"),
        ("Sunrise / Sunset", day["sunrise_sunset"]),
    ])

    hourly_rows = []
    for idx, h in enumerate(weather["next_12_hours"]):
        bg = "#ffffff" if idx % 2 == 0 else "#f8f9fb"
        hourly_rows.append(
            f"<tr>"
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["time"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["condition"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["temp"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["rain_chance"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["rain"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["wind"]}</td>'
            f'<td style="padding:7px 8px;border:1px solid #d9dde3;background:{bg};">{h["visibility"]}</td>'
            f"</tr>"
        )
    hourly_rows_html = "".join(hourly_rows)

    guidance_rows_html = render_kv_rows([
        ("Summary", advisory["summary"]),
        ("Umbrella", advisory["umbrella"]),
        ("Car", advisory["car"]),
        ("Bike", advisory["bike"]),
        ("Recommended mode", advisory["recommended_mode"]),
        ("Clothing", advisory["clothing"]),
        ("Health", advisory["health"]),
        ("Best time to go out", advisory["best_time_to_go_out"]),
    ])

    precaution_rows_html = render_kv_rows(
        [(str(idx), item) for idx, item in enumerate(advisory["precautions"], start=1)]
    )

    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#f3f4f6;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;">
  <tr>
    <td align="center" style="padding:20px 10px;">
      <table role="presentation" width="640" cellpadding="0" cellspacing="0" style="max-width:640px;width:100%;background:#ffffff;border:1px solid #d9dde3;font-family:Arial,Helvetica,sans-serif;color:#2b2f36;">
        <tr>
          <td style="padding:20px 24px;border-bottom:1px solid #d9dde3;">
            <div style="font-size:18px;font-weight:bold;">Weather Briefing</div>
            <div style="font-size:13px;color:#6b7280;margin-top:4px;">{loc} ({coords})</div>
            <div style="font-size:12px;color:#6b7280;margin-top:2px;">Observed {observed} &nbsp;|&nbsp; Generated {generated_str}</div>
          </td>
        </tr>
        <tr>
          <td style="padding:4px 24px 20px 24px;">
            <div style="margin:20px 0 6px;font-size:12px;font-weight:bold;letter-spacing:0.6px;color:#4b5563;text-transform:uppercase;">Current conditions</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #d9dde3;font-size:13px;">
              {current_rows_html}
            </table>

            <div style="margin:20px 0 6px;font-size:12px;font-weight:bold;letter-spacing:0.6px;color:#4b5563;text-transform:uppercase;">Today</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #d9dde3;font-size:13px;">
              {today_rows_html}
            </table>

            <div style="margin:20px 0 6px;font-size:12px;font-weight:bold;letter-spacing:0.6px;color:#4b5563;text-transform:uppercase;">Next 12 hours</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #d9dde3;font-size:13px;">
              <tr>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Time</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Condition</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Temp</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Rain chance</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Rain</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Wind</th>
                <th align="left" style="padding:7px 8px;background:#eceff3;border:1px solid #d9dde3;font-size:12px;">Visibility</th>
              </tr>
              {hourly_rows_html}
            </table>

            <div style="margin:20px 0 6px;font-size:12px;font-weight:bold;letter-spacing:0.6px;color:#4b5563;text-transform:uppercase;">Travel guidance</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #d9dde3;font-size:13px;">
              {guidance_rows_html}
            </table>

            <div style="margin:20px 0 6px;font-size:12px;font-weight:bold;letter-spacing:0.6px;color:#4b5563;text-transform:uppercase;">Precautions</div>
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #d9dde3;font-size:13px;">
              {precaution_rows_html}
            </table>

            <div style="margin-top:22px;font-size:11px;color:#6b7280;">Data source: Open-Meteo. Guidance generated by: {model_used}. This is an automated message.</div>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>
</body>
</html>"""

    return subject, plain_body, html_body


def _attempt_smtp_delivery(
    sender_email: str,
    app_password: str,
    receiver_email: str,
    raw_message: str,
    port: int,
    use_starttls: bool,
    force_ipv4: bool,
) -> None:
    """Attempts a single SMTP connection strategy (STARTTLS 587 or SSL 465)."""
    tls_context = ssl.create_default_context()
    cm = prefer_ipv4() if force_ipv4 else contextlib.nullcontext()

    with cm:
        if use_starttls:
            with smtplib.SMTP(GMAIL_SMTP_HOST, port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=tls_context)
                server.ehlo()
                server.login(sender_email, app_password)
                server.sendmail(sender_email, [receiver_email], raw_message)
        else:
            with smtplib.SMTP_SSL(GMAIL_SMTP_HOST, port, timeout=20, context=tls_context) as server:
                server.ehlo()
                server.login(sender_email, app_password)
                server.sendmail(sender_email, [receiver_email], raw_message)


def send_gmail_smtp(
    sender_email: str,
    app_password: str,
    receiver_email: str,
    subject: str,
    plain_body: str,
    html_body: str,
) -> None:
    """
    Sends a multipart HTML/plain-text email through Gmail SMTP with automatic
    fallback across STARTTLS (587) and SSL (465). Saves a local .eml preview file
    if the current network firewall blocks outbound SMTP ports.
    """
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Weather Agent <{sender_email}>"
    msg["To"] = receiver_email

    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    raw_message = msg.as_string()

    strategies = [
        (587, True, True, "Port 587 STARTTLS (IPv4)"),
        (465, False, True, "Port 465 SSL (IPv4)"),
        (587, True, False, "Port 587 STARTTLS (Dual-Stack)"),
    ]

    errors = []
    for port, use_starttls, force_ipv4, label in strategies:
        try:
            _attempt_smtp_delivery(
                sender_email=sender_email,
                app_password=app_password,
                receiver_email=receiver_email,
                raw_message=raw_message,
                port=port,
                use_starttls=use_starttls,
                force_ipv4=force_ipv4,
            )
            return
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError(
                "Gmail SMTP authentication failed. Verify 2-Step Verification is ON "
                "and use a 16-character Google App Password (not your regular Gmail password)."
            ) from e
        except Exception as e:
            errors.append(f"{label}: {e}")

    # Save .eml locally so user can inspect the exact output immediately
    with open(FALLBACK_EML_PATH, "w", encoding="utf-8") as eml_file:
        eml_file.write(raw_message)

    details = " | ".join(errors)
    raise RuntimeError(
        f"SMTP connection was closed before login ({details}). "
        f"Your current Wi-Fi/antivirus firewall is blocking outbound ports 587/465. "
        f"Switch to a mobile hotspot and retry. Saved local preview to '{FALLBACK_EML_PATH}'."
    )


# ==============================================================================
# 7. END-TO-END WORKFLOW & PRECISE TIME TRIGGER ENGINE
# ==============================================================================
def get_runtime_credentials() -> dict:
    """Reads required credentials from environment variables."""
    return {
        "GROQ_API_KEY": os.environ.get("GROQ_API_KEY", "").strip(),
        "SENDER_EMAIL": os.environ.get("SENDER_EMAIL", "").strip(),
        "GMAIL_APP_PASSWORD": os.environ.get("GMAIL_APP_PASSWORD", "").strip(),
        "RECEIVER_EMAIL": os.environ.get("RECEIVER_EMAIL", "").strip(),
    }


def ensure_credentials_configured(require_smtp: bool = True) -> dict:
    """Prompts user interactively in console if required keys are missing."""
    creds = get_runtime_credentials()
    needed = ["GROQ_API_KEY"]
    if require_smtp:
        needed.extend(["SENDER_EMAIL", "GMAIL_APP_PASSWORD", "RECEIVER_EMAIL"])

    missing = [k for k in needed if not creds.get(k)]
    if not missing:
        return creds

    print("\n[Setup] Missing configuration detected. Please enter details below:")
    updates = {}
    if "GROQ_API_KEY" in missing:
        updates["GROQ_API_KEY"] = input("  Enter GROQ_API_KEY: ").strip()
    if "SENDER_EMAIL" in missing:
        updates["SENDER_EMAIL"] = input("  Enter Sender Gmail ID: ").strip()
    if "GMAIL_APP_PASSWORD" in missing:
        updates["GMAIL_APP_PASSWORD"] = input("  Enter Gmail 16-char App Password: ").strip().replace(" ", "")
    if "RECEIVER_EMAIL" in missing:
        updates["RECEIVER_EMAIL"] = input("  Enter Receiver Email ID: ").strip()

    save_env_file(updates)
    print(f"[Setup] Saved configuration to {ENV_FILE_PATH}.\n")
    return get_runtime_credentials()


def execute_weather_agent(send_email: bool = True) -> bool:
    """Runs the complete pipeline: Open-Meteo -> Groq -> Email Template -> Gmail SMTP."""
    start_ts = datetime.now()
    print(f"\n[{start_ts.strftime('%Y-%m-%d %H:%M:%S')}] Starting Weather Agent pipeline...")

    creds = ensure_credentials_configured(require_smtp=send_email)

    try:
        print(f"  [1/4] Fetching Open-Meteo weather & air quality for {LOCATION_NAME} ({LATITUDE}, {LONGITUDE})...")
        weather = fetch_weather_data(LATITUDE, LONGITUDE, LOCATION_NAME)
        cur = weather["current"]
        print(
            f"        Observed: {cur['condition']} | Temp: {cur['temperature_c']} C "
            f"(Feels {cur['feels_like_c']} C) | {cur['air_quality']}"
        )

        print("  [2/4] Verifying active Groq models and generating travel advisory...")
        model_used, advisory = generate_travel_advisory(creds["GROQ_API_KEY"], weather)
        print(f"        Advisory generated using verified model: {model_used}")

        print("  [3/4] Formulating clean table-based email report...")
        subject, plain_body, html_body = build_email_templates(weather, advisory, model_used)

        if not send_email:
            print("\n" + "=" * 72)
            print(f"SUBJECT: {subject}")
            print("=" * 72)
            print(plain_body)
            print("=" * 72 + "\n")
            return True

        print(f"  [4/4] Sending email from {creds['SENDER_EMAIL']} to {creds['RECEIVER_EMAIL']}...")
        send_gmail_smtp(
            sender_email=creds["SENDER_EMAIL"],
            app_password=creds["GMAIL_APP_PASSWORD"],
            receiver_email=creds["RECEIVER_EMAIL"],
            subject=subject,
            plain_body=plain_body,
            html_body=html_body,
        )
        done_ts = datetime.now()
        elapsed = (done_ts - start_ts).total_seconds()
        print(f"[{done_ts.strftime('%Y-%m-%d %H:%M:%S')}] Completed and dispatched in {elapsed:.2f}s.\n")
        return True

    except Exception as exc:
        print(f"\n[Error] Pipeline failed: {exc}\n")
        return False


def parse_schedule_time(time_str: str) -> tuple:
    """Parses HH:MM or HH:MM:SS (24-hour format) into (hour, minute, second)."""
    parts = time_str.strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError("Time must be in HH:MM or HH:MM:SS (24-hour) format.")
    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) == 3 else 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ValueError("Invalid hour, minute, or second values.")
    return hour, minute, second


def compute_next_trigger(hour: int, minute: int, second: int) -> datetime:
    """Calculates the exact upcoming datetime for the scheduled HH:MM:SS."""
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=second, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def run_precise_scheduler() -> None:
    """
    Waits with sub-10ms accuracy for the exact scheduled time, executes the
    weather agent, and automatically schedules the next day's trigger.
    """
    ensure_credentials_configured(require_smtp=True)
    raw_time = input("\nEnter daily trigger time in 24-hour format (HH:MM or HH:MM:SS, e.g. 07:30:00): ").strip()
    try:
        hour, minute, second = parse_schedule_time(raw_time)
    except ValueError as err:
        print(f"[Invalid Input] {err}\n")
        return

    print("\n[Scheduler Active] Press Ctrl+C at any time to stop scheduler and return to menu.")
    try:
        while True:
            target_dt = compute_next_trigger(hour, minute, second)
            print(f"[Next Trigger] Scheduled for exact timestamp: {target_dt.strftime('%Y-%m-%d %H:%M:%S')}")

            while True:
                now = datetime.now()
                remaining = (target_dt - now).total_seconds()
                if remaining <= 0:
                    break

                if remaining > 2.0:
                    hrs, rem = divmod(int(remaining), 3600)
                    mins, secs = divmod(rem, 60)
                    sys.stdout.write(
                        f"\r  Countdown to trigger: {hrs:02d}:{mins:02d}:{secs:02d}   "
                    )
                    sys.stdout.flush()
                    time.sleep(min(0.5, remaining - 1.5))
                else:
                    time.sleep(0.005)

            sys.stdout.write("\r  Triggering scheduled execution now...                  \n")
            sys.stdout.flush()
            execute_weather_agent(send_email=True)
            time.sleep(1.0)

    except KeyboardInterrupt:
        print("\n\n[Scheduler Stopped] Returned to main menu.\n")


# ==============================================================================
# 8. CONSOLE MENU INTERFACE
# ==============================================================================
def check_groq_models_menu() -> None:
    """Lists all active Groq models and runs a live health check on top candidates."""
    creds = ensure_credentials_configured(require_smtp=False)
    print("\nQuerying Groq API for active models...")
    try:
        models = get_available_groq_models(creds["GROQ_API_KEY"])
        if not models:
            print("No active chat models found.\n")
            return
        print(f"Found {len(models)} active chat models. Running live verification on top models:\n")
        print(f"{'Model ID':<46} | {'Status':<10} | {'Response'}")
        print("-" * 76)
        for model_id in models[:6]:
            ok, info = test_groq_model_live(creds["GROQ_API_KEY"], model_id)
            status = "WORKING" if ok else "FAILED"
            short_info = info.replace("\n", " ")[:22]
            print(f"{model_id:<46} | {status:<10} | {short_info}")
        if len(models) > 6:
            print(f"\nAdditional available models: {', '.join(models[6:])}")
        print()
    except Exception as exc:
        print(f"[Error] Could not verify Groq models: {exc}\n")


def configure_settings_menu() -> None:
    """Allows updating .env settings cleanly from the console."""
    creds = get_runtime_credentials()
    print("\n--- Current Configuration ---")
    print(f"  Inline Location   : {LOCATION_NAME} ({LATITUDE}, {LONGITUDE})")
    print(f"  GROQ_API_KEY      : {'Configured' if creds['GROQ_API_KEY'] else 'Not set'}")
    print(f"  SENDER_EMAIL      : {creds['SENDER_EMAIL'] or 'Not set'}")
    print(f"  GMAIL_APP_PASSWORD: {'Configured' if creds['GMAIL_APP_PASSWORD'] else 'Not set'}")
    print(f"  RECEIVER_EMAIL    : {creds['RECEIVER_EMAIL'] or 'Not set'}")
    print("-----------------------------")

    choice = input("Update credentials now? (y/n): ").strip().lower()
    if choice != "y":
        print()
        return

    updates = {}
    g_key = input("  GROQ_API_KEY (leave blank to keep current): ").strip()
    if g_key:
        updates["GROQ_API_KEY"] = g_key

    s_mail = input("  Sender Gmail ID (leave blank to keep current): ").strip()
    if s_mail:
        updates["SENDER_EMAIL"] = s_mail

    app_pw = input("  Gmail App Password (leave blank to keep current): ").strip().replace(" ", "")
    if app_pw:
        updates["GMAIL_APP_PASSWORD"] = app_pw

    r_mail = input("  Receiver Email ID (leave blank to keep current): ").strip()
    if r_mail:
        updates["RECEIVER_EMAIL"] = r_mail

    if updates:
        save_env_file(updates)
        print(f"Updated {ENV_FILE_PATH} successfully.\n")
    else:
        print("No changes made.\n")


def main() -> None:
    load_env_file()
    while True:
        print("=" * 62)
        print("  WEATHER & TRAVEL ADVISORY AGENT (CONSOLE EDITION)")
        print(f"  Location: {LOCATION_NAME} | Coords: {LATITUDE}, {LONGITUDE}")
        print("=" * 62)
        print("  1. Run Weather Agent Now (Fetch, Analyze & Send Email)")
        print("  2. Start Precise Daily Time Trigger (Scheduled Execution)")
        print("  3. Preview Weather & Travel Report in Console Only")
        print("  4. Check All Working Groq Models")
        print("  5. View / Update Credentials (.env)")
        print("  6. Exit")
        print("-" * 62)

        choice = input("Select an option (1-6): ").strip()
        if choice == "1":
            execute_weather_agent(send_email=True)
        elif choice == "2":
            run_precise_scheduler()
        elif choice == "3":
            execute_weather_agent(send_email=False)
        elif choice == "4":
            check_groq_models_menu()
        elif choice == "5":
            configure_settings_menu()
        elif choice == "6":
            print("Exiting Weather Agent.")
            break
        else:
            print("Invalid option. Please choose between 1 and 6.\n")


if __name__ == "__main__":
    main()