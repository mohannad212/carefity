// A fake `/v1` for the core loop (prd/02 §5.5-§5.7): the day, recognitions, nutrition preview,
// food search, labels and `PUT /meals` with the day summary in its answer. Numbers scale per
// 100 g, as the catalogue does. A switch takes the network away.
import type { FetchLike } from '@/api/client';

import { json, problem } from '../api/fakeServer';

export interface Food {
  id: string;
  name: string;
  kcal: number;
  protein: number;
  carbs: number;
  fat: number;
}

export const CHICKEN: Food = { id: '0190f000-0000-7000-8000-00000000c01c', name: 'Chicken breast, grilled', kcal: 165, protein: 31, carbs: 0, fat: 3.6 };
export const RICE: Food = { id: '0190f000-0000-7000-8000-00000000a1ce', name: 'White rice, cooked', kcal: 130, protein: 2.7, carbs: 28, fat: 0.3 };
const FOODS = [CHICKEN, RICE];

interface StoredMeal {
  id: string;
  row_version?: number;
  local_date: string;
  meal_type: string;
  occurred_at: string;
  source: string;
  items: { id: string; food_id: string; display_name: string; quantity_g: number; cooking_method: string;
           recognition_id?: string; chosen_label?: string }[];
}

const nutrients = (food: Food, g: number) => ({
  kcal: (food.kcal * g) / 100, protein_g: (food.protein * g) / 100, carbs_g: (food.carbs * g) / 100, fat_g: (food.fat * g) / 100,
});

export class LogServer {
  online = true;
  /** Fail only these paths (e.g. the meal PUT) with a network error. */
  unreachable: (method: string, path: string) => boolean = () => false;
  meals = new Map<string, StoredMeal>();
  puts: { key: string | undefined; body: StoredMeal }[] = [];
  deletes: string[] = [];
  /** Barcodes we have, by GTIN-14. */
  products = new Map<string, Food & { serving: number | null }>([['00012345678905', { ...RICE, serving: 150 }]]);
  calls: { method: string; path: string }[] = [];
  recognition: unknown = recognitionFor(CHICKEN, { needsConfirmation: false });
  tooOld = false;
  password = 'olive tree morning';
  reauthTokens = new Set<string>();
  deletionRequested = false;
  patches: Record<string, unknown>[] = [];
  consentPuts: Record<string, unknown>[] = [];
  user = { id: '0190f000-0000-7000-8000-0000000005e7', display_name: 'Lina', email: 'lina@example.com', row_version: 3,
           ai_food_fallback: true, unit_system: 'metric', created_at: '2026-11-02T10:00:00Z' };
  entitlement = { tier: 'free', status: 'none', source: null as string | null, will_renew: null as boolean | null, expires_at: null };
  consents: Record<string, { granted: boolean; document_version: string | null }> = {
    terms: { granted: true, document_version: 'terms-2026-10' }, privacy: { granted: true, document_version: 'privacy-2026-10' },
    health_data: { granted: true, document_version: 'health-2026-10' }, images_train: { granted: true, document_version: 'images-2026-10' },
  };

  meOut() {
    return { user: this.user, entitlement: this.entitlement, server_time: new Date().toISOString(), usage: [] as Record<string, unknown>[],
             consents: Object.fromEntries(Object.entries(this.consents).map(([k, v]) => [k, v.granted])),
             onboarding: {}, safety: {} as Record<string, unknown> };
  }

  readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const method = init.method ?? 'GET';
    this.calls.push({ method, path: u.pathname });
    if (!this.online || this.unreachable(method, u.pathname)) throw new TypeError('Network request failed');
    const headers = init.headers as Record<string, string>;
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
    const path = u.pathname;
    if (this.tooOld) return problem(426, 'UPGRADE_REQUIRED', { min_version: '1.4.0', store_url: 'https://apps.apple.com/app/id1' });
    if (method === 'GET' && path === '/v1/me') return json(200, this.meOut());
    if (method === 'PATCH' && path === '/v1/me') {
      this.patches.push(body);
      if (body.row_version !== this.user.row_version) return problem(409, 'VERSION_CONFLICT');
      const { row_version: _v, ...change } = body as Record<string, unknown>;
      void _v;
      this.user = { ...this.user, ...change, row_version: this.user.row_version + 1 };
      return json(200, this.meOut());
    }
    if (method === 'GET' && path === '/v1/me/consents') return json(200, this.consents);
    if (method === 'PUT' && path.startsWith('/v1/me/consents/')) {
      const purpose = path.split('/').pop()!;
      this.consentPuts.push({ purpose, ...body });
      const was = this.consents[purpose]?.granted ?? false;
      if (!body.granted && was && purpose === 'images_train' && !body.confirm_delete) {
        return problem(409, 'CONFIRMATION_REQUIRED', { confirm_field: 'confirm_delete' });
      }
      this.consents[purpose] = { granted: body.granted, document_version: body.document_version };
      return json(200, this.consents);
    }
    if (method === 'GET' && path === '/v1/meta/config') return json(200, CONFIG);
    if (method === 'POST' && path === '/v1/auth/reauth') {
      if (body.password !== this.password) return problem(401, 'INVALID_CREDENTIALS');
      this.reauthTokens.add('reauth-1');
      return json(200, { reauth_token: 'reauth-1', expires_at: new Date(Date.now() + 600_000).toISOString() });
    }
    if (method === 'DELETE' && path === '/v1/me') {
      if (!this.reauthTokens.delete(headers['X-Reauth-Token'] ?? '')) return problem(403, 'REAUTH_REQUIRED');
      this.deletionRequested = true;
      return json(202, { status: 'deletion_pending', completes_within_minutes: 15 });
    }
    if (method === 'POST' && path === '/v1/auth/logout') return new Response(null, { status: 204 });
    if (method === 'GET' && path.startsWith('/v1/days/')) return json(200, this.day(path.split('/').pop()!));
    if (method === 'GET' && path === '/v1/sync/changes') {
      return json(200, { meals: [], workouts: [], weights: [], deleted: [], next_cursor: 'c1', has_more: false });
    }
    if (method === 'GET' && path === '/v1/meta/food-labels') {
      return json(200, { labels: [{ key: 'food101/chicken_wings', display_name: 'Chicken wings', taxonomy: 'food101', cooking_methods: ['none'] }] });
    }
    if (method === 'GET' && path === '/v1/foods/recent') return json(200, { items: [] });
    if (method === 'GET' && path === '/v1/foods/search') {
      const q = (u.searchParams.get('q') ?? '').toLowerCase();
      const items = FOODS.filter((f) => f.name.toLowerCase().includes(q.split(' ')[0]!))
        .map((f) => ({ id: f.id, name: f.name, brand: null, kcal_per_100g: f.kcal, quality: 'high', source: 'usda', is_custom: false, recent: false }));
      return json(200, { items });
    }
    if (method === 'POST' && path === '/v1/recognitions') return json(200, this.recognition);
    if (method === 'GET' && path.startsWith('/v1/foods/barcode/')) {
      const code = path.split('/').pop()!.padStart(14, '0');
      const p = this.products.get(code);
      if (!p) return problem(404, 'FOOD_NOT_FOUND', { suggest: 'create_custom' });
      return json(200, { id: p.id, name: p.name, brand: 'Acme', default_serving_g: p.serving, attribution: 'Open Food Facts (ODbL)',
                         is_custom: false, is_liquid: false, quality: 'high', source: 'off',
                         per_100g: { kcal: p.kcal, protein_g: p.protein, carbs_g: p.carbs, fat_g: p.fat, fiber_g: null } });
    }
    if (method === 'GET' && path === '/v1/meals') {
      const all = [...this.meals.values()].sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at));
      const start = Number(u.searchParams.get('cursor') ?? 0);
      const limit = Number(u.searchParams.get('limit') ?? 20);
      const page = all.slice(start, start + limit).map((m) => this.out(m));
      return json(200, { items: page, next_cursor: start + limit < all.length ? String(start + limit) : null });
    }
    if (method === 'GET' && path.startsWith('/v1/meals/')) {
      const m = this.meals.get(path.split('/').pop()!);
      return m ? json(200, this.out(m)) : problem(404, 'NOT_FOUND');
    }
    if (method === 'DELETE' && path.startsWith('/v1/meals/')) {
      const id = path.split('/').pop()!;
      this.deletes.push(id);
      if (!this.meals.delete(id)) return problem(404, 'NOT_FOUND');
      return new Response(null, { status: 204 });
    }
    if (method === 'POST' && path === '/v1/nutrition/preview') {
      const items = (body.items as { food_id: string; quantity_g: number }[]).map((i) => {
        const food = FOODS.find((f) => f.id === i.food_id)!;
        return { food_id: i.food_id, fiber_g: null, ...nutrients(food, i.quantity_g) };
      });
      const sum = (k: 'kcal' | 'protein_g' | 'carbs_g' | 'fat_g') => items.reduce((s, i) => s + i[k], 0);
      return json(200, { items, totals: { kcal: sum('kcal'), protein_g: sum('protein_g'), carbs_g: sum('carbs_g'), fat_g: sum('fat_g'), fiber_g: null } });
    }
    if (method === 'PUT' && path.startsWith('/v1/meals/')) {
      const id = path.split('/').pop()!;
      const existing = this.meals.get(id);
      const sent = (body.row_version ?? null) as number | null;
      if ((sent == null && existing) || (sent != null && existing?.row_version !== sent)) {
        return problem(409, 'VERSION_CONFLICT', existing ? { current: this.out(existing) } : {});
      }
      const meal = { ...(body as StoredMeal), id, local_date: (body.occurred_at as string).slice(0, 10),
                     row_version: (existing?.row_version ?? 0) + 1 };
      this.puts.push({ key: headers['Idempotency-Key'], body: meal });
      const created = !existing;
      this.meals.set(id, meal);
      return json(created ? 201 : 200, { meal: this.out(meal), day_summary: this.day(meal.local_date).summary });
    }
    return problem(404, 'NOT_FOUND');
  };

  out(m: StoredMeal) {
    const items = m.items.map((i) => {
      const food = FOODS.find((f) => f.id === i.food_id)!;
      return { ...i, recognition_id: i.recognition_id ?? null, position: 0, fiber_g: null, ...nutrients(food, i.quantity_g) };
    });
    const sum = (k: 'kcal' | 'protein_g' | 'carbs_g' | 'fat_g') => items.reduce((s, i) => s + i[k], 0);
    return { id: m.id, row_version: m.row_version ?? 1, local_date: m.local_date, meal_type: m.meal_type, occurred_at: m.occurred_at, source: m.source,
             note: null, item_count: items.length, items,
             totals: { kcal: sum('kcal'), protein_g: sum('protein_g'), carbs_g: sum('carbs_g'), fat_g: sum('fat_g'), fiber_g: 0 } };
  }

  day(date: string) {
    const meals = [...this.meals.values()].filter((m) => m.local_date === date).map((m) => this.out(m));
    const sum = (k: 'kcal' | 'protein_g' | 'carbs_g' | 'fat_g') => meals.reduce((s, m) => s + m.totals[k], 0);
    return {
      date, meals,
      summary: { date, kcal: sum('kcal'), protein_g: sum('protein_g'), carbs_g: sum('carbs_g'), fat_g: sum('fat_g'), fiber_g: 0,
                 meal_count: meals.length, targets: { kcal: 2000, protein_g: 140, carbs_g: 200, fat_g: 70 } },
    };
  }
}

