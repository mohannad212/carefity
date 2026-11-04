/* global http, json, output, API_URL, EMAIL, PASSWORD -- Maestro's script globals */
// The test account's workouts through the API (E2E-6: the offline session reached the server
// once, finished, with its sets). Maestro runs this with its own `http` and `json` helpers.
const login = http.post(`${API_URL}/v1/auth/login`, {
  headers: { 'Content-Type': 'application/json', 'X-App-Version': '0.1.0', 'X-Platform': 'android' },
  body: JSON.stringify({ email: EMAIL, password: PASSWORD,
                         device: { id: '0190f000-0000-7000-8000-00000000e2e6', platform: 'android', app_version: '0.1.0' } }),
});
const token = json(login.body).access_token;
const page = http.get(`${API_URL}/v1/workouts?limit=50`, {
  headers: { Authorization: `Bearer ${token}`, 'X-App-Version': '0.1.0', 'X-Platform': 'android' },
});
const items = json(page.body).items;
output.workouts = items.length;
output.lastEnded = items.length > 0 && items[0].ended_at != null;
output.lastSets = items.length > 0 ? items[0].sets.length : 0;
