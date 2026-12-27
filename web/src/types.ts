export interface Profile {
  user_id: string;
  email: string;
  address: string;
  city: string;
  lat: number | null;
  lng: number | null;
  diet: "veg" | "jain" | "eggetarian" | "nonveg" | string;
  allergens: string[];
  default_budget: number | null;
  is_eval: boolean;
}

export interface UserMemory {
  user_name: string | null;
  favorite_cuisines: string[];
  favorite_dishes: string[];
  spice_preference: "mild" | "medium" | "spicy" | null | string;
  preferred_payment_method: "cod" | "upi" | "card" | null | string;
  typical_budget: number | null;
  notes: string[];
  recent_orders: Array<{
    restaurant?: string;
    items?: string[];
    total?: number;
    payment?: string;
  }>;
  updated_at?: string | null;
}

export interface TokenInfo {
  id: string;
  label: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  token?: string;
}

export interface CartItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
  prep_minutes: number;
}

export interface Cart {
  restaurant_id: string | null;
  restaurant_name: string | null;
  version: number;
  items: CartItem[];
  total: number;
  eta_minutes: number | null;
  effective_diet: string;
  effective_allergens: string[];
  budget: number | null;
  warnings: string[];
}

export interface PreviewOrder {
  confirmation_id: string;
  expires_at: string;
  restaurant_id: string;
  restaurant_name: string;
  items: CartItem[];
  total: number;
  eta_minutes: number;
  address: string;
  needs_high_value_ack: boolean;
  effective_diet: string;
  effective_allergens: string[];
  warnings: string[];
  payment_method?: "cod" | "upi" | "card" | string;
}

export interface FoodCardItem {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant: string;
  rating?: number | null;
  price: number;
  eta_min?: number | null;
  diet: string;
  jain_friendly?: boolean;
  spice: number;
  allergens: string[];
  open: boolean;
  opens_at?: string;
}

export interface SavedCard {
  id: string;
  nickname: string;
  cardholder_name: string;
  brand: string;
  last4: string;
  exp_month: number;
  exp_year: number;
}

export interface PaymentUIState {
  mode: "upi_qr" | "select_card" | "add_card";
  amount: number;
  upi_id?: string;
  merchant_name?: string;
  reference?: string;
  selected_card?: SavedCard;
  cards?: SavedCard[];
  confirmation_id?: string;
}

export interface TimelineEntry {
  stage: string;
  reached: boolean;
  at: string;
}

export interface Order {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  total: number;
  eta_minutes: number;
  address: string;
  placed_at: string;
  cancelled_at: string | null;
  can_cancel: boolean;
  items: CartItem[];
  timeline: TimelineEntry[];
}

export interface ToolTraceItem {
  name: string;
  arguments: Record<string, unknown>;
  ok?: boolean;
  result?: unknown;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  cards?: FoodCardItem[];
  tool_trace?: ToolTraceItem[];
  meta?: {
    tool_calls?: number;
    input_tokens?: number;
    output_tokens?: number;
    cost_usd?: number;
    latency_ms?: number;
    llm_ms?: number;
    tool_ms?: number;
    cards?: FoodCardItem[];
  };
}