export const CONFIG = {
  min_supported_version: { ios: '1.0.0', android: '1.0.0' }, latest_version: { ios: '1.2.0', android: '1.2.0' },
  store_urls: { ios: 'https://apps.apple.com/app/id1', android: 'https://play.google.com/store/apps/details?id=com.carefity.app' },
  legal: { terms: 'terms-2026-10', privacy: 'privacy-2026-10', health_data: 'health-2026-10', images_train: 'images-2026-10' },
  features: { barcode: true }, plan_limits: {}, support_email: 'help@carefity.app',
};

export function recognitionFor(food: Food, { needsConfirmation }: { needsConfirmation: boolean }) {
  return {
    photo_id: 'p', depth_source: 'monocular', warnings: [], fallback: { used: false, skipped_reason: null },
    usage: { feature: 'ai_food_scan', used: 1, limit: 5, bonus: 0 },
    items: [{
      recognition_id: 'rec-1', segment_no: 0, bbox: [0.1, 0.1, 0.6, 0.6],
      candidates: [
        { label: 'food101/grilled_chicken', display_name: 'Grilled chicken', confidence: 0.86, source: 'model' },
        { label: 'food101/chicken_wings', display_name: 'Chicken wings', confidence: 0.06, source: 'model' },
      ],
      llm_suggestion: null,
      suggested: { food_id: food.id, display_name: food.name, cooking_method: 'grilled' },
      needs_confirmation: needsConfirmation,
      portion: { point_g: 200, min_g: 160, max_g: 240, method: 'monocular' },
      cooking_methods: ['grilled', 'fried'],
    }],
  };
}
