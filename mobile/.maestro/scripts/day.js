/* global http, json, output, API_URL, EMAIL, PASSWORD -- Maestro's script globals */
// Counts today's meals for the test account through the API (E2E-3: "no duplicates, checked
// through the API"). Maestro runs this with its own `http` and `json` helpers.
const login = http.post(`${API_URL}/v1/auth/login`, {
  headers: { 'Content-Type': 'application/json', 'X-App-Version': '0.1.0', 'X-Platform': 'android' },
  body: JSON.stringify({ email: EMAIL, password: PASSWORD,
                         device: { id: '0190f000-0000-7000-8000-00000000e2e3', platform: 'android', app_version: '0.1.0' } }),
});
const token = json(login.body).access_token;
const d = new Date();
const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const day = http.get(`${API_URL}/v1/days/${today}`, {
  headers: { Authorization: `Bearer ${token}`, 'X-App-Version': '0.1.0', 'X-Platform': 'android' },
});
output.meals = json(day.body).meals.length;
