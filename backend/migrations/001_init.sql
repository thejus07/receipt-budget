-- Receipt Budget: Initial Schema, Views, and Row Level Security
-- Compatible with both Supabase (PostgreSQL 15+ with pgvector) and local PostgreSQL + pgvector.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- Helper function to resolve the current authenticated user's UUID.
-- Works with both Supabase JWT claims (request.jwt.claim.sub / auth.uid())
-- and local PostgreSQL session settings (app.current_user_id).
CREATE OR REPLACE FUNCTION app_current_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
AS $$
  SELECT COALESCE(
    NULLIF(current_setting('app.current_user_id', true), '')::uuid,
    NULLIF(current_setting('request.jwt.claim.sub', true), '')::uuid
  );
$$;

-- 1. User Profiles
CREATE TABLE IF NOT EXISTS profiles (
  id uuid PRIMARY KEY,
  email text,
  keep_receipt_image boolean NOT NULL DEFAULT false,
  country_code text NOT NULL DEFAULT 'US',
  currency text NOT NULL DEFAULT 'USD',
  created_at timestamptz NOT NULL DEFAULT now()
);

-- 2. Categories (8 fixed defaults seeded per user + custom categories)
CREATE TABLE IF NOT EXISTS categories (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  name text NOT NULL,
  is_default boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, name)
);

-- 3. Receipts (upload & extraction lifecycle)
CREATE TABLE IF NOT EXISTS receipts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  storage_path text,
  status text NOT NULL CHECK (status IN ('processing', 'ready', 'failed')),
  error_message text,
  extracted_draft jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- 4. Expenses (confirmed or manually entered expenses)
CREATE TABLE IF NOT EXISTS expenses (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  receipt_id uuid REFERENCES receipts(id) ON DELETE SET NULL,
  vendor text NOT NULL,
  purchase_date date NOT NULL,
  currency text NOT NULL DEFAULT 'USD',
  total_amount numeric(12, 2) NOT NULL CHECK (total_amount >= 0),
  category text NOT NULL,
  needs_review boolean NOT NULL DEFAULT false,
  is_manual boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  search_embedding vector(768)
);

CREATE INDEX IF NOT EXISTS idx_expenses_user_date
  ON expenses (user_id, purchase_date DESC);

CREATE INDEX IF NOT EXISTS idx_expenses_user_category
  ON expenses (user_id, category);

-- 5. Expense Line Items
CREATE TABLE IF NOT EXISTS expense_items (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  expense_id uuid NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
  user_id uuid NOT NULL,
  name text NOT NULL,
  quantity numeric(10, 3) NOT NULL DEFAULT 1,
  unit_price numeric(12, 2) NOT NULL DEFAULT 0,
  line_total numeric(12, 2) NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_expense_items_expense
  ON expense_items (expense_id);

-- 6. Monthly Totals View (respects caller's RLS via security_invoker)
CREATE OR REPLACE VIEW monthly_totals
WITH (security_invoker = true) AS
SELECT
  user_id,
  to_char(purchase_date, 'YYYY-MM') AS month,
  category,
  SUM(total_amount)::numeric(12, 2) AS total
FROM expenses
GROUP BY user_id, to_char(purchase_date, 'YYYY-MM'), category;

-- =============================================================================
-- Row Level Security (RLS) on EVERY table
-- =============================================================================

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE profiles FORCE ROW LEVEL SECURITY;

ALTER TABLE categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE categories FORCE ROW LEVEL SECURITY;

ALTER TABLE receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE receipts FORCE ROW LEVEL SECURITY;

ALTER TABLE expenses ENABLE ROW LEVEL SECURITY;
ALTER TABLE expenses FORCE ROW LEVEL SECURITY;

ALTER TABLE expense_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE expense_items FORCE ROW LEVEL SECURITY;

-- Profiles policies
DROP POLICY IF EXISTS profiles_owner_policy ON profiles;
CREATE POLICY profiles_owner_policy ON profiles
  USING (id = app_current_user_id())
  WITH CHECK (id = app_current_user_id());

-- Categories policies
DROP POLICY IF EXISTS categories_owner_policy ON categories;
CREATE POLICY categories_owner_policy ON categories
  USING (user_id = app_current_user_id())
  WITH CHECK (user_id = app_current_user_id());

-- Receipts policies
DROP POLICY IF EXISTS receipts_owner_policy ON receipts;
CREATE POLICY receipts_owner_policy ON receipts
  USING (user_id = app_current_user_id())
  WITH CHECK (user_id = app_current_user_id());

-- Expenses policies
DROP POLICY IF EXISTS expenses_owner_policy ON expenses;
CREATE POLICY expenses_owner_policy ON expenses
  USING (user_id = app_current_user_id())
  WITH CHECK (user_id = app_current_user_id());

-- Expense Items policies
DROP POLICY IF EXISTS expense_items_owner_policy ON expense_items;
CREATE POLICY expense_items_owner_policy ON expense_items
  USING (user_id = app_current_user_id())
  WITH CHECK (user_id = app_current_user_id());
