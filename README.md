Weather & Travel Advisory Agent

A single-file Python console application (app.py) that fetches real-time weather and air quality data for exact inline coordinates, verifies active Groq LLM models to generate practical travel guidance, formats a clean table-based HTML email report, and delivers it via Gmail SMTP at a scheduled daily time.

Key Features:

Coordinate-Based Weather & Air Quality Data: Fetches current conditions, daily summary, UV index, sunrise/sunset, US AQI (PM2.5/PM10), and a 12-hour hourly forecast from Open-Meteo without requiring an API key.

Dynamic Groq Model Verification: Queries the Groq API to verify active models before generating travel recommendations (umbrella requirement, car vs. bike suitability, clothing, health tips, best travel window, and 5 key precautions).

Clean Table-Based Email Template: Generates an emoji-free, low-contrast, structured HTML email with a plain-text fallback and saves a local .eml preview if SMTP ports are restricted.

Gmail SMTP Multi-Port Delivery: Sends email briefings via Gmail SMTP with automatic fallback across Port 587 (STARTTLS) and Port 465 (SSL).

Precise Daily Time Trigger: Built-in console scheduler that triggers the complete fetch, analysis, and email workflow at an exact HH:MM:SS daily timestamp.

Zero External Dependencies: Built purely with Python's standard library.

Setup & Usage:

Update LOCATION_NAME, LATITUDE, and LONGITUDE at the top of app.py with your exact coordinates.

Add GROQ_API_KEY, SENDER_EMAIL, GMAIL_APP_PASSWORD (16-character Google App Password), and RECEIVER_EMAIL to a .env file or enter them interactively on first run.

Run the application using: python app.py
